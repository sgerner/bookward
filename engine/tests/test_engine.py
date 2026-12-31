import asyncio
import json
import socket
from datetime import UTC, datetime, timedelta
import stat
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
import respx
import httpx
import numpy as np
from fastapi.testclient import TestClient

from auth_helpers import authenticated_headers

from afterword_engine.config import settings
from afterword_engine import database as engine_database, main
from afterword_engine.database import MIGRATIONS, initialize, normalize_key, row, rows, transaction
from afterword_engine.covers import (
    GOOGLE_BOOKS_SEARCH,
    OPEN_LIBRARY_SEARCH,
    canonical_book_source_url,
    fallback_cover_url,
    is_weak_cover_url,
    resolve_book_metadata,
    safe_cover_url,
)
from afterword_engine.ingestion import (
    _normalize_stored_candidate_subject_ids,
    _nyt_request_url,
    _source_client,
    discover_feed_urls,
    enrich_book_metadata,
    enrich_goodreads_blog_items,
    fetch_bytes,
    filter_source_items,
    import_csv,
    import_goodreads_csv,
    import_goodreads_rss,
    normalize_source_filters,
    parse_book_items,
    parse_source_title,
    preview_source,
    refresh_missing_candidate_metadata,
    scan_source,
)
from afterword_engine import ingestion
from afterword_engine import profiles
from afterword_engine.scoring import score_all, cached_vectors
from afterword_engine.scoring import rebuild_all_embeddings
from afterword_engine.embeddings import get_embedder
from afterword_engine.secrets import seal
from afterword_engine.security import safe_error_message, validate_public_url, validate_service_url
from afterword_engine.api_tokens import hash_api_token, legacy_hash_api_token
from afterword_engine.quality import has_candidate_quality_audit_candidates
from afterword_engine.main import (
    GOODREADS_RSS_MAX_ATTEMPTS,
    GOODREADS_RSS_RETRY_COOLDOWN_SECONDS,
    SOURCE_SYNC_ERROR_RETRY_SECONDS,
    app,
    handle_job,
    queue_goodreads_rss_if_due,
    recommendation_list,
    safe_settings,
    score,
    source_sync_due_sources,
    source_sync_is_due,
    sync,
    tracked_recommendations,
)
from afterword_engine.digest import digest_is_due, digest_preview, send_digest, validate_digest_config

@pytest.fixture()
def database(tmp_path: Path):
    settings.db = str(tmp_path / "test.db")
    initialize()
    profiles.initialize_auth()
    return settings.db

def test_fresh_database_seeds_independent_demo(database):
    assert row("SELECT COUNT(*) count FROM candidates")["count"] == 4
    assert row("SELECT COUNT(*) count FROM reads")["count"] == 4
    covers = [item["cover_url"] for item in rows("SELECT cover_url FROM candidates")]
    assert len(covers) == 4 and all(covers) and not any(is_weak_cover_url(cover) for cover in covers)
    assert all("/isbn/" not in item["source_url"] for item in rows("SELECT source_url FROM candidates"))
    _assert_retired_llm_removed()
    assert [item["version"] for item in rows("SELECT version FROM schema_migrations ORDER BY version")] == [
        version for version, _ in MIGRATIONS
    ]


def _assert_retired_llm_removed():
    tables = {
        item["name"]
        for item in rows(
            "SELECT name FROM sqlite_master WHERE type='table' AND name GLOB 'llm_*'"
        )
    }
    # The comparison cache and its invalidation counter remain; retired LLM
    # tables and settings do not.
    assert tables == {"llm_pairwise_cache", "llm_pairwise_cache_generation"}
    assert row(
        "SELECT key FROM settings WHERE key GLOB 'llm_*' OR key GLOB 'models_catalog*' LIMIT 1"
    ) is None


def test_database_files_are_owner_only(tmp_path):
    settings.db = str(tmp_path / "private.db")
    Path(settings.db).touch(mode=0o644)
    Path(settings.db).chmod(0o644)

    initialize()
    with transaction() as con:
        con.execute("INSERT INTO reads(title,author,source) VALUES(?,?,?)", ("Private", "Reader", "test"))

    for path in (Path(settings.db), Path(f"{settings.db}-wal"), Path(f"{settings.db}-shm")):
        if path.exists():
            assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_database_indexes_cover_recent_history_and_job_queue(database):
    indexes = {
        item["name"]
        for item in rows(
            "SELECT name FROM sqlite_master WHERE type='index' AND name IN (?,?)",
            ("idx_reads_recent", "idx_jobs_queue"),
        )
    }

    assert indexes == {"idx_reads_recent", "idx_jobs_queue"}
    history_plan = rows(
        "EXPLAIN QUERY PLAN SELECT * FROM reads "
        "ORDER BY COALESCE(read_at, created_at) DESC,id DESC LIMIT 12"
    )
    queue_plan = rows(
        "EXPLAIN QUERY PLAN SELECT * FROM jobs "
        "WHERE status='queued' ORDER BY created_at LIMIT 1"
    )
    assert any("idx_reads_recent" in item["detail"] for item in history_plan)
    assert any("idx_jobs_queue" in item["detail"] for item in queue_plan)


def test_database_indexes_cover_goodreads_shelf_deletes(database):
    indexes = {
        item["name"]
        for item in rows(
            "SELECT name FROM sqlite_master WHERE type='index' AND name IN (?,?)",
            ("idx_goodreads_shelf_items_shelf", "idx_goodreads_shelf_items_title_author"),
        )
    }

    assert indexes == {
        "idx_goodreads_shelf_items_shelf",
        "idx_goodreads_shelf_items_title_author",
    }
    delete_by_book_plan = rows(
        "EXPLAIN QUERY PLAN DELETE FROM goodreads_shelf_items WHERE title=? AND author=?",
        ("Project Hail Mary", "Andy Weir"),
    )
    delete_by_shelf_plan = rows(
        "EXPLAIN QUERY PLAN DELETE FROM goodreads_shelf_items WHERE shelf=?",
        ("to-read",),
    )
    assert any(
        "SEARCH goodreads_shelf_items USING INDEX idx_goodreads_shelf_items_title_author"
        in item["detail"]
        for item in delete_by_book_plan
    )
    assert any(
        "SEARCH goodreads_shelf_items USING INDEX idx_goodreads_shelf_items_shelf"
        in item["detail"]
        for item in delete_by_shelf_plan
    )


def test_startup_quality_audit_ignores_rejected_legacy_candidates(database):
    candidate_id = row("SELECT id FROM candidates ORDER BY id LIMIT 1")["id"]
    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected' WHERE id=?", (candidate_id,))
        con.execute(
            "UPDATE candidate_quality SET audit_version='legacy-pending-audit-v1' "
            "WHERE candidate_id=?",
            (candidate_id,),
        )

    assert has_candidate_quality_audit_candidates() is False

    with transaction() as con:
        con.execute("UPDATE candidates SET status='new' WHERE id=?", (candidate_id,))

    assert has_candidate_quality_audit_candidates() is True


def test_fresh_database_seeds_curated_sources(database):
    sources = rows("SELECT name,url,enabled FROM sources WHERE is_default=0")
    urls = {source["url"] for source in sources}
    assert len(sources) >= 10
    assert "https://itunes.apple.com/us/rss/topaudiobooks/limit=50/xml" in urls
    assert "https://openlibrary.org/subjects/science_fiction.json?limit=50" in urls
    assert "https://www.goodreads.com/genres/science-fiction" in urls
    assert "https://www.publishersweekly.com/pw/reviews/starred.html" in urls
    assert "https://www.penguinrandomhouse.com/books/new-releases/" in urls
    assert "https://api.nytimes.com/svc/books/v3/lists/overview.json" in urls
    assert sum(source["enabled"] for source in sources) >= 8
    assert row("SELECT value FROM settings WHERE key='source_sync_interval_hours'")["value"] == "24"
    assert {source["lifecycle"] for source in rows("SELECT lifecycle FROM sources")} == {"permanent"}


def test_source_scheduler_detects_due_permanent_feeds(database):
    with transaction() as con:
        con.execute("UPDATE sources SET enabled=0")
        con.execute(
            "INSERT INTO sources(name,url,enabled,lifecycle) VALUES(?,?,1,'permanent')",
            ("Due feed", "https://example.com/due"),
        )
    assert source_sync_is_due() is True
    with transaction() as con:
        con.execute("UPDATE sources SET last_scanned_at=CURRENT_TIMESTAMP WHERE name='Due feed'")
    assert source_sync_is_due() is False


def test_source_scheduler_ignores_association_provider_records(database):
    stale = (datetime.now(UTC) - timedelta(minutes=10)).isoformat()
    with transaction() as con:
        con.execute("UPDATE sources SET enabled=0")
        cursor = con.execute(
            "INSERT INTO sources(name,url,kind,enabled,lifecycle,last_status,last_scanned_at) "
            "VALUES(?,?,'association',1,'permanent','error:Sources must use HTTPS',?)",
            ("Association · Open Library", "association://openlibrary_lists", stale),
        )

    assert source_sync_is_due() is False
    assert asyncio.run(handle_job(f"source:{cursor.lastrowid}")) == {
        "skipped": "managed_by_association_provider",
        "source_id": cursor.lastrowid,
    }


def test_expensive_job_requests_reuse_active_queue_entries(database):
    first_sync = sync()
    second_sync = sync()
    first_score = score()
    second_score = score()

    assert first_sync == second_sync
    assert first_score == second_score
    assert row("SELECT COUNT(*) count FROM jobs WHERE kind='sync'")["count"] == 1
    assert row("SELECT COUNT(*) count FROM jobs WHERE kind='score'")["count"] == 1
    with transaction() as con:
        con.execute("UPDATE settings SET value='0' WHERE key='source_sync_interval_hours'")
    assert source_sync_is_due() is False

def test_open_library_isbn_links_become_search_links():
    assert canonical_book_source_url("A Book", "A Writer", "https://openlibrary.org/isbn/9780000000000") == "https://openlibrary.org/search?title=A+Book&author=A+Writer"
    assert canonical_book_source_url("A Book", "A Writer", "https://example.com/book") == "https://example.com/book"

def test_source_parsers_handle_apple_open_library_and_goodreads_formats():
    apple = b'''<?xml version="1.0"?><feed xmlns:im="http://itunes.apple.com/rss"><entry>
      <im:name>Glass House</im:name><im:artist>Jane Reader</im:artist>
      <im:image>https://is1-ssl.mzstatic.com/cover.jpg</im:image>
      <im:releaseDate label="January 2, 2027">2027-01-02T00:00:00-07:00</im:releaseDate>
      <link href="https://books.apple.com/us/book/glass-house/id1" />
      <summary>A literary mystery.</summary><category im:id="1" term="Mystery" />
    </entry></feed>'''
    apple_items = parse_book_items(apple, "application/xml", "https://itunes.apple.com/us/rss/toppaidebooks/limit=1/xml")
    assert apple_items[0]["title"] == "Glass House"
    assert apple_items[0]["author"] == "Jane Reader"
    assert apple_items[0]["release_date"] == "2027-01-02"
    marketing_apple_items = parse_book_items(
        apple,
        "application/rss+xml",
        "https://rss.marketingtools.apple.com/api/v2/us/audio-books/top/1/audio-books.rss",
    )
    assert marketing_apple_items[0]["author"] == "Jane Reader"
    open_library = json.dumps({"works": [{"title": "A New World", "authors": [{"name": "A Writer"}], "cover_id": 42, "key": "/works/OL1W", "subject": ["Science fiction"]}]}).encode()
    open_library_items = parse_book_items(open_library, "application/json", "https://openlibrary.org/subjects/science_fiction.json?limit=1")
    assert open_library_items[0]["author"] == "A Writer"
    assert open_library_items[0]["source_url"] == "https://openlibrary.org/works/OL1W"
    trending = json.dumps(
        {
            "query": "/trending/weekly",
            "works": [
                {
                    "key": "/works/OL17930368W",
                    "title": "Atomic Habits",
                    "author_name": ["James Clear"],
                    "cover_i": 12539702,
                    "first_publish_year": 2018,
                    "subject": ["Self-Help"],
                }
            ],
        }
    ).encode()
    trending_items = parse_book_items(
        trending, "application/json", "https://openlibrary.org/trending/weekly"
    )
    assert trending_items[0]["author"] == "James Clear"
    assert trending_items[0]["release_date"] == "2018-01-01"
    assert trending_items[0]["date_kind"] == "year"
    assert trending_items[0]["source_url"] == "https://openlibrary.org/works/OL17930368W"
    assert trending_items[0]["genres"] == ["Self-Help"]
    goodreads = b'''<div class="coverWrapper" id="bookCover1"><img class="bookImage" src="https://i.gr-assets.com/cover.jpg" /></div>
    <script>new Tip($('bookCover1'), "<h2><a class=\\"readable bookTitle\\" href=\\"https://www.goodreads.com/book/show/1-glass-house?x=1\\">Glass House<\\/a></h2><div>by <a class=\\"authorName\\" href=\\"/author/show/1\\">Jane Reader<\\/a></div><div class=\\"addBookTipDescription\\"><span id=\\"freeTextContainer1\\">A mystery.</span></div>", {});</script>'''
    goodreads_items = parse_book_items(goodreads, "text/html", "https://www.goodreads.com/genres/mystery-thriller")
    assert goodreads_items[0]["title"] == "Glass House"
    assert goodreads_items[0]["source_url"].startswith("https://www.goodreads.com/book/show/1-glass-house")
    nyt = json.dumps({"results": {"lists": [{"books": [{"title": "NYT Pick", "author": "A Critic", "description": "A review.", "published_date": "2027-02-03"}]}]}}).encode()
    nyt_items = parse_book_items(nyt, "application/json", "https://api.nytimes.com/svc/books/v3/lists/overview.json")
    assert nyt_items[0]["title"] == "NYT Pick" and nyt_items[0]["release_date"] == "2027-02-03"


def test_apple_xml_parser_extracts_largest_im_image_strips_price_tables_and_keeps_itunes_xml():
    assert (
        ingestion._apple_artwork_request_url(
            "https://itunes.apple.com/us/rss/toppaidebooks/limit=50/xml"
        )
        == "https://itunes.apple.com/us/rss/toppaidebooks/limit=50/xml"
    )
    assert (
        ingestion._apple_artwork_request_url(
            "https://itunes.apple.com/us/rss/topfreeebooks/limit=25/xml/"
        )
        == "https://itunes.apple.com/us/rss/topfreeebooks/limit=25/xml/"
    )
    assert (
        ingestion._apple_artwork_request_url(
            "https://rss.marketingtools.apple.com/api/v2/us/books/top-paid/50/books.rss"
        )
        == "https://rss.marketingtools.apple.com/api/v2/us/books/top-paid/50/books.json"
    )

    apple_xml = b'''<?xml version="1.0" encoding="utf-8"?>
    <feed xmlns:im="http://itunes.apple.com/rss" xmlns="http://www.w3.org/2005/Atom">
      <entry>
        <im:name>Audio Pick</im:name>
        <im:artist>Narrator Writer</im:artist>
        <im:image height="170">https://is1-ssl.mzstatic.com/image/thumb/Publication/170x170bb.png</im:image>
        <im:image height="55">https://is1-ssl.mzstatic.com/image/thumb/Publication/55x55bb.png</im:image>
        <im:image height="60">https://is1-ssl.mzstatic.com/image/thumb/Publication/60x60bb.png</im:image>
        <link href="https://books.apple.com/us/audiobook/audio-pick/id10" />
        <summary type="html">&lt;table border="0" width="100%"&gt;&lt;tr&gt;&lt;td&gt;&lt;table border="0" width="100%"&gt;&lt;tr valign="top"&gt;&lt;td&gt;&lt;img src="https://s.mzstatic.com/images/spacer.gif" /&gt;&lt;/td&gt;&lt;td&gt;&lt;img src="https://is1-ssl.mzstatic.com/image/thumb/Publication/100x100bb.png" /&gt;&lt;/td&gt;&lt;td&gt;&lt;b&gt;Audio Pick&lt;/b&gt;&lt;br/&gt;Narrator Writer&lt;br/&gt;&lt;b&gt;Genre:&lt;/b&gt; Sci-Fi &amp;amp; Fantasy&lt;br/&gt;&lt;b&gt;Price:&lt;/b&gt; $14.99&lt;br/&gt;&lt;b&gt;Publish Date:&lt;/b&gt; November 1, 2026&lt;/td&gt;&lt;/tr&gt;&lt;/table&gt;&lt;/td&gt;&lt;/tr&gt;&lt;/table&gt;</summary>
      </entry>
      <entry>
        <im:name>Content Table Ebook</im:name>
        <im:artist>Second Author</im:artist>
        <im:image height="60">https://is1-ssl.mzstatic.com/image/thumb/Publication/60x60bb.png</im:image>
        <im:image height="170">https://is1-ssl.mzstatic.com/image/thumb/Publication/ebook-170x170bb.png</im:image>
        <link href="https://books.apple.com/us/book/content-table-ebook/id11" />
        <content type="html">&lt;table border="0" width="100%"&gt;&lt;tr&gt;&lt;td&gt;&lt;table border="0" width="100%"&gt;&lt;tr valign="top"&gt;&lt;td&gt;&lt;img src="https://s.mzstatic.com/images/spacer.gif" /&gt;&lt;/td&gt;&lt;td&gt;&lt;b&gt;Genre:&lt;/b&gt; Mysteries &amp;amp; Thrillers&lt;br/&gt;&lt;b&gt;Price:&lt;/b&gt; $9.99&lt;br/&gt;&lt;b&gt;Publish Date:&lt;/b&gt; October 15, 2026&lt;/td&gt;&lt;/tr&gt;&lt;/table&gt;&lt;/td&gt;&lt;/tr&gt;&lt;tr&gt;&lt;td&gt;&lt;font size="2"&gt;A complete second-row synopsis preserved when summary is absent.&lt;/font&gt;&lt;/td&gt;&lt;/tr&gt;&lt;/table&gt;</content>
      </entry>
    </feed>'''
    items = parse_book_items(
        apple_xml,
        "application/atom+xml",
        "https://itunes.apple.com/us/rss/topaudiobooks/limit=2/xml",
    )
    assert len(items) == 2
    assert items[0]["title"] == "Audio Pick"
    assert items[0]["cover_url"] == "https://is1-ssl.mzstatic.com/image/thumb/Publication/170x170bb.png"
    assert items[0]["genres"] == ["Sci-Fi & Fantasy"]
    assert items[0]["description"] == ""

    assert items[1]["title"] == "Content Table Ebook"
    assert items[1]["cover_url"] == "https://is1-ssl.mzstatic.com/image/thumb/Publication/ebook-170x170bb.png"
    assert items[1]["genres"] == ["Mysteries & Thrillers"]
    assert items[1]["description"] == "A complete second-row synopsis preserved when summary is absent."

    # _apple_cover skips spacer.gif in both entry artwork lists and HTML fallbacks.
    assert (
        ingestion._apple_cover(
            {"im:image": [{"label": "https://s.mzstatic.com/images/spacer.gif", "attributes": {"height": "300"}}]},
            '<img src="https://s.mzstatic.com/images/spacer.gif"><img src="https://is1-ssl.mzstatic.com/100x100bb.png">',
            "https://itunes.apple.com/us/rss/topaudiobooks/limit=1/xml",
        )
        == "https://is1-ssl.mzstatic.com/100x100bb.png"
    )
    assert (
        ingestion._apple_cover(
            {},
            '<img src="https://s.mzstatic.com/images/spacer.gif">',
            "https://itunes.apple.com/us/rss/topaudiobooks/limit=1/xml",
        )
        == ""
    )

    # Malformed XML falls back safely to feedparser entries without raising.
    malformed_xml = b'''<?xml version="1.0"?><feed xmlns:im="http://itunes.apple.com/rss"><entry>
      <im:name>Broken Feed Book</im:name><im:artist>Resilient Author</im:artist>
      <summary>&lt;img src="https://s.mzstatic.com/images/spacer.gif"/&gt;&lt;img src="https://is1-ssl.mzstatic.com/fallback-100x100bb.png"/&gt;Survives broken XML.</summary>
      <unclosed>
    </entry>'''
    fallback_items = parse_book_items(
        malformed_xml,
        "application/xml",
        "https://itunes.apple.com/us/rss/toppaidebooks/limit=1/xml",
    )
    assert len(fallback_items) == 1
    assert fallback_items[0]["title"] == "Broken Feed Book"
    assert fallback_items[0]["cover_url"] == "https://is1-ssl.mzstatic.com/fallback-100x100bb.png"
    assert fallback_items[0]["description"] == "Survives broken XML."


@respx.mock
def test_goodreads_genre_and_blog_parsers_prefer_full_freetext_over_truncated_container(monkeypatch):
    goodreads_genre_html = b'''
    <div class="coverWrapper" id="bookCover10"><img class="bookImage" src="https://i.gr-assets.com/long.jpg" /></div>
    <div class="coverWrapper" id="bookCover11"><img class="bookImage" src="https://i.gr-assets.com/short.jpg" /></div>
    <script>
      new Tip($('bookCover10'), "<h2><a class=\\"readable bookTitle\\" href=\\"https://www.goodreads.com/book/show/10-long\\">Long Synopsis Book<\\/a></h2><div>by <a class=\\"authorName\\" href=\\"/author/show/10\\">Full Author<\\/a></div><div class=\\"addBookTipDescription\\"><span id=\\"freeTextContainer10\\">Truncated teaser...</span><span id=\\"freeText10\\" style=\\"display:none\\">Truncated teaser expanded into the complete multi-sentence book synopsis.</span><a href=\\"#\\">...more<\\/a></div>", {});
      new Tip($('bookCover11'), "<h2><a class=\\"readable bookTitle\\" href=\\"https://www.goodreads.com/book/show/11-short\\">Short Blurb Book<\\/a></h2><div>by <a class=\\"authorName\\" href=\\"/author/show/11\\">Brief Author<\\/a></div><div class=\\"addBookTipDescription\\"><span id=\\"freeTextContainer11\\">Short complete tooltip without freeText sibling.</span></div>", {});
    </script>'''
    genre_items = parse_book_items(
        goodreads_genre_html,
        "text/html",
        "https://www.goodreads.com/genres/science-fiction",
    )
    assert [item["description"] for item in genre_items] == [
        "Truncated teaser expanded into the complete multi-sentence book synopsis.",
        "Short complete tooltip without freeText sibling.",
    ]

    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )
    respx.get("https://93.184.216.34/tooltips").mock(
        return_value=httpx.Response(
            200,
            json={
                "tooltips": {
                    "Book.99": """<section class='tooltip'>
                      <h2><a class='readable' href='/book/show/99-long'>Blog Pick</a></h2>
                      by <a class='authorName'>Blog Author</a>
                      <div class='bookRatingAndPublishing'>published 2026</div>
                      <div class='addBookTipDescription'>
                        <span id='freeTextContainer99'>Blog teaser...</span>
                        <span id='freeText99' style='display:none'>Blog teaser with the full editorial synopsis attached.</span>
                      </div>
                    </section>""",
                    "Book.100": """<section class='tooltip'>
                      <h2><a class='readable' href='/book/show/100-short'>Short Blog Pick</a></h2>
                      by <a class='authorName'>Short Author</a>
                      <div class='addBookTipDescription'>
                        <span id='freeTextContainer100'>Short blog description.</span>
                      </div>
                    </section>""",
                }
            },
        )
    )

    async def run_blog():
        async with _source_client() as client:
            return await enrich_goodreads_blog_items(
                [
                    {
                        "title": "Blog Pick",
                        "author": "Unknown author",
                        "description": "",
                        "cover_url": "",
                        "source_url": "https://www.goodreads.com/book/show/99-long",
                        "release_date": None,
                        "genres": [],
                    },
                    {
                        "title": "Short Blog Pick",
                        "author": "Unknown author",
                        "description": "",
                        "cover_url": "",
                        "source_url": "https://www.goodreads.com/book/show/100-short",
                        "release_date": None,
                        "genres": [],
                    },
                ],
                client,
            )

    blog_enriched = asyncio.run(run_blog())
    assert [item["description"] for item in blog_enriched] == [
        "Blog teaser with the full editorial synopsis attached.",
        "Short blog description.",
    ]


def test_nyt_parser_preserves_valid_payload_and_amazon_isbns():
    nyt = json.dumps(
        {
            "results": {
                "books": [
                    {
                        "title": "Payload ISBN",
                        "author": "A Writer",
                        "primary_isbn13": "9780307474278",
                        "primary_isbn10": "0307474275",
                        "amazon_product_url": "https://www.amazon.com/dp/0307474275",
                    },
                    {
                        "title": "URL ISBN",
                        "author": "Another Writer",
                        "primary_isbn13": "not-an-isbn",
                        "amazon_product_url": "https://www.amazon.com/URL-ISBN/dp/0061120081?tag=bookward",
                    },
                ]
            }
        }
    ).encode()

    items = parse_book_items(
        nyt,
        "application/json",
        "https://api.nytimes.com/svc/books/v3/lists/overview.json",
    )

    assert items[0]["isbn13"] == "9780307474278"
    assert items[0]["isbn10"] == "0307474275"
    assert items[1]["isbn13"] == "9780061120084"
    assert items[1]["isbn10"] == "0061120081"


def test_source_parser_provider_dispatch_requires_matching_host_and_path():
    payload = json.dumps({"works": [{"title": "A New World", "authors": [{"name": "A Writer"}]}]}).encode()

    items = parse_book_items(
        payload,
        "application/json",
        "https://example.com/feed?source=openlibrary.org/subjects/science_fiction.json",
    )

    assert items == []


def test_generic_source_parser_walks_nested_jsonld_and_normalizes_dates():
    payload = {
        "@context": "https://schema.org",
        "@type": "WebPage",
        "mainEntity": {
            "@type": "Book",
            "name": "Nested Book",
            "author": [{"@type": "Person", "name": "A Writer"}],
            "description": "<p>A nested description.</p>",
            "image": {"@type": "ImageObject", "url": "/covers/nested.jpg"},
            "url": "/books/nested-book",
            "datePublished": "2025-03",
            "genre": ["Science fiction", "Adventure"],
        },
    }
    items = parse_book_items(
        json.dumps(payload).encode(),
        "application/ld+json",
        "https://publisher.example/books/nested-book",
    )

    assert items == [
        {
            "title": "Nested Book",
            "author": "A Writer",
            "description": "A nested description.",
            "cover_url": "https://publisher.example/covers/nested.jpg",
            "source_url": "https://publisher.example/books/nested-book",
            "release_date": "2025-03-01",
            "date_kind": "month",
            "genres": ["Science fiction", "Adventure"],
        }
    ]


def test_generic_source_parser_handles_semantic_cards_and_publisher_heading_pairs():
    cards = b'''<article class="book-blurb"><div class="blurb-details">
      <a href="/books/guardian"><h2 class="book-title">A Guardian and a Thief</h2></a>
      <span class="author-name">by Megha Majumdar</span>
      <div class="genres"><span class="genre-tag">Fiction</span></div>
      <div class="blurb-content"><p>A story about loyalty and theft.</p><span class="byline">- A Reviewer</span></div>
      <img data-lazy-src="/covers/guardian.jpg" src="data:image/svg+xml;base64,placeholder">
    </div></article>'''
    card_items = parse_book_items(cards, "text/html", "https://bookriot.example/best-books-of-2025/")
    assert card_items == [
        {
            "title": "A Guardian and a Thief",
            "author": "Megha Majumdar",
            "description": "A story about loyalty and theft.",
            "cover_url": "https://bookriot.example/covers/guardian.jpg",
            "source_url": "https://bookriot.example/books/guardian",
            "release_date": None,
            "date_kind": "",
            "genres": ["Fiction"],
        }
    ]

    missing_author = b'''<article class="book-blurb"><h2 class="book-title">Missing Author</h2></article>''' + cards
    bounded_items = parse_book_items(missing_author, "text/html", "https://bookriot.example/best-books-of-2025/")
    assert len(bounded_items) == 1 and bounded_items[0]["title"] == "A Guardian and a Thief"

    microdata = b'''<div itemscope itemtype="https://schema.org/Book">
      <h2 itemprop="name">A Microdata Book</h2>
      <span itemprop="author">A Microdata Writer</span>
      <a itemprop="url" href="/books/microdata"></a>
      <meta itemprop="image" content="/covers/microdata.jpg">
      <time itemprop="datePublished" datetime="2027">2027</time>
    </div>'''
    microdata_items = parse_book_items(microdata, "text/html", "https://publisher.example/list")
    assert microdata_items == [
        {
            "title": "A Microdata Book",
            "author": "A Microdata Writer",
            "description": "",
            "cover_url": "https://publisher.example/covers/microdata.jpg",
            "source_url": "https://publisher.example/books/microdata",
            "release_date": "2027-01-01",
            "date_kind": "year",
            "genres": [],
        }
    ]

    publisher = b'''<section>
      <h3><a href="/books/call-and-response">Call and Response: Stories of the Fantastic</a></h3>
      <h4>Christopher Caldwell. Neon Hemlock, $28 (188p) ISBN 978-1-966503-14-9</h4>
      <p>A collection of fantastic stories.</p>
    </section>'''
    publisher_items = parse_book_items(publisher, "text/html", "https://publisher.example/books")
    assert publisher_items == [
        {
            "title": "Call and Response: Stories of the Fantastic",
            "author": "Christopher Caldwell",
            "description": "A collection of fantastic stories.",
            "cover_url": "",
            "source_url": "https://publisher.example/books/call-and-response",
            "isbn13": "9781966503149",
            "release_date": None,
            "date_kind": "",
            "genres": [],
        }
    ]

    contributor_markup = b'''<div class="contrib-wrap">
      <h2 class="contributors isbn-related 9780000000000 show">By <a href="/authors/writer">A Writer</a></h2>
      <h2 class="contributors isbn-related 9780000000001">By <a href="/authors/writer">A Writer</a></h2>
    </div>'''
    assert parse_book_items(contributor_markup, "text/html", "https://publisher.example/books/example") == []
    assert parse_book_items(b"<h2>About the author</h2><p>By A Writer</p>", "text/html", "https://publisher.example/about") == []


def test_generic_source_parser_keeps_distinct_unknown_author_books_and_prefers_precise_dates():
    payload = json.dumps([
        {
            "@type": "Book",
            "name": "Same Title",
            "url": "/books/one",
            "datePublished": "2027",
        },
        {
            "@type": "Book",
            "name": "Same Title",
            "url": "/books/two",
            "datePublished": "2027-03-04",
        },
    ]).encode()
    items = parse_book_items(payload, "application/json", "https://publisher.example/list")
    assert len(items) == 2
    assert [item["source_url"] for item in items] == [
        "https://publisher.example/books/one",
        "https://publisher.example/books/two",
    ]
    assert [item["release_date"] for item in items] == ["2027-01-01", "2027-03-04"]

    duplicate_payload = json.dumps([
        {"@type": "Book", "name": "One Book", "author": "A Writer", "url": "/books/one", "datePublished": "2027"},
        {"@type": "Book", "name": "One Book", "author": "A Writer", "url": "/books/one", "datePublished": "2027-03-04"},
    ]).encode()
    duplicate_items = parse_book_items(duplicate_payload, "application/json", "https://publisher.example/list")
    assert len(duplicate_items) == 1 and duplicate_items[0]["release_date"] == "2027-03-04"

    invalid_date = json.dumps(
        {"@type": "Book", "name": "Invalid Date", "author": "A Writer", "datePublished": "2027-02-30"}
    ).encode()
    invalid_items = parse_book_items(invalid_date, "application/json", "https://publisher.example/list")
    assert invalid_items[0]["release_date"] is None and invalid_items[0]["date_kind"] == ""


def test_source_parsers_handle_editorial_and_goodreads_blog_formats():
    editorial = b'''<section class="gh-content">
      <h3><em>Stranger Things: The Complete Scripts</em>
        <a href="https://bookshop.org/season-3">Season 3</a> and
        <a href="https://bookshop.org/season-4">Season 4</a>
        by The Duffer Brothers (December 9th)</h3>
      <h3><a href="https://store.gollancz.co.uk/loss-protocol">Loss Protocol</a>
        by Paul McAuley (February 12th)</h3>
    </section>'''
    editorial_items = parse_book_items(
        editorial,
        "text/html",
        "https://www.andrewliptak.com/sci-fi-fantasy-horror-books-february-2026-ashton-okorafor-mcauley/",
    )
    assert [(item["title"], item["author"]) for item in editorial_items] == [
        ("Stranger Things: The Complete Scripts Season 3", "The Duffer Brothers"),
        ("Stranger Things: The Complete Scripts Season 4", "The Duffer Brothers"),
        ("Loss Protocol", "Paul McAuley"),
    ]

    blog = b'''<div class="tooltipTrigger book" data-resource-id="42">
      <a href="/book/show/42-example"><img alt="Example Book (Series, #1)" src="https://i.gr-assets.com/example.jpg"></a>
    </div>
    <div class="tooltipTrigger book" data-resource-id="42">
      <a href="/book/show/42-example"><img alt="Example Book (Series, #1)" src="https://i.gr-assets.com/example.jpg"></a>
    </div>'''
    blog_items = parse_book_items(blog, "text/html", "https://www.goodreads.com/blog/show/3127")
    assert len(blog_items) == 1
    assert blog_items[0]["title"] == "Example Book (Series, #1)"
    assert blog_items[0]["author"] == "Unknown author"


@respx.mock
def test_goodreads_blog_tooltips_fill_author_and_metadata(monkeypatch):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )
    respx.get("https://93.184.216.34/").mock(
        return_value=httpx.Response(200, text="home", headers={"content-type": "text/html"})
    )
    respx.get("https://93.184.216.34/tooltips").mock(
        return_value=httpx.Response(
            200,
            json={
                "tooltips": {
                    "Book.42": """<section class='tooltip'>
                      <h2><a class='readable' href='/book/show/42-example'>Example Book</a></h2>
                      by <a class='authorName'>A Writer</a>
                      <div class='bookRatingAndPublishing'>published 2026</div>
                      <div class='addBookTipDescription'><span id='freeTextContainer42'>A description.</span></div>
                    </section>"""
                }
            },
        )
    )

    async def run():
        async with _source_client() as client:
            return await enrich_goodreads_blog_items(
                [
                    {
                        "title": "Example Book (Series, #1)",
                        "author": "Unknown author",
                        "description": "",
                        "cover_url": "",
                        "source_url": "https://www.goodreads.com/book/show/42-example",
                        "release_date": None,
                        "genres": [],
                    }
                ],
                client,
            )

    item = asyncio.run(run())[0]
    assert item["title"] == "Example Book"
    assert item["author"] == "A Writer"
    assert item["description"] == "A description."
    assert item["release_date"] == "2026-01-01"


@respx.mock
def test_source_fetch_follows_and_repins_public_redirects(monkeypatch):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )
    respx.get("https://93.184.216.34/list").mock(
        return_value=httpx.Response(
            302,
            headers={"location": "https://redirect.example.test/final"},
        )
    )
    final = respx.get("https://93.184.216.34/final").mock(
        return_value=httpx.Response(200, text="books", headers={"content-type": "text/plain"})
    )
    content, content_type = asyncio.run(fetch_bytes("https://books.example.test/list"))
    assert content == b"books" and content_type == "text/plain"
    assert final.calls[0].request.headers["host"] == "redirect.example.test"


def test_discover_feed_urls_rejects_non_default_ports():
    html_doc = b"""
    <html><head>
      <link rel="alternate" type="application/rss+xml" href="https://newsletter.example.test:8443/feed.xml" />
      <link rel="alternate" type="application/rss+xml" href="https://newsletter.example.test:443/default.xml" />
      <link rel="alternate" type="application/rss+xml" href="https://newsletter.example.test/plain.xml" />
    </head></html>
    """
    assert discover_feed_urls(html_doc, "https://newsletter.example.test/archive/") == [
        "https://newsletter.example.test/default.xml",
        "https://newsletter.example.test/plain.xml",
    ]


def test_discover_feed_urls_resolves_relative_links_deduplicates_and_deprioritizes_comments():
    html_doc = b"""
    <html>
      <head>
        <link rel="stylesheet" href="/site.css" />
        <link rel="alternate" type="text/xml+oembed" href="/oembed.xml" />
        <link rel="alternate" type="application/rss+xml" title="Comments Feed" href="/comments/feed.xml#latest" />
        <link rel="alternate" type="application/rss+xml" href="http://newsletter.example.test/insecure.xml" />
        <link rel="alternate" type="application/rss+xml" href="https://localhost/local.xml" />
        <link rel="alternate" type="application/rss+xml" href="https://127.0.0.1/loopback.xml" />
        <link rel="alternate" type="application/rss+xml" href="/archive/index.html#self" />
        <link rel="alternate" type="application/rss+xml" href="https://newsletter.example.test/#root" />
        <link rel="alternate" type="application/rss+xml; charset=utf-8" title="Main RSS" href="feed.xml#top" />
        <link rel="alternate" type="application/rss+xml" href="https://newsletter.example.test/archive/feed.xml" />
        <link rel="ALTERNATE" type="APPLICATION/ATOM+XML" title="Atom Feed" href="../feeds/books.atom#entries" />
      </head>
    </html>
    """
    discovered = discover_feed_urls(
        html_doc,
        "https://newsletter.example.test/archive/index.html",
        original_url="https://newsletter.example.test",
    )
    assert discovered == [
        "https://newsletter.example.test/archive/feed.xml",
        "https://newsletter.example.test/feeds/books.atom",
        "https://newsletter.example.test/comments/feed.xml",
    ]


@respx.mock
def test_preview_source_autodiscovers_atom_after_redirect_and_prioritizes_populated_feed(
    monkeypatch,
):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )
    respx.get("https://93.184.216.34/").mock(
        return_value=httpx.Response(
            302,
            headers={"location": "https://www.newsletter.example.test/blog/"},
        )
    )
    respx.get("https://93.184.216.34/blog/").mock(
        return_value=httpx.Response(
            200,
            text="""
            <html>
              <head>
                <link rel="alternate" type="application/rss+xml" title="Post Comments" href="/blog/comments/feed.xml" />
                <link rel="alternate" type="application/rss+xml" title="Empty RSS" href="rss.xml" />
                <link rel="alternate" type="application/atom+xml" title="Books Atom" href="../atom.xml#feed" />
                <link rel="alternate" type="application/rss+xml" title="Backup RSS" href="/backup.xml" />
              </head>
              <body><h1>Newsletter Home</h1><p>Weekly dispatches for readers.</p></body>
            </html>
            """,
            headers={"content-type": "text/html; charset=utf-8"},
        )
    )
    empty_rss = respx.get("https://93.184.216.34/blog/rss.xml").mock(
        return_value=httpx.Response(
            200,
            text='<?xml version="1.0"?><rss version="2.0"><channel><title>Empty</title></channel></rss>',
            headers={"content-type": "application/rss+xml"},
        )
    )
    atom_feed = respx.get("https://93.184.216.34/atom.xml").mock(
        return_value=httpx.Response(
            200,
            text="""
            <feed xmlns="http://www.w3.org/2005/Atom">
              <title>Book Dispatches</title>
              <entry>
                <title>The Left Hand of Darkness</title>
                <author><name>Ursula K. Le Guin</name></author>
                <link rel="alternate" href="/posts/left-hand" />
                <summary>A classic science fiction novel.</summary>
              </entry>
            </feed>
            """,
            headers={"content-type": "application/atom"},
        )
    )
    backup_rss = respx.get("https://93.184.216.34/backup.xml").mock(
        return_value=httpx.Response(200, text="<rss/>", headers={"content-type": "application/rss+xml"})
    )
    comments_rss = respx.get("https://93.184.216.34/blog/comments/feed.xml").mock(
        return_value=httpx.Response(200, text="<rss/>", headers={"content-type": "application/rss+xml"})
    )

    _, _, redirected_url = asyncio.run(
        fetch_bytes("https://newsletter.example.test/", return_url=True)
    )
    assert redirected_url == "https://www.newsletter.example.test/blog/"

    preview = asyncio.run(preview_source("https://newsletter.example.test/"))
    assert preview["url"] == "https://www.newsletter.example.test/atom.xml"
    assert preview["title"] == "Book Dispatches"
    assert preview["content_type"] == "application/atom"
    assert preview["count"] == 1
    assert preview["sample"][0]["title"] == "The Left Hand of Darkness"
    assert preview["sample"][0]["author"] == "Ursula K. Le Guin"
    assert (
        preview["sample"][0]["source_url"]
        == "https://www.newsletter.example.test/posts/left-hand"
    )
    assert empty_rss.called and atom_feed.called and backup_rss.called
    assert not comments_rss.called


@respx.mock
def test_autodiscovery_enforces_ssrf_caps_fetches_and_keeps_direct_html_single_fetch(
    monkeypatch,
):
    def fake_getaddrinfo(host, port, *args, **kwargs):
        ip = "127.0.0.1" if host == "private.example.test" else "93.184.216.34"
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    private_route = respx.get("https://127.0.0.1/internal.xml").mock(
        return_value=httpx.Response(200, text="<rss/>", headers={"content-type": "application/rss+xml"})
    )
    respx.get("https://93.184.216.34/empty-home").mock(
        return_value=httpx.Response(
            200,
            text="""
            <html><head>
              <link rel="alternate" type="application/rss+xml" href="http://books.example.test/http-only.xml" />
              <link rel="alternate" type="application/rss+xml" href="https://private.example.test/internal.xml" />
              <link rel="alternate" type="application/rss+xml" href="/nested-html" />
              <link rel="alternate" type="application/rss+xml" href="/redirect-private" />
              <link rel="alternate" type="application/rss+xml" href="/empty-3.xml" />
              <link rel="alternate" type="application/rss+xml" href="/fourth.xml" />
            </head><body><p>No books directly on homepage.</p></body></html>
            """,
            headers={"content-type": "text/html"},
        )
    )
    nested_html = respx.get("https://93.184.216.34/nested-html").mock(
        return_value=httpx.Response(
            200,
            text='<html><head><link rel="alternate" type="application/rss+xml" href="/nested.xml" /></head></html>',
            headers={"content-type": "text/html"},
        )
    )
    nested_feed = respx.get("https://93.184.216.34/nested.xml").mock(
        return_value=httpx.Response(200, text="<rss/>", headers={"content-type": "application/rss+xml"})
    )
    redirect_private = respx.get("https://93.184.216.34/redirect-private").mock(
        return_value=httpx.Response(
            302, headers={"location": "https://private.example.test/internal.xml"}
        )
    )
    empty_three = respx.get("https://93.184.216.34/empty-3.xml").mock(
        return_value=httpx.Response(
            200,
            text='<?xml version="1.0"?><rss version="2.0"><channel></channel></rss>',
            headers={"content-type": "application/rss+xml"},
        )
    )
    fourth_feed = respx.get("https://93.184.216.34/fourth.xml").mock(
        return_value=httpx.Response(
            200,
            text='<?xml version="1.0"?><rss version="2.0"><channel><item><title>Unreached Book</title></item></channel></rss>',
            headers={"content-type": "application/rss+xml"},
        )
    )

    empty_preview = asyncio.run(preview_source("https://books.example.test/empty-home"))
    assert empty_preview["count"] == 0
    assert empty_preview["url"] == "https://books.example.test/empty-home"
    assert not private_route.called
    assert nested_html.called and redirect_private.called and empty_three.called
    assert not nested_feed.called
    assert not fourth_feed.called

    respx.get("https://93.184.216.34/direct-books").mock(
        return_value=httpx.Response(
            200,
            text="""
            <html>
              <head>
                <link rel="alternate" type="application/rss+xml" href="/unused-feed.xml" />
                <script type="application/ld+json">
                  {"@type": "Book", "name": "Direct JSON-LD Book", "author": "A Writer"}
                </script>
              </head>
              <body></body>
            </html>
            """,
            headers={"content-type": "text/html"},
        )
    )
    unused_feed = respx.get("https://93.184.216.34/unused-feed.xml").mock(
        return_value=httpx.Response(200, text="<rss/>", headers={"content-type": "application/rss+xml"})
    )
    direct_preview = asyncio.run(
        preview_source("https://books.example.test/direct-books", lifecycle="one_time")
    )
    assert direct_preview["count"] == 1
    assert direct_preview["url"] == "https://books.example.test/direct-books"
    assert not unused_feed.called

    permanent_fallback = asyncio.run(
        preview_source("https://books.example.test/direct-books", lifecycle="permanent")
    )
    assert permanent_fallback["count"] == 1
    assert permanent_fallback["url"] == "https://books.example.test/direct-books"
    assert unused_feed.called


def test_discover_feed_urls_supports_json_feed_and_skips_generic_rest_links():
    html_doc = b"""
    <html>
      <head>
        <link rel="alternate" type="application/json" title="JSON" href="/wp-json/wp/v2/pages/42" />
        <link rel="alternate" type="application/json" title="WP REST Feed" href="/wp-json/wp/v2/posts" />
        <link rel="alternate https://api.w.org/" type="application/json" title="WP Custom REST Feed" href="/custom-api/feed" />
        <link rel="alternate http://api.w.org" type="application/feed+json" href="/custom-api/root.json" />
        <link rel="alternate https://example.org/https://api.w.org/" type="application/feed+json" href="/curated.json" />
        <link rel="alternate" type="application/json" href="/?rest_route=/wp/v2/posts" />
        <link rel="alternate" type="application/json+oembed" href="/wp-json/oembed/1.0/embed?url=https%3A%2F%2Fnewsletter.example.test%2Fbook-feed" />
        <link rel="alternate" type="application/json" title="oEmbed Feed" href="/oembed.json?url=https%3A%2F%2Fnewsletter.example.test%2Fpost" />
        <link rel="alternate" type="application/json" title="JSON" href="/api/config.json" />
        <link rel="alternate" type="application/json" href="/api/share?url=https%3A%2F%2Fnewsletter.example.test%2Ffeed" />
        <link rel="alternate" type="application/json" title="Reader Feedback" href="/feedback.json" />
        <link rel="alternate" type="application/feed+json" href="http://newsletter.example.test/insecure.json" />
        <link rel="alternate" type="application/feed+json" href="https://127.0.0.1/local.json" />
        <link rel="alternate" type="application/feed+json" title="Comments JSON" href="/comments/feed.json#latest" />
        <link rel="alternate" type="application/feed+json; charset=utf-8" href="index.json#main" />
        <link rel="alternate" type="application/json" title="Book Reviews Feed" href="/posts.json" />
        <link rel="alternate feed" type="application/json" href="/dispatches.json" />
        <link rel="alternate" type="application/json" href="../feeds/books.json" />
        <link rel="alternate" type="application/json" href="/?feed=json" />
      </head>
    </html>
    """
    discovered = discover_feed_urls(
        html_doc,
        "https://newsletter.example.test/blog/",
        original_url="https://newsletter.example.test",
    )
    assert discovered == [
        "https://newsletter.example.test/curated.json",
        "https://newsletter.example.test/blog/index.json",
        "https://newsletter.example.test/posts.json",
        "https://newsletter.example.test/dispatches.json",
        "https://newsletter.example.test/feeds/books.json",
        "https://newsletter.example.test/?feed=json",
        "https://newsletter.example.test/comments/feed.json",
    ]


def test_json_feed_detection_and_parsing_supports_v1_and_v1_1_and_rejects_non_feed_json(
    monkeypatch,
):
    feed_v1_1 = {
        "version": "https://jsonfeed.org/version/1.1",
        "title": "Book Dispatches",
        "authors": [{"name": "Editorial Desk"}],
        "items": [
            {
                "id": "microblog-1",
                "content_text": "Short untitled note that should be skipped.",
            },
            {
                "id": "post-1",
                "title": "The Spear Cuts Through Water",
                "authors": [{"name": "Simon Jimenez"}, {"name": "Guest Critic"}],
                "summary": "  A mythic fantasy epic.  ",
                "content_html": "<p>Full review body that should not override summary.</p>",
                "url": "/reviews/spear-cuts-through-water",
                "external_url": "https://www.amazon.com/dp/0593156560",
                "image": "/images/spear.jpg",
                "date_published": "2025-09-12T14:30:00Z",
                "tags": ["Fantasy", "fantasy", "Staff Picks", "Speculative Fiction"],
            },
            {
                "id": "post-2",
                "title": "Chain-Gang All-Stars",
                "summary": "",
                "content_text": "A sharp near-future satire.",
                "url": "javascript:alert(1)",
                "external_url": "books/chain-gang",
                "image": "http://newsletter.example.test/insecure.jpg",
                "banner_image": "https://covers.openlibrary.org/b/id/128945-L.jpg#top",
                "date_published": "2023-05",
                "isbn13": "9780593446638",
                "isbn10": "0593446631",
            },
            {
                "id": "post-3",
                "title": "Piranesi",
                "author": {"name": "Susanna Clarke"},
                "content_html": "<p>A house of <em>infinite</em> halls &amp; tides.</p>",
                "image": "https://untrusted.other.test/cover.jpg",
                "banner_image": "/banners/piranesi.png",
                "date_published": "2020",
                "isbn": "9781635575633",  # invalid checksum
            },
        ],
    }
    raw_v1_1 = b"\xef\xbb\xbf  \n" + json.dumps(feed_v1_1).encode("utf-8")
    assert ingestion._is_json_feed_payload(feed_v1_1)
    assert ingestion._is_feed_response(raw_v1_1, "application/feed+json; charset=utf-8")
    assert ingestion._is_feed_response(raw_v1_1, "text/plain")

    monkeypatch.setattr(settings, "source_max_items", 2)
    capped = parse_book_items(raw_v1_1, "application/feed+json", "https://newsletter.example.test/blog/feed.json")
    assert len(capped) == 2

    monkeypatch.setattr(settings, "source_max_items", 250)
    parsed = parse_book_items(raw_v1_1, "text/plain; charset=utf-8", "https://newsletter.example.test/blog/feed.json")
    assert len(parsed) == 3

    first, second, third = parsed
    assert first["title"] == "The Spear Cuts Through Water"
    assert first["author"] == "Simon Jimenez, Guest Critic"
    assert first["description"] == "A mythic fantasy epic."
    assert first["source_url"] == "https://newsletter.example.test/reviews/spear-cuts-through-water"
    assert first["cover_url"] == "https://newsletter.example.test/images/spear.jpg"
    assert first["release_date"] == "2025-09-12"
    assert first["date_kind"] == "day"
    assert first["genres"] == ["Fantasy", "Speculative Fiction"]
    assert first["isbn10"] == "0593156560"
    assert first["isbn13"] == "9780593156568"

    assert second["title"] == "Chain-Gang All-Stars"
    assert second["author"] == "Editorial Desk"
    assert second["description"] == "A sharp near-future satire."
    assert second["source_url"] == "https://newsletter.example.test/blog/books/chain-gang"
    assert second["cover_url"] == "https://covers.openlibrary.org/b/id/128945-L.jpg"
    assert second["release_date"] == "2023-05-01"
    assert second["date_kind"] == "month"
    assert second["isbn13"] == "9780593446638"
    assert second["isbn10"] == "0593446631"

    assert third["title"] == "Piranesi"
    assert third["author"] == "Susanna Clarke"
    assert third["description"] == "A house of infinite halls & tides."
    assert third["source_url"] == "https://newsletter.example.test/blog/feed.json"
    assert third["cover_url"] == "https://newsletter.example.test/banners/piranesi.png"
    assert third["release_date"] == "2020-01-01"
    assert third["date_kind"] == "year"
    assert "isbn13" not in third and "isbn10" not in third

    feed_v1_0 = {
        "version": "https://jsonfeed.org/version/1",
        "title": "Minimal V1 Feed",
        "author": {"name": "Legacy Feed Author"},
        "items": [{"id": "1", "title": "A Psalm for the Wild-Built"}],
    }
    parsed_v1_0 = parse_book_items(
        json.dumps(feed_v1_0).encode("utf-8"),
        "application/json",
        "https://newsletter.example.test/feed.json",
    )
    assert len(parsed_v1_0) == 1
    assert parsed_v1_0[0]["title"] == "A Psalm for the Wild-Built"
    assert parsed_v1_0[0]["author"] == "Legacy Feed Author"

    for non_feed in (
        b'{"items": [{"title": "Missing version"}]}',
        b'{"version": "https://jsonfeed.org/version/2", "items": [{"title": "Wrong major"}]}',
        b'{"version": "https://jsonfeed.org/version/1.1", "items": "not-a-list"}',
        b'[{"id": 1, "title": {"rendered": "WP REST post"}}]',
        b"{invalid json",
    ):
        assert not ingestion._is_feed_response(non_feed, "application/feed+json")
        assert not ingestion._is_feed_response(non_feed, "application/json")
        assert parse_book_items(non_feed, "application/json", "https://newsletter.example.test/api.json") == []

    jsonld_book = json.dumps(
        {"@context": "https://schema.org", "@type": "Book", "name": "Schema Book", "author": "Schema Author"}
    ).encode("utf-8")
    assert parse_book_items(jsonld_book, "application/ld+json", "https://newsletter.example.test/book.json")[0][
        "title"
    ] == "Schema Book"


@respx.mock
def test_preview_and_scan_source_autodiscover_json_feed_and_resolve_urls(database, monkeypatch):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )
    monkeypatch.setattr(ingestion, "enrich_book_metadata", lambda items: asyncio.sleep(0, result=items))

    respx.get("https://93.184.216.34/").mock(
        return_value=httpx.Response(
            200,
            text="""
            <html>
              <head>
                <link rel="alternate" type="application/json" title="JSON" href="/wp-json/wp/v2/pages/1" />
                <link rel="alternate" type="application/json" href="/wp-json/oembed/1.0/embed?url=https%3A%2F%2Fnewsletter.example.test%2F" />
                <link rel="alternate" type="application/json" title="Feed Status" href="/status-feed.json" />
                <link rel="alternate" type="application/feed+json" title="Books JSON Feed" href="/feed.json#entries" />
              </head>
              <body><p>Subscribe for weekly book notes.</p></body>
            </html>
            """,
            headers={"content-type": "text/html; charset=utf-8"},
        )
    )
    wp_rest = respx.get("https://93.184.216.34/wp-json/wp/v2/pages/1").mock(
        return_value=httpx.Response(200, json={"id": 1}, headers={"content-type": "application/json"})
    )
    wp_oembed = respx.get("https://93.184.216.34/wp-json/oembed/1.0/embed").mock(
        return_value=httpx.Response(200, json={"type": "rich"}, headers={"content-type": "application/json"})
    )
    non_feed_json = respx.get("https://93.184.216.34/status-feed.json").mock(
        return_value=httpx.Response(
            200,
            json={
                "@context": "https://schema.org",
                "@type": "Book",
                "name": "Should Not Parse From Non-Feed Autodiscovery",
                "author": "Ignored Author",
            },
            headers={"content-type": "application/json"},
        )
    )
    respx.get("https://93.184.216.34/feed.json").mock(
        return_value=httpx.Response(
            301,
            headers={"location": "https://www.newsletter.example.test/feeds/books.json#top"},
        )
    )
    json_feed = respx.get("https://93.184.216.34/feeds/books.json").mock(
        return_value=httpx.Response(
            200,
            text=json.dumps(
                {
                    "version": "https://jsonfeed.org/version/1.1",
                    "title": "Weekly Books",
                    "items": [
                        {
                            "id": "entry-1",
                            "title": "Martyr!",
                            "authors": [{"name": "Kaveh Akbar"}],
                            "summary": "A poet searches for meaning across art and grief.",
                            "url": "../posts/martyr",
                            "image": "../assets/martyr-cover.jpg",
                            "date_published": "2024-01-23T08:00:00Z",
                            "tags": ["Literary Fiction"],
                        }
                    ],
                }
            ),
            headers={"content-type": "text/plain; charset=utf-8"},
        )
    )

    preview = asyncio.run(preview_source("https://newsletter.example.test/"))
    assert not wp_rest.called
    assert not wp_oembed.called
    assert non_feed_json.called
    assert json_feed.called
    assert preview["url"] == "https://www.newsletter.example.test/feeds/books.json"
    assert preview["content_type"] == "text/plain; charset=utf-8"
    assert preview["count"] == 1
    assert preview["sample"][0]["title"] == "Martyr!"
    assert preview["sample"][0]["author"] == "Kaveh Akbar"
    assert preview["sample"][0]["source_url"] == "https://www.newsletter.example.test/posts/martyr"
    assert preview["sample"][0]["cover_url"] == "https://www.newsletter.example.test/assets/martyr-cover.jpg"
    assert preview["sample"][0]["genres"] == ["Literary Fiction"]

    with transaction() as con:
        cursor = con.execute(
            "INSERT INTO sources(name, url) VALUES(?, ?)",
            ("Weekly Books", preview["url"]),
        )
    source = row("SELECT * FROM sources WHERE id=?", (cursor.lastrowid,))
    assert asyncio.run(scan_source(source)) == 1
    stored_candidate = row(
        "SELECT * FROM candidates WHERE normalized_key=?",
        (normalize_key("Martyr!", "Kaveh Akbar"),),
    )
    assert stored_candidate["source_url"] == "https://www.newsletter.example.test/posts/martyr"
    assert stored_candidate["cover_url"] == "https://www.newsletter.example.test/assets/martyr-cover.jpg"
    assert stored_candidate["release_date"] == "2024-01-23"
    assert json.loads(stored_candidate["genres"]) == ["Literary Fiction"]


@respx.mock
def test_source_endpoints_persist_resolved_feed_url_and_reject_duplicate_canonical_feed(
    database, monkeypatch
):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )
    for path in ("/", "/about"):
        respx.get(f"https://93.184.216.34{path}").mock(
            return_value=httpx.Response(
                200,
                text='<html><head><link rel="alternate" type="application/rss+xml" href="/feed.xml" /></head></html>',
                headers={"content-type": "text/html"},
            )
        )
    respx.get("https://93.184.216.34/feed.xml").mock(
        return_value=httpx.Response(
            200,
            text="""<?xml version="1.0"?>
            <rss version="2.0"><channel>
              <item><title>Orbital</title><author>Samantha Harvey</author></item>
            </channel></rss>""",
            headers={"content-type": "application/rss+xml"},
        )
    )

    with TestClient(app, headers=authenticated_headers()) as client:
        first_preview = client.post(
            "/api/sources/preview", json={"url": "https://newsletter.example.test/"}
        )
        assert first_preview.status_code == 200
        assert first_preview.json()["url"] == "https://newsletter.example.test/feed.xml"
        assert first_preview.json()["count"] == 1

        created = client.post(
            "/api/sources",
            json={
                "name": "newsletter.example.test",
                "url": first_preview.json()["url"],
                "enabled": False,
            },
        )
        assert created.status_code == 200
        stored = row("SELECT name, url FROM sources WHERE id=?", (created.json()["id"],))
        assert stored["name"] == "newsletter.example.test"
        assert stored["url"] == "https://newsletter.example.test/feed.xml"

        second_preview = client.post(
            "/api/sources/preview", json={"url": "https://newsletter.example.test/about"}
        )
        assert second_preview.status_code == 200
        assert second_preview.json()["url"] == "https://newsletter.example.test/feed.xml"

        duplicate = client.post(
            "/api/sources",
            json={
                "name": "Duplicate feed",
                "url": second_preview.json()["url"],
                "enabled": False,
            },
        )
        assert duplicate.status_code == 409
        assert "already exists" in duplicate.json()["detail"]

@respx.mock
def test_scan_source_persists_provider_metadata(database, monkeypatch):
    url = "https://openlibrary.org/subjects/science_fiction.json?limit=1"
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args, **kwargs: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))])
    with transaction() as con:
        cursor = con.execute("INSERT INTO sources(name,url) VALUES(?,?)", ("Test source", url))
    respx.get("https://93.184.216.34/subjects/science_fiction.json?limit=1").mock(return_value=httpx.Response(200, json={"works": [{"title": "A New World", "authors": [{"name": "A Writer"}], "cover_id": 42, "key": "/works/OL1W", "subject": ["Science fiction"]}]}))
    source = row("SELECT * FROM sources WHERE id=?", (cursor.lastrowid,))
    assert asyncio.run(scan_source(source)) == 1
    candidate = row("SELECT * FROM candidates WHERE title='A New World'")
    assert json.loads(candidate["genres"]) == ["Science fiction"]
    assert candidate["source_url"] == "https://openlibrary.org/works/OL1W"


def test_open_library_trending_source_imports_author_names_and_sets_ok_status(database, monkeypatch):
    url = "https://openlibrary.org/trending/weekly"
    payload = json.dumps(
        {
            "works": [
                {
                    "key": "/works/OL17930368W",
                    "title": "Atomic Habits",
                    "author_name": ["James Clear"],
                    "cover_i": 12539702,
                    "first_publish_year": 2018,
                }
            ]
        }
    ).encode()

    async def fake_fetch(_url):
        return payload, "application/json"

    async def fake_enrich(items):
        return items

    monkeypatch.setattr(ingestion, "fetch_bytes", fake_fetch)
    monkeypatch.setattr(ingestion, "enrich_book_metadata", fake_enrich)
    with transaction() as con:
        cursor = con.execute("INSERT INTO sources(name,url) VALUES(?,?)", ("Open Library trending", url))

    source = row("SELECT * FROM sources WHERE id=?", (cursor.lastrowid,))
    assert asyncio.run(scan_source(source)) == 1
    candidate = row("SELECT * FROM candidates WHERE normalized_key=?", (normalize_key("Atomic Habits", "James Clear"),))
    assert candidate["source_url"] == "https://openlibrary.org/works/OL17930368W"
    assert row("SELECT last_status FROM sources WHERE id=?", (cursor.lastrowid,))["last_status"] == "ok:1"


def test_scan_source_preserves_existing_description_and_merges_genres(database, monkeypatch):
    async def fake_fetch(_url):
        return "application/json", [
            {
                "title": "Curated Work",
                "author": "A Writer",
                "description": "A longer catalog description that must not replace the curated copy.",
                "genres": ["Literary fiction", "Family life"],
            }
        ]

    async def no_enrichment(items):
        return items

    monkeypatch.setattr("afterword_engine.ingestion._fetch_and_parse_source", fake_fetch)
    monkeypatch.setattr("afterword_engine.ingestion.enrich_book_metadata", no_enrichment)
    with transaction() as con:
        builtin_id = con.execute("SELECT id FROM sources WHERE url='builtin://upcoming'").fetchone()[0]
        source_id = con.execute(
            "INSERT INTO sources(name,url) VALUES(?,?)",
            ("Metadata merge source", "https://example.com/metadata-merge"),
        ).lastrowid
        candidate_id = con.execute(
            """INSERT INTO candidates(title,author,description,source_url,source_id,genres,normalized_key)
            VALUES(?,?,?,?,?,?,?)""",
            (
                "Curated Work",
                "A Writer",
                "Curated publisher description.",
                "https://example.com/curated",
                builtin_id,
                '["Curated genre"]',
                normalize_key("Curated Work", "A Writer"),
            ),
        ).lastrowid

    source = row("SELECT * FROM sources WHERE id=?", (source_id,))
    assert asyncio.run(scan_source(source)) == 1
    candidate = row("SELECT * FROM candidates WHERE id=?", (candidate_id,))
    assert candidate["description"] == "Curated publisher description."
    assert json.loads(candidate["genres"]) == ["Curated genre", "Literary fiction", "Family life"]


def test_source_filters_match_genres_and_keep_untagged_books():
    items = [
        {"title": "Fantasy book", "genres": ["Fantasy"]},
        {"title": "Romance book", "genres": ["Romance"]},
        {"title": "Untagged book", "genres": []},
    ]
    filters = normalize_source_filters(
        {"include_genres": ["fantasy"], "exclude_genres": ["romance"]}
    )
    assert filters == {"include_genres": ["fantasy"], "exclude_genres": ["romance"]}
    assert [item["title"] for item in filter_source_items(items, filters)] == ["Fantasy book"]
    assert [item["title"] for item in filter_source_items(items, {"exclude_genres": ["romance"]})] == [
        "Fantasy book",
        "Untagged book",
    ]
    assert filter_source_items(
        [{"title": "Cartography", "genres": ["Cartography"]}],
        {"include_genres": ["art"]},
    ) == []
    assert filter_source_items(
        [{"title": "Generic fiction", "genres": ["Fiction"]}],
        {"include_genres": ["Science fiction"]},
    ) == []


def test_parse_book_items_extracts_rss_and_atom_categories_and_strips_noise():
    rss = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0">
      <channel>
        <title>Publisher Dispatches</title>
        <item>
          <title>A Memory Called Empire</title>
          <author>Arkady Martine</author>
          <link>https://books.example.test/memory-called-empire</link>
          <category>Science Fiction</category>
          <category domain="https://books.example.test/topics">Space Opera</category>
          <category>science-fiction</category>
        </item>
        <item>
          <title>Editorial Weekly Pick</title>
          <author>A Critic</author>
          <link>https://books.example.test/weekly-pick</link>
          <category>Staff Picks</category>
          <category>813.54</category>
          <category>12345</category>
        </item>
      </channel>
    </rss>"""
    rss_items = parse_book_items(
        rss, "application/rss+xml", "https://books.example.test/feed.xml"
    )
    assert len(rss_items) == 2
    assert rss_items[0]["genres"] == ["Science Fiction", "Space Opera"]
    assert rss_items[1]["genres"] == []

    atom = b"""<?xml version="1.0" encoding="UTF-8"?>
    <feed xmlns="http://www.w3.org/2005/Atom">
      <title>Speculative Releases</title>
      <entry>
        <title>The Spear Cuts Through Water</title>
        <author><name>Simon Jimenez</name></author>
        <link href="https://books.example.test/spear" />
        <category term="science-fiction" label="Science Fiction" />
        <category term="sff" label="Speculative Fiction" />
        <category term="Epic Fantasy" />
      </entry>
    </feed>"""
    atom_items = parse_book_items(
        atom, "application/atom+xml", "https://books.example.test/atom.xml"
    )
    assert len(atom_items) == 1
    assert atom_items[0]["genres"] == [
        "Science Fiction",
        "Speculative Fiction",
        "sff",
        "Epic Fantasy",
    ]


def test_parse_book_items_extracts_entry_html_books_across_rss_atom_and_json_feeds_without_byline_pollution(
    monkeypatch,
):
    rss = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"
         xmlns:dc="http://purl.org/dc/elements/1.1/"
         xmlns:content="http://purl.org/rss/1.0/modules/content/">
      <channel>
        <title>Speculative Dispatches</title>
        <item>
          <title>State of Speculative Publishing This Spring</title>
          <dc:creator>Alex Journalist</dc:creator>
          <description>&lt;p&gt;Industry notes and convention updates without book listings.&lt;/p&gt;</description>
          <link>https://newsletter.example.test/posts/publishing-notes</link>
        </item>
        <item>
          <title>10 Sci-Fi Books Arriving in February 2026</title>
          <dc:creator>Alex Journalist</dc:creator>
          <enclosure url="https://newsletter.example.test/images/roundup-banner.jpg" type="image/jpeg" length="12000" />
          <description>Here are the biggest releases arriving this month.</description>
          <category>Science Fiction</category>
          <category>Books</category>
          <content:encoded><![CDATA[
            <h3><a href="https://bookshop.org/p/books/loss-protocol">Loss Protocol</a> by Paul McAuley (February 12th)</h3>
            <p>Deep-space salvage goes wrong.</p>
            <article class="book-card">
              <h3 class="book-title"><a href="/books/guardian">A Guardian and a Thief</a></h3>
              <span class="author-name">by Megha Majumdar</span>
              <span class="genre-tag">Literary Fiction</span>
              <div class="description"><p>Loyalty and survival in a flooded city.</p></div>
              <img data-lazy-src="/covers/guardian.jpg" src="data:image/svg+xml;base64,placeholder" />
            </article>
          ]]></content:encoded>
          <link>https://newsletter.example.test/2026/02/february-books</link>
        </item>
        <item>
          <title>Midweek Classic Spotlight</title>
          <dc:creator>Alex Journalist</dc:creator>
          <enclosure url="https://newsletter.example.test/covers/dune.jpg" type="image/jpeg" length="14000" />
          <category>Classic Science Fiction</category>
          <description>&amp;lt;script type=&amp;quot;application/ld+json&amp;quot;&amp;gt;{&amp;quot;@context&amp;quot;:&amp;quot;https://schema.org&amp;quot;,&amp;quot;@type&amp;quot;:&amp;quot;Book&amp;quot;,&amp;quot;name&amp;quot;:&amp;quot;Dune&amp;quot;,&amp;quot;isbn&amp;quot;:&amp;quot;9780441172719&amp;quot;}&amp;lt;/script&amp;gt;&amp;lt;p&amp;gt;Paul Atreides arrives on Arrakis.&amp;lt;/p&amp;gt;</description>
          <link>https://newsletter.example.test/posts/dune-spotlight</link>
        </item>
        <item>
          <title>Book Review: Piranesi by Susanna Clarke</title>
          <dc:creator>Alex Journalist</dc:creator>
          <description>A boundless House of statues and tides.</description>
          <category>Fantasy</category>
          <link>https://newsletter.example.test/reviews/piranesi</link>
        </item>
        <item>
          <title>The Left Hand of Darkness</title>
          <author_name>Ursula K. Le Guin</author_name>
          <book_description>An envoy visits the winter planet Gethen.</book_description>
          <content:encoded><![CDATA[<h3>Compared with Ancillary Justice by Ann Leckie</h3><p>Comparative review note.</p>]]></content:encoded>
          <link>https://newsletter.example.test/books/gethen</link>
        </item>
      </channel>
    </rss>"""

    monkeypatch.setattr(settings, "source_max_items", 2)
    capped_rss = parse_book_items(
        rss, "application/rss+xml", "https://newsletter.example.test/rss.xml"
    )
    assert [(item["title"], item["author"]) for item in capped_rss] == [
        ("A Guardian and a Thief", "Megha Majumdar"),
        ("Loss Protocol", "Paul McAuley"),
    ]

    monkeypatch.setattr(settings, "source_max_items", 250)
    rss_items = parse_book_items(
        rss, "application/rss+xml", "https://newsletter.example.test/rss.xml"
    )
    assert [(item["title"], item["author"]) for item in rss_items] == [
        ("A Guardian and a Thief", "Megha Majumdar"),
        ("Loss Protocol", "Paul McAuley"),
        ("Dune", "Unknown author"),
        ("Piranesi", "Susanna Clarke"),
        ("The Left Hand of Darkness", "Ursula K. Le Guin"),
    ]
    by_title = {item["title"]: item for item in rss_items}
    assert by_title["Loss Protocol"]["release_date"] == "2026-02-12"
    assert by_title["Loss Protocol"]["cover_url"] == ""
    assert by_title["Loss Protocol"]["description"] == "Deep-space salvage goes wrong."
    assert by_title["Loss Protocol"]["genres"] == ["Science Fiction"]
    assert by_title["A Guardian and a Thief"]["cover_url"] == "https://newsletter.example.test/covers/guardian.jpg"
    assert by_title["A Guardian and a Thief"]["source_url"] == "https://newsletter.example.test/books/guardian"
    assert by_title["A Guardian and a Thief"]["genres"] == ["Literary Fiction"]
    assert by_title["Dune"]["isbn13"] == "9780441172719"
    assert by_title["Dune"]["cover_url"] == "https://newsletter.example.test/covers/dune.jpg"
    assert by_title["Dune"]["description"] == "Paul Atreides arrives on Arrakis."
    assert by_title["Dune"]["genres"] == ["Classic Science Fiction"]

    atom = b"""<?xml version="1.0" encoding="UTF-8"?>
    <feed xmlns="http://www.w3.org/2005/Atom">
      <title>Transfer Orbit</title>
      <entry>
        <title>Weekly Streaming Adaptation Notes</title>
        <author><name>Andrew Liptak</name></author>
        <link href="https://www.andrewliptak.com/streaming-notes/" />
        <summary>Adaptation news without book picks.</summary>
      </entry>
      <entry>
        <title>New Science Fiction Books Out This Week</title>
        <author><name>Andrew Liptak</name></author>
        <link href="https://www.andrewliptak.com/new-scifi-books-2026/" />
        <category term="Science Fiction" />
        <content type="xhtml">
          <div xmlns="http://www.w3.org/1999/xhtml">
            <h3><a href="https://bookshop.org/p/books/orbital">Orbital</a> by Samantha Harvey</h3>
            <p>Six astronauts orbit Earth over twenty-four hours.</p>
            <h3><a href="https://bookshop.org/p/books/translation-state">Translation State</a> by Ann Leckie</h3>
            <p>An interstellar mystery of identity and diplomacy.</p>
          </div>
        </content>
      </entry>
    </feed>"""
    atom_roundup = parse_book_items(
        atom, "application/atom+xml", "https://www.andrewliptak.com/atom.xml"
    )
    assert [(item["title"], item["author"], item["genres"]) for item in atom_roundup] == [
        ("Orbital", "Samantha Harvey", ["Science Fiction"]),
        ("Translation State", "Ann Leckie", ["Science Fiction"]),
    ]

    json_feed = {
        "version": "https://jsonfeed.org/version/1.1",
        "title": "Book Newsletter",
        "authors": [{"name": "Desk Editor"}],
        "home_page_url": "https://newsletter.example.test/",
        "feed_url": "https://newsletter.example.test/feed.json",
        "items": [
            {
                "id": "thread-1",
                "title": "Open Subscriber Discussion Thread",
                "content_html": "<p>Tell us what you are reading this weekend.</p>",
                "url": "/posts/open-thread",
            },
            {
                "id": "roundup-1",
                "title": "Spring Fantasy & Speculative Preview",
                "image": "/banners/spring-roundup.jpg",
                "summary": "Two standout speculative releases to preorder.",
                "tags": ["Fantasy", "Book Reviews"],
                "url": "/posts/spring-preview",
                "content_html": (
                    "<section>"
                    "<h3><a href='/books/call-and-response'>Call and Response</a></h3>"
                    "<h4>Christopher Caldwell. Neon Hemlock, $28 (188p) ISBN 978-1-966503-14-9</h4>"
                    "<p>Stories of the fantastic.</p>"
                    "<h3><a href='https://bookshop.org/p/books/spear'>The Spear Cuts Through Water</a> by Simon Jimenez</h3>"
                    "<p>A mythic journey across a fallen empire.</p>"
                    "</section>"
                ),
            },
            {
                "id": "review-1",
                "title": "Review of Martyr! by Kaveh Akbar",
                "authors": [{"name": "Desk Editor"}],
                "summary": "A poet searches for meaning across art and grief.",
                "url": "/reviews/martyr",
                "tags": ["Literary Fiction"],
            },
        ],
    }
    json_items = parse_book_items(
        json.dumps(json_feed).encode("utf-8"),
        "application/feed+json",
        "https://newsletter.example.test/feed.json",
    )
    assert [(item["title"], item["author"]) for item in json_items] == [
        ("Call and Response", "Christopher Caldwell"),
        ("The Spear Cuts Through Water", "Simon Jimenez"),
        ("Martyr!", "Kaveh Akbar"),
    ]
    assert json_items[0]["isbn13"] == "9781966503149"
    assert json_items[0]["cover_url"] == ""
    assert json_items[0]["description"] == "Stories of the fantastic."
    assert json_items[0]["genres"] == ["Fantasy"]
    assert json_items[1]["cover_url"] == ""
    assert json_items[1]["genres"] == ["Fantasy"]
    assert json_items[2]["author"] == "Kaveh Akbar"


@respx.mock
def test_roundup_feeds_autodiscover_and_pass_opml_sync_verification(database, monkeypatch):
    from afterword_engine.quality import APPLE_BOOKS_SEARCH, audit_candidates

    dns_map = {
        "www.andrewliptak.com": "93.184.216.34",
        "andrewliptak.com": "93.184.216.34",
        "dispatches.example.test": "93.184.216.35",
        "shelf.example.test": "93.184.216.36",
    }

    def fake_getaddrinfo(host, port, *args, **kwargs):
        ip = dns_map.get(str(host).lower().rstrip("."), "93.184.216.34")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)

    with transaction() as con:
        con.execute("UPDATE sources SET enabled=0 WHERE kind='web'")
        con.execute("DELETE FROM candidates")

    editorial_rss = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"
         xmlns:dc="http://purl.org/dc/elements/1.1/"
         xmlns:content="http://purl.org/rss/1.0/modules/content/">
      <channel>
        <title>Transfer Orbit</title>
        <link>https://www.andrewliptak.com/</link>
        <item>
          <title>Convention Schedule and Travel Notes</title>
          <dc:creator>Andrew Liptak</dc:creator>
          <description>&lt;p&gt;Panels and travel plans for the month.&lt;/p&gt;</description>
          <link>https://www.andrewliptak.com/convention-schedule/</link>
        </item>
        <item>
          <title>New Sci-Fi and Fantasy Books in February 2026</title>
          <dc:creator>Andrew Liptak</dc:creator>
          <link>https://www.andrewliptak.com/sci-fi-books-february-2026/</link>
          <category>Science Fiction</category>
          <content:encoded><![CDATA[
            <h3><a href="https://bookshop.org/p/books/loss-protocol">Loss Protocol</a> by Paul McAuley (February 12th)</h3>
            <p>Deep-space mystery aboard an abandoned station.</p>
            <script type="application/ld+json">
              {"@context": "https://schema.org", "@type": "Book", "name": "Dune", "isbn": "9780441172719"}
            </script>
          ]]></content:encoded>
        </item>
      </channel>
    </rss>"""

    essays_only_rss = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/">
      <channel>
        <title>Editorial Essays</title>
        <item>
          <title>Why Science Fiction Television Budgets Changed</title>
          <dc:creator>Andrew Liptak</dc:creator>
          <description>Commentary without books.</description>
          <link>https://www.andrewliptak.com/tv-budgets/</link>
        </item>
      </channel>
    </rss>"""

    respx.get("https://93.184.216.34/").mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            text=(
                "<html><head>"
                "<link rel='alternate' type='application/rss+xml' href='/essays.xml' />"
                "<link rel='alternate' type='application/rss+xml' href='/rss.xml' />"
                "</head><body><h1>Transfer Orbit</h1><p>Speculative fiction newsletter.</p></body></html>"
            ),
        )
    )
    respx.get("https://93.184.216.34/essays.xml").mock(
        return_value=httpx.Response(
            200, headers={"content-type": "application/rss+xml"}, content=essays_only_rss
        )
    )
    respx.get("https://93.184.216.34/rss.xml").mock(
        return_value=httpx.Response(
            200, headers={"content-type": "application/rss+xml"}, content=editorial_rss
        )
    )
    respx.get("https://93.184.216.35/feed.json").mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": "application/feed+json"},
            text=json.dumps(
                {
                    "version": "https://jsonfeed.org/version/1.1",
                    "title": "Weekend Book Roundup",
                    "authors": [{"name": "Newsletter Critic"}],
                    "items": [
                        {
                            "id": "housekeeping",
                            "title": "Holiday Mailbag",
                            "content_html": "<p>Reader questions and schedule updates.</p>",
                            "url": "https://dispatches.example.test/posts/mailbag",
                        },
                        {
                            "id": "roundup",
                            "title": "Two Must-Read Fantasy Novels",
                            "url": "https://dispatches.example.test/posts/two-novels",
                            "content_html": (
                                "<h3><a href='https://bookshop.org/p/books/piranesi'>Piranesi</a> by Susanna Clarke</h3>"
                                "<p>A house of infinite halls and statues.</p>"
                                "<h3><a href='https://bookshop.org/p/books/loss-protocol'>Loss Protocol</a> by Paul McAuley</h3>"
                                "<p>Deep-space mystery.</p>"
                            ),
                        },
                    ],
                }
            ),
        )
    )
    respx.get("https://93.184.216.36/atom.xml").mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": "application/atom+xml"},
            content=b"""<?xml version="1.0" encoding="UTF-8"?>
            <feed xmlns="http://www.w3.org/2005/Atom">
              <title>Reader Shelf</title>
              <entry>
                <title>Orbital</title>
                <author><name>Samantha Harvey</name></author>
                <link href="https://shelf.example.test/books/orbital" />
                <summary>Six astronauts circle Earth.</summary>
              </entry>
            </feed>""",
        )
    )

    def ol_handler(request: httpx.Request) -> httpx.Response:
        params = dict(request.url.params)
        query_blob = " ".join(str(v) for v in params.values())
        if params.get("isbn") == "9780441172719" or "Dune" in query_blob:
            return httpx.Response(
                200,
                json={
                    "docs": [
                        {
                            "key": "/works/OL893415W",
                            "title": "Dune",
                            "author_name": ["Frank Herbert"],
                            "isbn": ["9780441172719"],
                        }
                    ]
                },
            )
        if "Loss Protocol" in query_blob:
            return httpx.Response(
                200,
                json={
                    "docs": [
                        {
                            "key": "/works/OL900001W",
                            "title": "Loss Protocol",
                            "author_name": ["Paul McAuley"],
                            "isbn": ["9781399610001"],
                        }
                    ]
                },
            )
        if "Piranesi" in query_blob:
            return httpx.Response(
                200,
                json={
                    "docs": [
                        {
                            "key": "/works/OL20856847W",
                            "title": "Piranesi",
                            "author_name": ["Susanna Clarke"],
                            "isbn": ["9781635575637"],
                        }
                    ]
                },
            )
        if "Orbital" in query_blob:
            return httpx.Response(
                200,
                json={
                    "docs": [
                        {
                            "key": "/works/OL900002W",
                            "title": "Orbital",
                            "author_name": ["Samantha Harvey"],
                            "isbn": ["9780802161543"],
                        }
                    ]
                },
            )
        return httpx.Response(200, json={"docs": []})

    respx.get(OPEN_LIBRARY_SEARCH).mock(side_effect=ol_handler)
    respx.get(url__regex=r"^https://openlibrary\.org/works/OL\d+W\.json$").mock(
        return_value=httpx.Response(200, json={"description": "Catalog work description."})
    )
    respx.get(GOOGLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"items": []}))
    respx.get(APPLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"results": []}))

    preview = asyncio.run(preview_source("https://www.andrewliptak.com/"))
    assert preview["url"] == "https://www.andrewliptak.com/rss.xml"
    assert preview["count"] == 2
    assert [(item["title"], item["author"]) for item in preview["sample"]] == [
        ("Dune", "Unknown author"),
        ("Loss Protocol", "Paul McAuley"),
    ]

    opml_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <opml version="2.0">
      <body>
        <outline type="rss" text="Transfer Orbit" xmlUrl="https://www.andrewliptak.com/rss.xml" />
        <outline type="rss" text="Weekend Roundup" xmlUrl="https://dispatches.example.test/feed.json" />
        <outline type="rss" text="Reader Shelf" xmlUrl="https://shelf.example.test/atom.xml" />
      </body>
    </opml>"""

    headers = authenticated_headers()
    with TestClient(app) as client:
        imported = client.post(
            "/api/sources/opml",
            headers=headers,
            files={"file": ("roundups.opml", opml_xml, "text/x-opml")},
        )
        assert imported.status_code == 200, imported.text
        source_ids = tuple(imported.json()["source_ids"])
        assert len(source_ids) == 3

    sync_result = asyncio.run(handle_job("sync"))
    assert not sync_result["errors"]
    asyncio.run(audit_candidates(only_pending=False))
    main._reconcile_post_audit_sources()

    source_statuses = {
        item["name"]: item["last_status"]
        for item in rows("SELECT name, last_status FROM sources WHERE id IN (?,?,?)", source_ids)
    }
    assert source_statuses == {
        "Transfer Orbit": "ok:2",
        "Weekend Roundup": "ok:2",
        "Reader Shelf": "ok:1",
    }
    stored = {
        (item["title"], item["author"]): item["quality_status"]
        for item in rows(
            "SELECT c.title, c.author, q.quality_status "
            "FROM candidates c JOIN candidate_quality q ON q.candidate_id = c.id"
        )
    }
    assert stored == {
        ("Loss Protocol", "Paul McAuley"): "accepted",
        ("Dune", "Frank Herbert"): "accepted",
        ("Piranesi", "Susanna Clarke"): "accepted",
        ("Orbital", "Samantha Harvey"): "accepted",
    }


def test_scan_source_applies_filters_and_removes_stale_unmatched_candidates(database, monkeypatch):
    async def fake_fetch(_url):
        return "application/json", [
            {"title": "Keep fantasy", "author": "A Writer", "genres": ["Fantasy"]},
            {"title": "Drop romance", "author": "A Writer", "genres": ["Romance"]},
            {"title": "Keep untagged", "author": "A Writer", "genres": []},
        ]

    async def no_enrichment(items):
        return items

    monkeypatch.setattr("afterword_engine.ingestion._fetch_and_parse_source", fake_fetch)
    monkeypatch.setattr("afterword_engine.ingestion.enrich_book_metadata", no_enrichment)
    with transaction() as con:
        cursor = con.execute(
            "INSERT INTO sources(name,url,filters) VALUES(?,?,?)",
            (
                "Filtered source",
                "https://example.com/filtered",
                json.dumps({"include_genres": ["fantasy"]}),
            ),
        )
        con.execute(
            "INSERT INTO candidates(title,author,source_id,status,normalized_key) VALUES(?,?,?,?,?)",
            ("Stale book", "A Writer", cursor.lastrowid, "new", "stale book a writer"),
        )

    source = row("SELECT * FROM sources WHERE id=?", (cursor.lastrowid,))
    assert asyncio.run(scan_source(source)) == 2
    assert row("SELECT id FROM candidates WHERE title='Keep fantasy'")
    assert row("SELECT id FROM candidates WHERE title='Keep untagged'")
    assert row("SELECT id FROM candidates WHERE title='Drop romance'") is None
    assert row("SELECT id FROM candidates WHERE title='Stale book'") is None


def test_scan_source_persists_source_isbn_and_quality_evidence(database, monkeypatch):
    async def fake_fetch(_url):
        return "application/json", [
            {
                "title": "Recovered Book",
                "author": "A Writer",
                "source_url": "https://www.amazon.com/dp/0061120081",
            }
        ]

    async def no_enrichment(items):
        return items

    monkeypatch.setattr("afterword_engine.ingestion._fetch_and_parse_source", fake_fetch)
    monkeypatch.setattr("afterword_engine.ingestion.enrich_book_metadata", no_enrichment)
    with transaction() as con:
        cursor = con.execute(
            "INSERT INTO sources(name,url) VALUES(?,?)",
            ("Amazon-backed source", "https://example.com/upcoming"),
        )

    source = row("SELECT * FROM sources WHERE id=?", (cursor.lastrowid,))
    assert asyncio.run(scan_source(source)) == 1
    candidate = row("SELECT * FROM candidates WHERE title='Recovered Book'")
    quality = row("SELECT * FROM candidate_quality WHERE candidate_id=?", (candidate["id"],))
    assert candidate["isbn13"] == "9780061120084"
    assert candidate["isbn10"] == "0061120081"
    assert quality["isbn13"] == "9780061120084"
    assert quality["isbn10"] == "0061120081"


def test_empty_source_scan_preserves_existing_candidates(database, monkeypatch):
    async def empty_fetch(_url):
        return b"<html><body>temporarily unavailable</body></html>", "text/html"

    monkeypatch.setattr("afterword_engine.ingestion.fetch_bytes", empty_fetch)
    monkeypatch.setattr("afterword_engine.ingestion.parse_book_items", lambda *_args: [])
    with transaction() as con:
        cursor = con.execute(
            "INSERT INTO sources(name,url) VALUES(?,?)",
            ("Empty source", "https://example.com/empty"),
        )
        con.execute(
            "INSERT INTO candidates(title,author,source_id,status,normalized_key) VALUES(?,?,?,?,?)",
            ("Keep this book", "A Writer", cursor.lastrowid, "recommended", "keep this book a writer"),
        )

    source = row("SELECT * FROM sources WHERE id=?", (cursor.lastrowid,))
    assert asyncio.run(scan_source(source)) == 0
    assert row("SELECT status FROM candidates WHERE title='Keep this book'")["status"] == "recommended"
    assert row("SELECT last_status FROM sources WHERE id=?", (cursor.lastrowid,))["last_status"] == "empty:0"


@respx.mock
def test_one_time_source_is_imported_once_and_remains_visible(database, monkeypatch):
    from afterword_engine.quality import APPLE_BOOKS_SEARCH, GOOGLE_BOOKS_SEARCH, OPEN_LIBRARY_SEARCH

    url = "https://openlibrary.org/subjects/science_fiction.json?limit=1"
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args, **kwargs: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))])
    with transaction() as con:
        con.execute("UPDATE sources SET enabled=0 WHERE lifecycle='permanent'")
        cursor = con.execute(
            "INSERT INTO sources(name,url,enabled,lifecycle) VALUES(?,?,1,'one_time')",
            ("One-time shelf", url),
        )
    route = respx.get("https://93.184.216.34/subjects/science_fiction.json?limit=1").mock(
        return_value=httpx.Response(200, json={"works": [{"title": "One Visit", "authors": [{"name": "A Writer"}], "cover_id": 42, "key": "/works/OL2W"}]}),
    )
    respx.get(OPEN_LIBRARY_SEARCH).mock(
        return_value=httpx.Response(
            200,
            json={
                "docs": [
                    {
                        "key": "/works/OL2W",
                        "title": "One Visit",
                        "author_name": ["A Writer"],
                        "isbn": ["9780000000002"],
                    }
                ]
            },
        )
    )
    respx.get(GOOGLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"items": []}))
    respx.get(APPLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"results": []}))
    first = asyncio.run(handle_job("sync"))
    assert first["collected"] == 1
    source = row("SELECT * FROM sources WHERE id=?", (cursor.lastrowid,))
    assert source["enabled"] == 1 and source["last_scanned_at"]
    assert row("SELECT COUNT(*) count FROM candidates WHERE title='One Visit'")["count"] == 1
    with TestClient(app, headers=authenticated_headers()) as client:
        toggle_url = f"/api/sources/{cursor.lastrowid}/toggle"
        disabled = client.put(toggle_url)
        assert disabled.status_code == 200
        assert disabled.json()["enabled"] == 0
        reenabled = client.put(toggle_url)
        assert reenabled.status_code == 200
        result = reenabled.json()
        assert result["enabled"] == 1
        assert result["source"]["last_scanned_at"] == source["last_scanned_at"]
        assert row("SELECT kind FROM jobs WHERE id=?", (result["job_id"],))["kind"] == "score"

    second = asyncio.run(handle_job("sync"))
    assert second["collected"] == 0 and route.call_count == 1


def test_failed_one_time_source_remains_pending_for_retry(database, monkeypatch):
    with transaction() as con:
        con.execute("UPDATE sources SET enabled=0")
        cursor = con.execute(
            "INSERT INTO sources(name,url,enabled,lifecycle) VALUES(?,?,1,'one_time')",
            ("Retry me", "https://example.com/retry"),
        )

    async def fail(_source):
        raise RuntimeError("temporary source outage at https://api.nytimes.com/v3/books?api-key=source-secret")

    monkeypatch.setattr("afterword_engine.main.scan_source", fail)
    result = asyncio.run(handle_job("sync"))
    source = row("SELECT * FROM sources WHERE id=?", (cursor.lastrowid,))
    assert len(result["errors"]) == 1
    assert source["last_status"].startswith("error:") and source["last_scanned_at"] is None
    assert "source-secret" not in source["last_status"]


def test_provider_error_messages_redact_query_and_webhook_credentials():
    message = safe_error_message(
        "request failed for https://source.example/v3/books?api-key=source-secret "
        "and https://hooks.example/api/webhooks/123/webhook-secret"
    )

    assert "source-secret" not in message
    assert "webhook-secret" not in message
    assert "source.example" in message
    assert "hooks.example" in message


@respx.mock
def test_failed_discord_delivery_does_not_persist_webhook_secret(database, monkeypatch):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("162.159.135.42", 443))],
    )
    secret_url = "https://discord.com/api/webhooks/123/webhook-secret"
    route = respx.post("https://162.159.135.42/api/webhooks/123/webhook-secret").mock(
        return_value=httpx.Response(500)
    )
    config = {
        "digest_enabled": "1",
        "digest_channels": "discord",
        "digest_minimum_score": "0",
        "digest_maximum_books": "1",
        "digest_app_url": "https://afterword.example",
        "digest_discord_webhook_url": secret_url,
    }

    result = asyncio.run(send_digest(config))
    delivery = row("SELECT error FROM notification_deliveries LIMIT 1")

    assert route.called
    assert result["status"] == "failed"
    assert result["deliveries"][0]["error"] == "Discord webhook returned HTTP 500"
    assert delivery["error"] == "Discord webhook returned HTTP 500"
    assert "webhook-secret" not in json.dumps(result)


def test_failed_permanent_source_retries_after_error_retry_floor(database, monkeypatch):
    good_scan_at = "2026-04-10T12:00:00+00:00"
    with transaction() as con:
        con.execute("UPDATE sources SET enabled=0")
        cursor = con.execute(
            "INSERT INTO sources(name,url,enabled,lifecycle,last_scanned_at,last_attempted_at) "
            "VALUES(?,?,1,'permanent',?,?)",
            ("Retry permanent", "https://example.com/retry-permanent", good_scan_at, good_scan_at),
        )

    async def fail(_source):
        raise RuntimeError("temporary source outage")

    monkeypatch.setattr("afterword_engine.main.scan_source", fail)
    result = asyncio.run(handle_job("sync"))
    source = row("SELECT * FROM sources WHERE id=?", (cursor.lastrowid,))
    assert len(result["errors"]) == 1
    assert source["last_status"].startswith("error:")
    assert source["last_scanned_at"] == good_scan_at
    assert source["last_attempted_at"] != good_scan_at
    assert source_sync_is_due() is False

    retry_at = datetime.now(UTC) - timedelta(
        seconds=SOURCE_SYNC_ERROR_RETRY_SECONDS + 1
    )
    with transaction() as con:
        con.execute(
            "UPDATE sources SET last_attempted_at=? WHERE id=?",
            (retry_at.isoformat(), cursor.lastrowid),
        )
    assert source_sync_is_due() is True


def test_scheduled_sync_retries_only_failed_sources_and_stops_after_all_fail(database, monkeypatch):
    now = datetime.now(UTC)
    retry_at = now - timedelta(seconds=SOURCE_SYNC_ERROR_RETRY_SECONDS + 1)
    with transaction() as con:
        con.execute("UPDATE sources SET enabled=0")
        successful_id = con.execute(
            "INSERT INTO sources(name,url,enabled,lifecycle,last_status,last_scanned_at) "
            "VALUES('Recent source','https://example.com/recent',1,'permanent','ok',?)",
            (now.isoformat(),),
        ).lastrowid
        failed_id = con.execute(
            "INSERT INTO sources(name,url,enabled,lifecycle,last_status,last_scanned_at) "
            "VALUES('Failed source','https://example.com/failed',1,'permanent','error:timeout',?)",
            (retry_at.isoformat(),),
        ).lastrowid
    assert [source["id"] for source in source_sync_due_sources(now)] == [failed_id]

    scanned = []

    async def fail_source(source):
        scanned.append(source["id"])
        raise RuntimeError("feed unavailable")

    monkeypatch.setattr("afterword_engine.main.scan_source", fail_source)
    monkeypatch.setattr(
        "afterword_engine.main.refresh_missing_candidate_metadata",
        lambda: (_ for _ in ()).throw(AssertionError("failed scheduled sync must stop early")),
    )
    result = asyncio.run(handle_job("sync_due"))

    assert scanned == [failed_id]
    assert successful_id not in scanned
    assert result["skipped"] == "all_sources_failed"
    assert result["errors"][0]["id"] == failed_id


@respx.mock
def test_sync_fetches_sources_concurrently_with_single_shared_client_and_semaphore(
    database, monkeypatch
):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )

    async def no_enrichment(items):
        return items

    async def no_metadata():
        return 0

    async def no_audit(*, only_pending=False, limit=None):
        return {"audited": 0, "accepted": 0, "quarantine": 0, "rejected": 0, "enriched": 0}

    monkeypatch.setattr(ingestion, "enrich_book_metadata", no_enrichment)
    monkeypatch.setattr(main, "refresh_missing_candidate_metadata", no_metadata)
    monkeypatch.setattr(main, "audit_candidates", no_audit)

    original_source_client = ingestion._source_client
    created_clients: list[httpx.AsyncClient] = []

    def tracking_source_client() -> httpx.AsyncClient:
        client = original_source_client()
        created_clients.append(client)
        return client

    monkeypatch.setattr(ingestion, "_source_client", tracking_source_client)

    with transaction() as con:
        con.execute("UPDATE sources SET enabled=0")
        for idx in range(10):
            con.execute(
                "INSERT INTO sources(name,url,enabled,lifecycle) VALUES(?,?,1,'permanent')",
                (f"Feed {idx}", f"https://feed-{idx}.example.test/books.xml"),
            )

    in_flight = 0
    max_in_flight = 0
    seen_hosts: list[str] = []
    first_wave = asyncio.Event()

    async def feed_side_effect(request: httpx.Request) -> httpx.Response:
        nonlocal in_flight, max_in_flight
        host = request.headers.get("Host", "")
        seen_hosts.append(host)
        in_flight += 1
        max_in_flight = max(max_in_flight, in_flight)
        try:
            # Keep requests in flight until all slots are occupied, even
            # when DNS or the test runner delays the last few requests.
            if in_flight == ingestion.SOURCE_SYNC_CONCURRENCY:
                first_wave.set()
            await asyncio.wait_for(first_wave.wait(), timeout=10)
            rss = f"""<?xml version="1.0" encoding="UTF-8"?>
            <rss version="2.0"><channel>
              <item>
                <title>Title from {host}</title>
                <author>Author {host}</author>
                <description>Synopsis for {host}</description>
                <link>https://{host}/book</link>
              </item>
            </channel></rss>"""
            return httpx.Response(
                200, text=rss, headers={"content-type": "application/rss+xml"}
            )
        finally:
            in_flight -= 1

    respx.get("https://93.184.216.34/books.xml").mock(side_effect=feed_side_effect)

    result = asyncio.run(handle_job("sync"))

    assert result["collected"] == 10
    assert result["errors"] == []
    assert len(created_clients) == 1
    assert max_in_flight == ingestion.SOURCE_SYNC_CONCURRENCY == 8
    assert set(seen_hosts) == {f"feed-{idx}.example.test" for idx in range(10)}


@respx.mock
def test_sync_commit_gate_preserves_earlier_source_ownership_when_later_feed_finishes_first(
    database, monkeypatch
):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )

    async def no_enrichment(items):
        return items

    async def no_metadata():
        return 0

    async def no_audit(*, only_pending=False, limit=None):
        return {"audited": 0, "accepted": 0, "quarantine": 0, "rejected": 0, "enriched": 0}

    monkeypatch.setattr(ingestion, "enrich_book_metadata", no_enrichment)
    monkeypatch.setattr(main, "refresh_missing_candidate_metadata", no_metadata)
    monkeypatch.setattr(main, "audit_candidates", no_audit)

    original_finalize = ingestion._finalize_scanned_source_items
    commit_order: list[int] = []

    def tracking_finalize(source, items, remaining_items, raw_count):
        commit_order.append(int(source["id"]))
        return original_finalize(source, items, remaining_items, raw_count)

    monkeypatch.setattr(ingestion, "_finalize_scanned_source_items", tracking_finalize)

    with transaction() as con:
        con.execute("UPDATE sources SET enabled=0")
        con.execute("DELETE FROM candidates")
        earlier_id = con.execute(
            "INSERT INTO sources(name,url,enabled,lifecycle) VALUES(?,?,1,'permanent')",
            ("Slow earlier feed", "https://slow.example.test/shared.json"),
        ).lastrowid
        later_id = con.execute(
            "INSERT INTO sources(name,url,enabled,lifecycle) VALUES(?,?,1,'permanent')",
            ("Fast later feed", "https://fast.example.test/shared.json"),
        ).lastrowid
    assert earlier_id < later_id

    fetch_completed_order: list[str] = []

    async def shared_feed_side_effect(request: httpx.Request) -> httpx.Response:
        host = request.headers.get("Host", "")
        if host == "slow.example.test":
            await asyncio.sleep(0.12)
            payload = {
                "@type": "Book",
                "name": "Shared Horizon",
                "author": "Clara Vance",
                "description": "Earlier curated synopsis.",
                "isbn": "9780061120084",
                "url": "https://slow.example.test/books/shared-horizon",
            }
        else:
            payload = {
                "@type": "Book",
                "name": "Shared Horizon",
                "author": "Clara Vance",
                "description": "Later fast synopsis.",
                "isbn": "9780143127741",
                "url": "https://fast.example.test/books/shared-horizon",
            }
        fetch_completed_order.append(host)
        return httpx.Response(200, json=payload)

    respx.get("https://93.184.216.34/shared.json").mock(
        side_effect=shared_feed_side_effect
    )

    result = asyncio.run(handle_job("sync"))

    assert result["collected"] == 2
    assert result["errors"] == []
    assert fetch_completed_order == ["fast.example.test", "slow.example.test"]
    assert commit_order == [earlier_id, later_id]
    candidate = row(
        "SELECT * FROM candidates WHERE normalized_key=?",
        (normalize_key("Shared Horizon", "Clara Vance"),),
    )
    assert candidate["source_id"] == earlier_id
    assert candidate["description"] == "Earlier curated synopsis."
    assert candidate["isbn13"] == "9780061120084"


@respx.mock
def test_sync_isolates_failures_unblocks_commit_gate_isolates_goodreads_blogs_and_skips_empty_client(
    database, monkeypatch
):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )

    async def no_enrichment(items):
        return items

    async def no_metadata():
        return 0

    async def no_audit(*, only_pending=False, limit=None):
        return {"audited": 0, "accepted": 0, "quarantine": 0, "rejected": 0, "enriched": 0}

    monkeypatch.setattr(ingestion, "enrich_book_metadata", no_enrichment)
    monkeypatch.setattr(main, "refresh_missing_candidate_metadata", no_metadata)
    monkeypatch.setattr(main, "audit_candidates", no_audit)

    original_source_client = ingestion._source_client
    created_clients: list[httpx.AsyncClient] = []

    def tracking_source_client() -> httpx.AsyncClient:
        client = original_source_client()
        created_clients.append(client)
        return client

    monkeypatch.setattr(ingestion, "_source_client", tracking_source_client)

    with transaction() as con:
        con.execute("UPDATE sources SET enabled=0")

    empty_sync = asyncio.run(handle_job("sync"))
    assert empty_sync["collected"] == 0
    assert empty_sync["errors"] == []
    assert created_clients == []

    with transaction() as con:
        timeout_one_time_id = con.execute(
            "INSERT INTO sources(name,url,enabled,lifecycle) VALUES(?,?,1,'one_time')",
            ("Timed out one-time", "https://timeout.example.test/feed.xml"),
        ).lastrowid
        healthy_id = con.execute(
            "INSERT INTO sources(name,url,enabled,lifecycle) VALUES(?,?,1,'permanent')",
            ("Healthy feed", "https://healthy.example.test/feed.xml"),
        ).lastrowid
        blog_id = con.execute(
            "INSERT INTO sources(name,url,enabled,lifecycle) VALUES(?,?,1,'permanent')",
            ("Goodreads blog", "https://www.goodreads.com/blog/show/99-upcoming"),
        ).lastrowid

    async def feed_handler(request: httpx.Request) -> httpx.Response:
        host = request.headers.get("Host", "")
        if host == "timeout.example.test":
            await asyncio.sleep(0.06)
            raise httpx.ReadTimeout("source timed out", request=request)
        rss = """<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0"><channel>
          <item><title>Healthy Arrival</title><author>Nora Bell</author></item>
        </channel></rss>"""
        return httpx.Response(
            200, text=rss, headers={"content-type": "application/rss+xml"}
        )

    respx.get("https://93.184.216.34/feed.xml").mock(side_effect=feed_handler)
    respx.get("https://93.184.216.34/blog/show/99-upcoming").mock(
        return_value=httpx.Response(
            200,
            text="""<html><body>
            <div class="tooltipTrigger book" data-resource-id="77">
              <a href="/book/show/77-blog-pick">Blog Pick</a>
            </div>
            </body></html>""",
            headers={"content-type": "text/html"},
        )
    )
    respx.get("https://93.184.216.34/tooltips").mock(
        return_value=httpx.Response(
            200,
            json={
                "tooltips": {
                    "Book.77": """<section class='tooltip'>
                      <h2><a class='readable' href='/book/show/77-blog-pick'>Blog Pick</a></h2>
                      by <a class='authorName'>Eli Stone</a>
                    </section>"""
                }
            },
        )
    )

    mixed_result = asyncio.run(handle_job("sync"))
    assert mixed_result["collected"] == 2
    assert [err["id"] for err in mixed_result["errors"]] == [timeout_one_time_id]
    # 1 shared sync client + 1 isolated Goodreads blog client.
    assert len(created_clients) == 2

    timed_out_row = row("SELECT * FROM sources WHERE id=?", (timeout_one_time_id,))
    assert timed_out_row["last_status"].startswith("error:")
    assert timed_out_row["last_scanned_at"] is None
    assert row("SELECT last_status FROM sources WHERE id=?", (healthy_id,))["last_status"] == "ok:1"
    assert row("SELECT last_status FROM sources WHERE id=?", (blog_id,))["last_status"] == "ok:1"

    # Verify concurrent sync_due when all due permanent feeds fail out of order.
    with transaction() as con:
        con.execute("UPDATE sources SET enabled=0")
        due_slow_id = con.execute(
            "INSERT INTO sources(name,url,enabled,lifecycle) VALUES(?,?,1,'permanent')",
            ("Due slow fail", "https://due-slow.example.test/fail.xml"),
        ).lastrowid
        due_fast_id = con.execute(
            "INSERT INTO sources(name,url,enabled,lifecycle) VALUES(?,?,1,'permanent')",
            ("Due fast fail", "https://due-fast.example.test/fail.xml"),
        ).lastrowid

    async def fail_handler(request: httpx.Request) -> httpx.Response:
        if request.headers.get("Host") == "due-slow.example.test":
            await asyncio.sleep(0.05)
        return httpx.Response(503, text="unavailable", headers={"content-type": "text/plain"})

    respx.get("https://93.184.216.34/fail.xml").mock(side_effect=fail_handler)

    due_failed = asyncio.run(handle_job("sync_due"))
    assert due_failed["skipped"] == "all_sources_failed"
    assert [err["id"] for err in due_failed["errors"]] == [due_slow_id, due_fast_id]


def test_goodreads_rss_scheduler_retries_failed_daily_job_with_a_cap(database):
    with transaction() as con:
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES('goodreads_rss_url',?,1) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value,secret=1",
            ("https://www.goodreads.com/review/list_rss/test",),
        )
    now = datetime.now(UTC).replace(hour=3, minute=0, second=0, microsecond=0)
    job_id = queue_goodreads_rss_if_due(now)
    assert job_id
    failed_at = now.isoformat()
    with transaction() as con:
        con.execute(
            "UPDATE jobs SET status='failed',attempts=1,finished_at=? WHERE id=?",
            (failed_at, job_id),
        )

    assert queue_goodreads_rss_if_due(now) is None
    assert (
        queue_goodreads_rss_if_due(
            now + timedelta(seconds=GOODREADS_RSS_RETRY_COOLDOWN_SECONDS - 1)
        )
        is None
    )
    assert row(
        "SELECT status,attempts,finished_at FROM jobs WHERE id=?", (job_id,)
    ) == {
        "status": "failed",
        "attempts": 1,
        "finished_at": failed_at,
    }

    retry_at = now + timedelta(seconds=GOODREADS_RSS_RETRY_COOLDOWN_SECONDS)
    assert queue_goodreads_rss_if_due(retry_at) == job_id
    assert row(
        "SELECT status,attempts,finished_at FROM jobs WHERE id=?", (job_id,)
    ) == {
        "status": "queued",
        "attempts": 1,
        "finished_at": None,
    }
    with transaction() as con:
        con.execute(
            "UPDATE jobs SET status='failed',attempts=?,finished_at=? WHERE id=?",
            (GOODREADS_RSS_MAX_ATTEMPTS, retry_at.isoformat(), job_id),
        )

    assert (
        queue_goodreads_rss_if_due(
            retry_at + timedelta(seconds=GOODREADS_RSS_RETRY_COOLDOWN_SECONDS)
        )
        is None
    )
    assert row("SELECT status FROM jobs WHERE id=?", (job_id,))["status"] == "failed"


def test_goodreads_rss_scheduler_retry_cooldown_edge_cases(database):
    with transaction() as con:
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES('goodreads_rss_url',?,1) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value,secret=1",
            ("https://www.goodreads.com/review/list_rss/test",),
        )
    now = datetime.now(UTC).replace(hour=3, minute=0, second=0, microsecond=0)
    job_id = queue_goodreads_rss_if_due(now)
    assert job_id

    # Missing finished_at fails open and allows retry.
    with transaction() as con:
        con.execute(
            "UPDATE jobs SET status='failed',attempts=1,finished_at=NULL WHERE id=?",
            (job_id,),
        )
    assert queue_goodreads_rss_if_due(now) == job_id

    # Malformed finished_at fails open and allows retry.
    with transaction() as con:
        con.execute(
            "UPDATE jobs SET status='failed',attempts=1,finished_at='not-a-timestamp' WHERE id=?",
            (job_id,),
        )
    assert queue_goodreads_rss_if_due(now) == job_id

    # Naive ISO finished_at normalizes to UTC and enforces the cooldown.
    naive_finished_at = now.replace(tzinfo=None).isoformat()
    with transaction() as con:
        con.execute(
            "UPDATE jobs SET status='failed',attempts=1,finished_at=? WHERE id=?",
            (naive_finished_at, job_id),
        )
    assert (
        queue_goodreads_rss_if_due(
            now + timedelta(seconds=GOODREADS_RSS_RETRY_COOLDOWN_SECONDS - 1)
        )
        is None
    )
    assert (
        queue_goodreads_rss_if_due(
            now + timedelta(seconds=GOODREADS_RSS_RETRY_COOLDOWN_SECONDS)
        )
        == job_id
    )

    # Clock skew where finished_at is ahead of now waits until cooldown elapses.
    future_finished_at = (now + timedelta(minutes=5)).isoformat()
    with transaction() as con:
        con.execute(
            "UPDATE jobs SET status='failed',attempts=1,finished_at=? WHERE id=?",
            (future_finished_at, job_id),
        )
    assert queue_goodreads_rss_if_due(now) is None
    assert (
        queue_goodreads_rss_if_due(
            now
            + timedelta(minutes=5)
            + timedelta(seconds=GOODREADS_RSS_RETRY_COOLDOWN_SECONDS)
        )
        == job_id
    )


def test_goodreads_rss_scheduler_requeues_same_day_after_url_replacement_following_failures(
    database,
):
    first_url = "https://www.goodreads.com/review/list_rss/11111?key=first&shelf=read"
    second_url = "https://www.goodreads.com/review/list_rss/22222?key=second&shelf=read"
    now = datetime.now(UTC).replace(hour=3, minute=0, second=0, microsecond=0)
    sync_date = now.date().isoformat()

    with TestClient(app, headers=authenticated_headers()) as client:
        assert (
            client.put("/api/settings/goodreads-rss", json={"url": first_url}).status_code
            == 200
        )
        first_job_id = queue_goodreads_rss_if_due(now)
        assert first_job_id
        assert (
            row("SELECT value FROM settings WHERE key='goodreads_rss_last_scheduled_date'")[
                "value"
            ]
            == sync_date
        )

        with transaction() as con:
            con.execute(
                "UPDATE jobs SET status='failed',attempts=? WHERE id=?",
                (GOODREADS_RSS_MAX_ATTEMPTS, first_job_id),
            )
        assert queue_goodreads_rss_if_due(now) is None

        # Re-saving the same URL leaves the daily schedule date intact and stays blocked.
        assert (
            client.put("/api/settings/goodreads-rss", json={"url": first_url}).status_code
            == 200
        )
        assert (
            row("SELECT value FROM settings WHERE key='goodreads_rss_last_scheduled_date'")[
                "value"
            ]
            == sync_date
        )
        assert queue_goodreads_rss_if_due(now) is None

        # Replacing the URL clears the daily schedule date and queues a fresh job today.
        assert (
            client.put("/api/settings/goodreads-rss", json={"url": second_url}).status_code
            == 200
        )
        assert (
            row("SELECT value FROM settings WHERE key='goodreads_rss_last_scheduled_date'")[
                "value"
            ]
            == ""
        )
        second_job_id = queue_goodreads_rss_if_due(now)
        assert second_job_id and second_job_id != first_job_id
        assert (
            row("SELECT value FROM settings WHERE key='goodreads_rss_last_scheduled_date'")[
                "value"
            ]
            == sync_date
        )

        # Even with an identical 1-second SQLite created_at timestamp, retries target the
        # replacement job (via rowid DESC) and still stop at GOODREADS_RSS_MAX_ATTEMPTS.
        same_second = f"{sync_date} 03:00:00"
        with transaction() as con:
            con.execute(
                "UPDATE jobs SET created_at=? WHERE id IN (?,?)",
                (same_second, first_job_id, second_job_id),
            )
            con.execute(
                "UPDATE jobs SET status='failed',attempts=1 WHERE id=?",
                (second_job_id,),
            )

        assert queue_goodreads_rss_if_due(now) == second_job_id
        assert row("SELECT status,attempts FROM jobs WHERE id=?", (second_job_id,)) == {
            "status": "queued",
            "attempts": 1,
        }

        with transaction() as con:
            con.execute(
                "UPDATE jobs SET status='failed',attempts=? WHERE id=?",
                (GOODREADS_RSS_MAX_ATTEMPTS, second_job_id),
            )
        assert queue_goodreads_rss_if_due(now) is None
        assert (
            row("SELECT status FROM jobs WHERE id=?", (second_job_id,))["status"]
            == "failed"
        )


def test_goodreads_rss_scheduler_requeues_same_day_after_url_replacement_following_completion(
    database,
):
    first_url = "https://www.goodreads.com/review/list_rss/11111?key=first&shelf=read"
    second_url = "https://www.goodreads.com/review/list_rss/22222?key=second&shelf=read"
    now = datetime.now(UTC).replace(hour=3, minute=0, second=0, microsecond=0)
    sync_date = now.date().isoformat()

    with TestClient(app, headers=authenticated_headers()) as client:
        assert (
            client.put("/api/settings/goodreads-rss", json={"url": first_url}).status_code
            == 200
        )
        first_job_id = queue_goodreads_rss_if_due(now)
        assert first_job_id
        with transaction() as con:
            con.execute("UPDATE jobs SET status='complete' WHERE id=?", (first_job_id,))
        assert queue_goodreads_rss_if_due(now) is None

        # Same-URL re-save remains blocked after completion.
        assert (
            client.put("/api/settings/goodreads-rss", json={"url": first_url}).status_code
            == 200
        )
        assert queue_goodreads_rss_if_due(now) is None

        # Replacing the URL clears the schedule date and queues a fresh job today.
        assert (
            client.put("/api/settings/goodreads-rss", json={"url": second_url}).status_code
            == 200
        )
        assert (
            row("SELECT value FROM settings WHERE key='goodreads_rss_last_scheduled_date'")[
                "value"
            ]
            == ""
        )
        second_job_id = queue_goodreads_rss_if_due(now)
        assert second_job_id and second_job_id != first_job_id
        assert (
            row("SELECT value FROM settings WHERE key='goodreads_rss_last_scheduled_date'")[
                "value"
            ]
            == sync_date
        )


def test_goodreads_rss_scheduler_waits_for_running_job_before_queuing_replaced_url(
    database,
):
    first_url = "https://www.goodreads.com/review/list_rss/11111?key=first&shelf=read"
    second_url = "https://www.goodreads.com/review/list_rss/22222?key=second&shelf=read"
    now = datetime.now(UTC).replace(hour=3, minute=0, second=0, microsecond=0)
    sync_date = now.date().isoformat()

    with TestClient(app, headers=authenticated_headers()) as client:
        assert (
            client.put("/api/settings/goodreads-rss", json={"url": first_url}).status_code
            == 200
        )
        first_job_id = queue_goodreads_rss_if_due(now)
        assert first_job_id
        with transaction() as con:
            con.execute("UPDATE jobs SET status='running' WHERE id=?", (first_job_id,))

        assert (
            client.put("/api/settings/goodreads-rss", json={"url": second_url}).status_code
            == 200
        )
        assert (
            row("SELECT value FROM settings WHERE key='goodreads_rss_last_scheduled_date'")[
                "value"
            ]
            == ""
        )

        # While the older job is still running, return it without queuing a concurrent run
        # or overwriting the cleared schedule date.
        assert queue_goodreads_rss_if_due(now) == first_job_id
        assert (
            row("SELECT value FROM settings WHERE key='goodreads_rss_last_scheduled_date'")[
                "value"
            ]
            == ""
        )

        # Once the older job finishes, the next tick queues a fresh sync for the new URL.
        with transaction() as con:
            con.execute("UPDATE jobs SET status='complete' WHERE id=?", (first_job_id,))
        second_job_id = queue_goodreads_rss_if_due(now)
        assert second_job_id and second_job_id != first_job_id
        assert (
            row("SELECT value FROM settings WHERE key='goodreads_rss_last_scheduled_date'")[
                "value"
            ]
            == sync_date
        )


def test_goodreads_rss_failure_is_persisted_for_settings(database, monkeypatch):
    async def fail(_url, client=None):
        raise RuntimeError("feed unavailable")

    monkeypatch.setattr(ingestion, "_fetch_goodreads_reads", fail)
    with pytest.raises(RuntimeError, match="feed unavailable"):
        asyncio.run(main._sync_goodreads_rss("https://www.goodreads.com/feed"))

    configured = safe_settings(include_api_tokens=False)
    assert configured["goodreads_rss_last_status"] == "failed"
    assert configured["goodreads_rss_last_attempt_at"]
    assert configured["goodreads_rss_last_error"] == "feed unavailable"
    assert configured["goodreads_rss_last_sync_at"] == ""


def test_sync_goodreads_rss_reuses_single_client_with_3_way_concurrency(database, monkeypatch):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )
    with transaction() as con:
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf, title, author) "
            "VALUES('currently-reading', 'Finished From Private Shelf', 'Author A')"
        )
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf, title, author) "
            "VALUES('currently-reading', 'Still Reading Private', 'Author B')"
        )

    read_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Finished From Private Shelf</title>
        <author_name>Author A</author_name>
        <user_rating>5</user_rating>
        <isbn13>9780593135204</isbn13>
      </item>
    </channel></rss>"""
    to_read_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Queued Book</title>
        <author_name>Author C</author_name>
      </item>
    </channel></rss>"""

    in_flight = 0
    max_in_flight = 0
    seen_hosts: list[str] = []
    created_clients: list[httpx.AsyncClient] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal in_flight, max_in_flight
        seen_hosts.append(request.headers.get("Host", ""))
        in_flight += 1
        max_in_flight = max(max_in_flight, in_flight)
        try:
            await asyncio.sleep(0.15)
            shelf = request.url.params.get("shelf")
            if shelf == "read":
                return httpx.Response(200, content=read_xml, headers={"content-type": "application/rss+xml"})
            if shelf == "to-read":
                return httpx.Response(200, content=to_read_xml, headers={"content-type": "application/rss+xml"})
            if shelf == "currently-reading":
                return httpx.Response(404, content=b"Not Found", headers={"content-type": "text/plain"})
            raise AssertionError(f"Unexpected shelf: {shelf}")
        finally:
            in_flight -= 1

    def fake_source_client() -> httpx.AsyncClient:
        client = httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            timeout=settings.source_timeout_seconds,
            follow_redirects=False,
            trust_env=False,
        )
        created_clients.append(client)
        return client

    monkeypatch.setattr(ingestion, "_source_client", fake_source_client)

    result = asyncio.run(
        main._sync_goodreads_rss("https://www.goodreads.com/review/list_rss/12345?key=secret&shelf=read")
    )

    assert len(created_clients) == 1
    assert max_in_flight == 3
    assert seen_hosts == ["www.goodreads.com", "www.goodreads.com", "www.goodreads.com"]
    assert result["imported"] == 1
    assert result["shelves"] == {"to-read": 1, "currently-reading": 0}
    assert safe_settings(include_api_tokens=False)["goodreads_rss_last_status"] == "succeeded"
    assert row(
        "SELECT COUNT(*) count FROM reads WHERE title='Finished From Private Shelf'"
    )["count"] == 1
    shelf_items = [
        (item["shelf"], item["title"], item["author"])
        for item in rows("SELECT shelf, title, author FROM goodreads_shelf_items ORDER BY shelf, title")
    ]
    assert shelf_items == [
        ("currently-reading", "Still Reading Private", "Author B"),
        ("to-read", "Queued Book", "Author C"),
    ]


def test_sync_goodreads_rss_read_failure_rolls_back_and_skips_shelf_writes(database, monkeypatch):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )
    with transaction() as con:
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf, title, author) "
            "VALUES('to-read', 'Existing Shelf Book', 'Existing Author')"
        )

    shelf_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Replacement Book</title>
        <author_name>New Author</author_name>
      </item>
    </channel></rss>"""

    completed_shelves: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        shelf = request.url.params.get("shelf")
        if shelf == "read":
            await asyncio.sleep(0.02)
            return httpx.Response(500, content=b"Server Error", headers={"content-type": "text/plain"})
        await asyncio.sleep(0.06)
        completed_shelves.append(str(shelf))
        return httpx.Response(200, content=shelf_xml, headers={"content-type": "application/rss+xml"})

    monkeypatch.setattr(
        ingestion,
        "_source_client",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            timeout=settings.source_timeout_seconds,
            follow_redirects=False,
            trust_env=False,
        ),
    )

    with pytest.raises(httpx.HTTPStatusError):
        asyncio.run(
            main._sync_goodreads_rss("https://www.goodreads.com/review/list_rss/12345?key=secret&shelf=read")
        )

    assert sorted(completed_shelves) == ["currently-reading", "to-read"]
    assert safe_settings(include_api_tokens=False)["goodreads_rss_last_status"] == "failed"
    shelf_items = [
        (item["shelf"], item["title"], item["author"])
        for item in rows("SELECT shelf, title, author FROM goodreads_shelf_items")
    ]
    assert shelf_items == [("to-read", "Existing Shelf Book", "Existing Author")]


def test_sync_goodreads_rss_releases_import_lock_during_http_and_serializes_commits(
    database, monkeypatch
):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )
    read_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Synced While Unlocked</title>
        <author_name>Lock Author</author_name>
        <user_rating>5</user_rating>
      </item>
    </channel></rss>"""
    to_read_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Shelf While Unlocked</title>
        <author_name>Shelf Author</author_name>
      </item>
    </channel></rss>"""

    original_run_in_import_worker = ingestion.run_in_import_worker

    async def scenario():
        in_flight_shelves: set[str] = set()
        all_fetches_started = asyncio.Event()
        release_fetches = asyncio.Event()
        events: list[str] = []

        async def handler(request: httpx.Request) -> httpx.Response:
            shelf = str(request.url.params.get("shelf") or "")
            in_flight_shelves.add(shelf)
            if in_flight_shelves == {"read", "to-read", "currently-reading"}:
                all_fetches_started.set()
            await release_fetches.wait()
            if shelf == "read":
                return httpx.Response(
                    200, content=read_xml, headers={"content-type": "application/rss+xml"}
                )
            if shelf == "to-read":
                return httpx.Response(
                    200, content=to_read_xml, headers={"content-type": "application/rss+xml"}
                )
            if shelf == "currently-reading":
                return httpx.Response(
                    404, content=b"Not Found", headers={"content-type": "text/plain"}
                )
            raise AssertionError(f"Unexpected shelf: {shelf}")

        async def spy_run_in_import_worker(func, /, *args, **kwargs):
            if func.__name__ != "_parse_goodreads_shelf_rows":
                events.append(f"worker:{func.__name__}")
            return await original_run_in_import_worker(func, *args, **kwargs)

        monkeypatch.setattr(
            ingestion,
            "_source_client",
            lambda: httpx.AsyncClient(
                transport=httpx.MockTransport(handler),
                timeout=settings.source_timeout_seconds,
                follow_redirects=False,
                trust_env=False,
            ),
        )
        monkeypatch.setattr(ingestion, "run_in_import_worker", spy_run_in_import_worker)

        sync_task = asyncio.create_task(
            main._sync_goodreads_rss(
                "https://www.goodreads.com/review/list_rss/12345?key=secret&shelf=read"
            )
        )
        await asyncio.wait_for(all_fetches_started.wait(), timeout=2.0)

        # While all Goodreads HTTP fetches are suspended, another profile import
        # must be able to acquire serialize_profile_import() immediately.
        async with asyncio.timeout(0.5):
            async with ingestion.serialize_profile_import():
                events.append("concurrent_lock:acquired")
                # Release HTTP fetches while holding the import lock; SQLite worker
                # commits must wait until this lock is released.
                release_fetches.set()
                await asyncio.sleep(0.05)
                assert events == ["concurrent_lock:acquired"]
                events.append("concurrent_lock:releasing")

        result = await asyncio.wait_for(sync_task, timeout=2.0)
        return result, events

    result, events = asyncio.run(scenario())
    assert result["imported"] == 1
    assert result["shelves"] == {"to-read": 1, "currently-reading": 0}
    assert events[:2] == ["concurrent_lock:acquired", "concurrent_lock:releasing"]
    assert events[2:] == ["worker:_complete_goodreads_rss_sync"]
    assert (
        row("SELECT COUNT(*) count FROM reads WHERE title='Synced While Unlocked'")["count"]
        == 1
    )


def test_import_goodreads_rss_releases_import_lock_during_primary_and_widget_fallback_http(
    database, monkeypatch
):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )
    read_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Direct RSS Book</title>
        <author_name>RSS Author</author_name>
        <user_rating>4</user_rating>
      </item>
    </channel></rss>"""
    widget_js = (
        b"var widget_code = '<div class=\"gr_custom_each_container_1\">"
        b"<div class=\"gr_custom_title_1\"><a href=\"/book/show/1\">Widget Fallback Book</a></div>"
        b"<div class=\"gr_custom_author_1\"><a href=\"/author/show/1\">Widget Author</a></div>"
        b"<div class=\"gr_custom_rating_1\"><span title=\"it was amazing\"></span></div>"
        b"</div>';"
    )
    original_run_in_import_worker = ingestion.run_in_import_worker

    async def run_case(use_widget_fallback: bool):
        fetch_started = asyncio.Event()
        release_fetch = asyncio.Event()
        events: list[str] = []

        async def handler(request: httpx.Request) -> httpx.Response:
            if use_widget_fallback and "/review/list_rss/" in request.url.path:
                return httpx.Response(
                    404, content=b"Not Found", headers={"content-type": "text/plain"}
                )
            fetch_started.set()
            await release_fetch.wait()
            if "/review/custom_widget/" in request.url.path:
                return httpx.Response(
                    200, content=widget_js, headers={"content-type": "application/javascript"}
                )
            return httpx.Response(
                200, content=read_xml, headers={"content-type": "application/rss+xml"}
            )

        async def spy_run_in_import_worker(func, /, *args, **kwargs):
            events.append(f"worker:{func.__name__}")
            return await original_run_in_import_worker(func, *args, **kwargs)

        monkeypatch.setattr(ingestion, "run_in_import_worker", spy_run_in_import_worker)

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            timeout=settings.source_timeout_seconds,
            follow_redirects=False,
            trust_env=False,
        ) as client:
            task = asyncio.create_task(
                import_goodreads_rss(
                    "https://www.goodreads.com/review/list_rss/12345?key=secret&shelf=read",
                    client=client,
                )
            )
            await asyncio.wait_for(fetch_started.wait(), timeout=2.0)

            async with asyncio.timeout(0.5):
                async with ingestion.serialize_profile_import():
                    events.append("concurrent_lock:acquired")
                    release_fetch.set()
                    await asyncio.sleep(0.05)
                    assert events == ["concurrent_lock:acquired"]
                    events.append("concurrent_lock:releasing")

            imported = await asyncio.wait_for(task, timeout=2.0)
            return imported, events

    rss_count, rss_events = asyncio.run(run_case(use_widget_fallback=False))
    assert rss_count == 1
    assert rss_events == [
        "concurrent_lock:acquired",
        "concurrent_lock:releasing",
        "worker:_apply_goodreads_read_rss",
    ]

    widget_count, widget_events = asyncio.run(run_case(use_widget_fallback=True))
    assert widget_count == 1
    assert widget_events == [
        "concurrent_lock:acquired",
        "concurrent_lock:releasing",
        "worker:_apply_goodreads_read_widget",
    ]
    assert (
        row("SELECT COUNT(*) count FROM reads WHERE title='Widget Fallback Book'")["count"]
        == 1
    )


def test_import_goodreads_shelves_releases_import_lock_during_http_and_serializes_commits(
    database, monkeypatch
):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )
    to_read_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Direct Shelf Book</title>
        <author_name>Direct Shelf Author</author_name>
      </item>
    </channel></rss>"""
    original_run_in_import_worker = ingestion.run_in_import_worker

    async def scenario():
        seen_shelves: set[str] = set()
        fetches_started = asyncio.Event()
        release_fetches = asyncio.Event()
        events: list[str] = []

        async def handler(request: httpx.Request) -> httpx.Response:
            shelf = str(request.url.params.get("shelf") or "")
            seen_shelves.add(shelf)
            if seen_shelves == {"to-read", "currently-reading"}:
                fetches_started.set()
            await release_fetches.wait()
            if shelf == "to-read":
                return httpx.Response(
                    200, content=to_read_xml, headers={"content-type": "application/rss+xml"}
                )
            return httpx.Response(
                404, content=b"Not Found", headers={"content-type": "text/plain"}
            )

        async def spy_run_in_import_worker(func, /, *args, **kwargs):
            if func.__name__ != "_parse_goodreads_shelf_rows":
                events.append(f"worker:{func.__name__}")
            return await original_run_in_import_worker(func, *args, **kwargs)

        monkeypatch.setattr(ingestion, "run_in_import_worker", spy_run_in_import_worker)

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            timeout=settings.source_timeout_seconds,
            follow_redirects=False,
            trust_env=False,
        ) as client:
            task = asyncio.create_task(
                ingestion.import_goodreads_shelves(
                    "https://www.goodreads.com/review/list_rss/12345?key=secret&shelf=read",
                    client=client,
                )
            )
            await asyncio.wait_for(fetches_started.wait(), timeout=2.0)

            async with asyncio.timeout(0.5):
                async with ingestion.serialize_profile_import():
                    events.append("concurrent_lock:acquired")
                    release_fetches.set()
                    await asyncio.sleep(0.05)
                    assert events == ["concurrent_lock:acquired"]
                    events.append("concurrent_lock:releasing")

            shelves = await asyncio.wait_for(task, timeout=2.0)
            return shelves, events

    shelves, events = asyncio.run(scenario())
    assert shelves == {"to-read": 1, "currently-reading": 0}
    assert events == [
        "concurrent_lock:acquired",
        "concurrent_lock:releasing",
        "worker:_apply_goodreads_shelves",
    ]
    assert (
        row(
            "SELECT COUNT(*) count FROM goodreads_shelf_items WHERE title='Direct Shelf Book'"
        )["count"]
        == 1
    )


def test_sync_goodreads_rss_applies_overlapping_syncs_in_start_order(
    database, monkeypatch
):
    applied: list[str] = []

    async def scenario():
        release_old_fetch = asyncio.Event()
        old_fetch_started = asyncio.Event()

        async def fetch_reads(_url, client=None):
            return (lambda _content, *, connection=None: 0, b"")

        async def fetch_shelves(url, client=None):
            if url == "old":
                old_fetch_started.set()
                await release_old_fetch.wait()
            return url

        def complete(_read_payload, fetched, *, expected_generation=None):
            applied.append(fetched)
            return 0, {}, ""

        monkeypatch.setattr(ingestion, "_fetch_goodreads_reads", fetch_reads)
        monkeypatch.setattr(ingestion, "_fetch_goodreads_shelves", fetch_shelves)
        monkeypatch.setattr(main, "_complete_goodreads_rss_sync", complete)

        old = asyncio.create_task(main._sync_goodreads_rss("old"))
        await asyncio.wait_for(old_fetch_started.wait(), timeout=2.0)
        new = asyncio.create_task(main._sync_goodreads_rss("new"))
        # Without the sync lock the newer run finishes while the older one waits.
        await asyncio.wait([new], timeout=0.5)
        release_old_fetch.set()
        await asyncio.wait_for(asyncio.gather(old, new), timeout=2.0)

    asyncio.run(scenario())
    assert applied == ["old", "new"]


def _goodreads_rss_xml(title: str, author: str, *, rating: int | None = None) -> bytes:
    rating_tag = f"<user_rating>{rating}</user_rating>" if rating is not None else ""
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<rss version=\"2.0\"><channel><item>"
        f"<title>{title}</title>"
        f"<author_name>{author}</author_name>"
        f"{rating_tag}"
        "</item></channel></rss>"
    ).encode("utf-8")


def _patch_goodreads_mock_transport(monkeypatch, handler):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )

    def fake_source_client() -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            timeout=settings.source_timeout_seconds,
            follow_redirects=False,
            trust_env=False,
        )

    monkeypatch.setattr(ingestion, "_source_client", fake_source_client)


def test_sync_goodreads_rss_discards_stale_writes_when_url_removed_mid_flight(
    database, monkeypatch
):
    feed_url = "https://www.goodreads.com/review/list_rss/11111?key=old&shelf=read"
    main.update_goodreads_rss_settings(main.GoodreadsRSSSettingsIn(url=feed_url))

    async def scenario():
        fetch_started = asyncio.Event()
        release_fetch = asyncio.Event()

        async def handler(request: httpx.Request) -> httpx.Response:
            shelf = request.url.params.get("shelf")
            if shelf == "read":
                fetch_started.set()
                await release_fetch.wait()
                return httpx.Response(
                    200,
                    content=_goodreads_rss_xml("Ghost Read", "Old Author", rating=5),
                    headers={"content-type": "application/rss+xml"},
                )
            if shelf == "to-read":
                await release_fetch.wait()
                return httpx.Response(
                    200,
                    content=_goodreads_rss_xml("Ghost Shelf", "Old Author"),
                    headers={"content-type": "application/rss+xml"},
                )
            return httpx.Response(404, content=b"Not Found")

        _patch_goodreads_mock_transport(monkeypatch, handler)

        sync_task = asyncio.create_task(main.handle_job("goodreads_rss"))
        await asyncio.wait_for(fetch_started.wait(), timeout=2.0)

        # Removing the saved feed must not block on the in-flight HTTP fetch.
        update_result = main.update_goodreads_rss_settings(
            main.GoodreadsRSSSettingsIn(url="")
        )
        assert update_result == {"saved": True, "configured": False}

        release_fetch.set()
        return await asyncio.wait_for(sync_task, timeout=2.0)

    result = asyncio.run(scenario())
    assert result == {
        "imported": 0,
        "shelves": {},
        "synced_at": "",
        "skipped": "settings_changed",
    }
    assert (
        row("SELECT COUNT(*) count FROM reads WHERE source='goodreads_rss'")["count"]
        == 0
    )
    assert row("SELECT COUNT(*) count FROM goodreads_shelf_items")["count"] == 0
    assert row("SELECT COUNT(*) count FROM jobs WHERE kind='score'")["count"] == 0
    configured = safe_settings(include_api_tokens=False)
    assert configured["goodreads_rss_url"] == ""
    assert configured["goodreads_rss_last_status"] == ""
    assert configured["goodreads_rss_last_sync_at"] == ""
    assert configured["goodreads_rss_last_attempt_at"] == ""
    assert configured["goodreads_rss_last_error"] == ""


def test_sync_goodreads_rss_discards_http_503_error_when_url_removed_mid_flight(
    database, monkeypatch
):
    feed_url = "https://www.goodreads.com/review/list_rss/22222?key=old&shelf=read"
    main.update_goodreads_rss_settings(main.GoodreadsRSSSettingsIn(url=feed_url))

    async def scenario():
        fetch_started = asyncio.Event()
        release_fetch = asyncio.Event()

        async def handler(request: httpx.Request) -> httpx.Response:
            shelf = request.url.params.get("shelf")
            if shelf == "read":
                fetch_started.set()
            await release_fetch.wait()
            return httpx.Response(503, content=b"Service Unavailable")

        _patch_goodreads_mock_transport(monkeypatch, handler)

        route_task = asyncio.create_task(
            main.goodreads_rss(main.UrlIn(url=feed_url))
        )
        await asyncio.wait_for(fetch_started.wait(), timeout=2.0)

        main.update_goodreads_rss_settings(main.GoodreadsRSSSettingsIn(url=""))
        release_fetch.set()
        return await asyncio.wait_for(route_task, timeout=2.0)

    result = asyncio.run(scenario())
    assert result == {
        "imported": 0,
        "shelves": {},
        "synced_at": "",
        "skipped": "settings_changed",
        "job_id": None,
    }
    assert (
        row("SELECT COUNT(*) count FROM reads WHERE source='goodreads_rss'")["count"]
        == 0
    )
    assert row("SELECT COUNT(*) count FROM goodreads_shelf_items")["count"] == 0
    assert row("SELECT COUNT(*) count FROM jobs WHERE kind='score'")["count"] == 0
    configured = safe_settings(include_api_tokens=False)
    assert configured["goodreads_rss_url"] == ""
    assert configured["goodreads_rss_last_status"] == ""
    assert configured["goodreads_rss_last_attempt_at"] == ""
    assert configured["goodreads_rss_last_error"] == ""


def test_sync_goodreads_rss_discards_old_feed_when_url_replaced_mid_flight(
    database, monkeypatch
):
    old_url = "https://www.goodreads.com/review/list_rss/33333?key=old&shelf=read"
    new_url = "https://www.goodreads.com/review/list_rss/44444?key=new&shelf=read"
    main.update_goodreads_rss_settings(main.GoodreadsRSSSettingsIn(url=old_url))

    async def scenario():
        old_fetch_started = asyncio.Event()
        release_old_fetch = asyncio.Event()

        async def handler(request: httpx.Request) -> httpx.Response:
            shelf = request.url.params.get("shelf")
            if "/33333" in request.url.path:
                if shelf == "read":
                    old_fetch_started.set()
                    await release_old_fetch.wait()
                    return httpx.Response(
                        200,
                        content=_goodreads_rss_xml("Old Feed Read", "Old Author", rating=4),
                        headers={"content-type": "application/rss+xml"},
                    )
                if shelf == "to-read":
                    await release_old_fetch.wait()
                    return httpx.Response(
                        200,
                        content=_goodreads_rss_xml("Old Feed Shelf", "Old Author"),
                        headers={"content-type": "application/rss+xml"},
                    )
                return httpx.Response(404, content=b"Not Found")
            if "/44444" in request.url.path:
                if shelf == "read":
                    return httpx.Response(
                        200,
                        content=_goodreads_rss_xml("New Feed Read", "New Author", rating=5),
                        headers={"content-type": "application/rss+xml"},
                    )
                if shelf == "to-read":
                    return httpx.Response(
                        200,
                        content=_goodreads_rss_xml("New Feed Shelf", "New Author"),
                        headers={"content-type": "application/rss+xml"},
                    )
                return httpx.Response(404, content=b"Not Found")
            raise AssertionError(f"Unexpected request URL: {request.url}")

        _patch_goodreads_mock_transport(monkeypatch, handler)

        old_sync = asyncio.create_task(main._sync_goodreads_rss(old_url))
        await asyncio.wait_for(old_fetch_started.wait(), timeout=2.0)

        main.update_goodreads_rss_settings(main.GoodreadsRSSSettingsIn(url=new_url))
        new_sync = asyncio.create_task(main._sync_goodreads_rss(new_url))

        release_old_fetch.set()
        return await asyncio.wait_for(asyncio.gather(old_sync, new_sync), timeout=2.0)

    old_result, new_result = asyncio.run(scenario())
    assert old_result["skipped"] == "settings_changed"
    assert "skipped" not in new_result
    assert new_result["imported"] == 1
    assert new_result["shelves"] == {"to-read": 1, "currently-reading": 0}

    assert [r["title"] for r in rows("SELECT title FROM reads ORDER BY title")] == [
        "New Feed Read"
    ]
    assert [
        r["title"]
        for r in rows("SELECT title FROM goodreads_shelf_items ORDER BY title")
    ] == ["New Feed Shelf"]
    configured = safe_settings(include_api_tokens=False)
    assert configured["goodreads_rss_url"] == new_url
    assert configured["goodreads_rss_last_status"] == "succeeded"


def test_sync_goodreads_rss_commits_when_same_url_resaved_mid_flight(
    database, monkeypatch
):
    feed_url = "https://www.goodreads.com/review/list_rss/55555?key=same&shelf=read"
    main.update_goodreads_rss_settings(main.GoodreadsRSSSettingsIn(url=feed_url))
    gen_before = main.read_goodreads_rss_settings_generation()

    async def scenario():
        fetch_started = asyncio.Event()
        release_fetch = asyncio.Event()

        async def handler(request: httpx.Request) -> httpx.Response:
            shelf = request.url.params.get("shelf")
            if shelf == "read":
                fetch_started.set()
                await release_fetch.wait()
                return httpx.Response(
                    200,
                    content=_goodreads_rss_xml("Kept Read", "Same Author", rating=5),
                    headers={"content-type": "application/rss+xml"},
                )
            if shelf == "to-read":
                await release_fetch.wait()
                return httpx.Response(
                    200,
                    content=_goodreads_rss_xml("Kept Shelf", "Same Author"),
                    headers={"content-type": "application/rss+xml"},
                )
            return httpx.Response(404, content=b"Not Found")

        _patch_goodreads_mock_transport(monkeypatch, handler)

        sync_task = asyncio.create_task(main.handle_job("goodreads_rss"))
        await asyncio.wait_for(fetch_started.wait(), timeout=2.0)

        # Re-saving the unchanged URL must not bump generation or supersede the sync.
        main.update_goodreads_rss_settings(main.GoodreadsRSSSettingsIn(url=feed_url))
        assert main.read_goodreads_rss_settings_generation() == gen_before

        release_fetch.set()
        return await asyncio.wait_for(sync_task, timeout=2.0)

    result = asyncio.run(scenario())
    assert "skipped" not in result
    assert result["imported"] == 1
    assert result["shelves"] == {"to-read": 1, "currently-reading": 0}
    assert result["job_id"]
    assert [r["title"] for r in rows("SELECT title FROM reads")] == ["Kept Read"]
    assert [r["title"] for r in rows("SELECT title FROM goodreads_shelf_items")] == [
        "Kept Shelf"
    ]
    configured = safe_settings(include_api_tokens=False)
    assert configured["goodreads_rss_last_status"] == "succeeded"


@pytest.mark.parametrize("initial_save", [False, True])
def test_import_goodreads_rss_expected_generation_fences_stale_reads(
    database, monkeypatch, initial_save
):
    feed_url = "https://www.goodreads.com/review/list_rss/66666?key=direct&shelf=read"
    if not initial_save:
        main.update_goodreads_rss_settings(main.GoodreadsRSSSettingsIn(url=feed_url))
    expected_gen = main.read_goodreads_rss_settings_generation()

    async def fake_fetch(_url: str, **_kwargs):
        replacement = feed_url.replace("66666", "77777") if initial_save else ""
        main.update_goodreads_rss_settings(main.GoodreadsRSSSettingsIn(url=replacement))
        return (
            _goodreads_rss_xml("Fenced Direct Read", "Direct Author", rating=4),
            "application/rss+xml",
        )

    monkeypatch.setattr(ingestion, "fetch_bytes", fake_fetch)

    with pytest.raises(ingestion.GoodreadsRSSSyncSupersededError):
        asyncio.run(
            import_goodreads_rss(feed_url, expected_generation=expected_gen)
        )
    assert (
        row("SELECT COUNT(*) count FROM reads WHERE source='goodreads_rss'")["count"]
        == 0
    )


def test_sync_goodreads_rss_discards_reads_when_settings_update_between_read_and_shelf_http(
    database, monkeypatch
):
    feed_url = "https://www.goodreads.com/review/list_rss/77777?key=boundary&shelf=read"
    main.update_goodreads_rss_settings(main.GoodreadsRSSSettingsIn(url=feed_url))

    async def scenario():
        read_fetch_completed = asyncio.Event()
        release_shelf_fetch = asyncio.Event()

        async def handler(request: httpx.Request) -> httpx.Response:
            shelf = request.url.params.get("shelf")
            if shelf == "read":
                read_fetch_completed.set()
                return httpx.Response(
                    200,
                    content=_goodreads_rss_xml("Boundary HTTP Read", "Boundary Author", rating=5),
                    headers={"content-type": "application/rss+xml"},
                )
            if shelf == "to-read":
                await release_shelf_fetch.wait()
                return httpx.Response(
                    200,
                    content=_goodreads_rss_xml("Boundary HTTP Shelf", "Boundary Author"),
                    headers={"content-type": "application/rss+xml"},
                )
            return httpx.Response(404, content=b"Not Found")

        _patch_goodreads_mock_transport(monkeypatch, handler)

        sync_task = asyncio.create_task(main.handle_job("goodreads_rss"))
        await asyncio.wait_for(read_fetch_completed.wait(), timeout=2.0)

        # Read HTTP already completed while shelf HTTP is still in flight;
        # updating settings must not block and must fence the entire commit.
        update_result = main.update_goodreads_rss_settings(
            main.GoodreadsRSSSettingsIn(url="")
        )
        assert update_result == {"saved": True, "configured": False}

        release_shelf_fetch.set()
        return await asyncio.wait_for(sync_task, timeout=2.0)

    result = asyncio.run(scenario())
    assert result == {
        "imported": 0,
        "shelves": {},
        "synced_at": "",
        "skipped": "settings_changed",
    }
    assert (
        row("SELECT COUNT(*) count FROM reads WHERE source='goodreads_rss'")["count"]
        == 0
    )
    assert row("SELECT COUNT(*) count FROM goodreads_shelf_items")["count"] == 0
    assert row("SELECT COUNT(*) count FROM jobs WHERE kind='score'")["count"] == 0
    configured = safe_settings(include_api_tokens=False)
    assert configured["goodreads_rss_url"] == ""
    assert configured["goodreads_rss_last_status"] == ""
    assert configured["goodreads_rss_last_sync_at"] == ""
    assert configured["goodreads_rss_last_attempt_at"] == ""
    assert configured["goodreads_rss_last_error"] == ""


def test_sync_goodreads_rss_prevents_settings_interleave_at_read_shelf_commit_boundary(
    database, monkeypatch
):
    import contextvars
    import threading

    feed_url = "https://www.goodreads.com/review/list_rss/88888?key=atomic&shelf=read"
    main.update_goodreads_rss_settings(main.GoodreadsRSSSettingsIn(url=feed_url))

    async def handler(request: httpx.Request) -> httpx.Response:
        shelf = request.url.params.get("shelf")
        if shelf == "read":
            return httpx.Response(
                200,
                content=_goodreads_rss_xml("Atomic Read", "Atomic Author", rating=5),
                headers={"content-type": "application/rss+xml"},
            )
        if shelf == "to-read":
            return httpx.Response(
                200,
                content=_goodreads_rss_xml("Atomic Shelf", "Atomic Author"),
                headers={"content-type": "application/rss+xml"},
            )
        return httpx.Response(404, content=b"Not Found")

    _patch_goodreads_mock_transport(monkeypatch, handler)

    read_connections: list[object] = []
    shelf_connections: list[object] = []
    put_started = threading.Event()
    put_finished = threading.Event()
    put_errors: list[BaseException] = []
    put_interleaved_at_boundary: list[bool] = []
    put_thread_holder: list[threading.Thread] = []

    original_apply_reads = ingestion._apply_goodreads_read_rss
    original_apply_shelves = ingestion._apply_goodreads_shelves

    def run_settings_put() -> None:
        put_started.set()
        try:
            main.update_goodreads_rss_settings(main.GoodreadsRSSSettingsIn(url=""))
        except BaseException as exc:  # pragma: no cover - surfaced by assertion below
            put_errors.append(exc)
        finally:
            put_finished.set()

    def wrapped_apply_reads(content: bytes, *, connection=None, expected_generation=None):
        read_connections.append(connection)
        count = original_apply_reads(
            content,
            connection=connection,
            expected_generation=expected_generation,
        )
        # Attempt a concurrent settings PUT right after reads are applied and
        # before shelves are applied. Because both share one BEGIN IMMEDIATE
        # transaction, the PUT must wait for the shared commit rather than
        # advancing the generation between reads and shelves.
        ctx = contextvars.copy_context()
        put_thread = threading.Thread(target=ctx.run, args=(run_settings_put,))
        put_thread_holder.append(put_thread)
        put_thread.start()
        assert put_started.wait(timeout=2.0)
        put_interleaved_at_boundary.append(put_finished.wait(timeout=0.05))
        return count

    def wrapped_apply_shelves(fetched_shelves, shelves=ingestion.DEFAULT_GOODREADS_SHELVES, *, connection=None):
        shelf_connections.append(connection)
        return original_apply_shelves(fetched_shelves, shelves=shelves, connection=connection)

    monkeypatch.setattr(ingestion, "_apply_goodreads_read_rss", wrapped_apply_reads)
    monkeypatch.setattr(ingestion, "_apply_goodreads_shelves", wrapped_apply_shelves)

    result = asyncio.run(main._sync_goodreads_rss(feed_url))
    assert len(put_thread_holder) == 1
    put_thread_holder[0].join(timeout=2.0)
    assert not put_thread_holder[0].is_alive()
    assert put_errors == []

    # Reads and shelves must have executed on the exact same open SQLite connection,
    # preventing the settings PUT from interleaving between them.
    assert len(read_connections) == 1 and read_connections[0] is not None
    assert shelf_connections == read_connections
    assert put_interleaved_at_boundary == [False]
    assert "skipped" not in result
    assert result["imported"] == 1
    assert result["shelves"] == {"to-read": 1, "currently-reading": 0}
    assert result["synced_at"]

    # After the shared commit completed, the waiting settings PUT ran cleanly.
    configured = safe_settings(include_api_tokens=False)
    assert configured["goodreads_rss_url"] == ""
    assert configured["goodreads_rss_last_status"] == ""
    assert row("SELECT COUNT(*) count FROM goodreads_shelf_items")["count"] == 0


def test_goodreads_csv_import_is_idempotent(database):
    payload = b'Book Id,Title,Author,My Rating,Date Read,ISBN13\n1,"A Book, With Comma",Writer,5,2026/01/02,"=\"9781234567890\""\n'
    assert import_goodreads_csv(payload) == 1
    assert import_goodreads_csv(payload) == 1
    assert row("SELECT COUNT(*) count FROM reads WHERE title='A Book, With Comma'")["count"] == 1


def test_goodreads_reimports_preserve_known_read_date_when_feed_date_is_blank(database, monkeypatch):
    dated_csv = (
        b'Book Id,Title,Author,My Rating,Date Read,ISBN13\n'
        b'1,CSV Read,Writer,5,2024/03/04,\n'
    )
    undated_csv = (
        b'Book Id,Title,Author,My Rating,Date Read,ISBN13\n'
        b'1,CSV Read,Writer,5,,\n'
    )
    import_goodreads_csv(dated_csv)
    import_goodreads_csv(undated_csv)
    assert row("SELECT read_at FROM reads WHERE title='CSV Read'")["read_at"] == "2024/03/04"
    import_goodreads_csv(
        b'Book Id,Title,Author,My Rating,Date Read,ISBN13\n'
        b'1,CSV Read,Writer,5,not-a-date,\n'
    )
    assert row("SELECT read_at FROM reads WHERE title='CSV Read'")["read_at"] == "2024/03/04"
    # DictReader yields None for an omitted field in a short row. Ignore it
    # safely instead of turning a malformed upload into an AttributeError.
    assert import_goodreads_csv(
        b'Book Id,Title,Author,My Rating,Date Read,ISBN13\n'
        b'2,Truncated row\n'
    ) == 0

    import_goodreads_csv(
        b'Book Id,Title,Author,My Rating,Date Read,ISBN13\n'
        b'2,RSS Read,Writer,4,2023/02/01,\n'
    )
    with transaction() as con:
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf,title,author) "
            "VALUES('to-read','RSS Read','Writer')"
        )

    async def fetch_bytes(*_args, **_kwargs):
        return b"", "application/rss+xml"

    class Feed:
        entries = [{
            "title": "RSS Read",
            "author_name": "Writer",
            "user_rating": "4",
            "user_read_at": "not-a-date",
            "isbn13": "9780306406157",
        }]

    monkeypatch.setattr(ingestion, "fetch_bytes", fetch_bytes)
    monkeypatch.setattr(ingestion.feedparser, "parse", lambda _content: Feed())
    asyncio.run(import_goodreads_rss("https://www.goodreads.com/review/list_rss/reader?shelf=read"))
    assert row("SELECT read_at FROM reads WHERE title='RSS Read'")["read_at"] == "2023/02/01"
    assert row("SELECT isbn FROM reads WHERE title='RSS Read'")["isbn"] == "9780306406157"
    assert row(
        "SELECT COUNT(*) count FROM goodreads_shelf_items WHERE title='RSS Read'"
    )["count"] == 0


def test_goodreads_csv_recovers_isbn10_formulas_merges_duplicate_rows_and_reconciles_identities(
    database,
):
    from afterword_engine.identity import ReadIdentityIndex

    goodreads_payload = (
        "Title,Author,Additional Authors,My Rating,Date Read,Exclusive Shelf,ISBN,ISBN13\n"
        '"The Martian",Andy Weir,,5,2025/05/01,read,="0553418025",=""\n'
        '"Snow Crash",Neal Stephenson,,4,2024/09/10,read,="0-385-49081-X",=""\n'
        '"A Canticle for Leibowitz","Walter M. Miller, Jr.",,4,2023/06/19,read,="0553273817",="9781234567890"\n'
        '"Invalid Identifiers",Solo Writer,,3,2024/01/02,read,="B08FHBV4ZX",="9781234567890"\n'
        '"Project Hail Mary (Unabridged)",Andy Weir,,5,2025/08/10,read,="",=""\n'
        '"Project Hail Mary",Andy Weir,Ray Porter,0,2023/02/01,read,="0593135202",=""\n'
        '"MaddAddam (MaddAddam, #1)",Margaret Atwood,,4,2022/04/01,read,="",="9780385528771"\n'
    ).encode("utf-8")

    assert import_goodreads_csv(goodreads_payload) == 6

    martian = row("SELECT isbn, rating FROM reads WHERE title='The Martian'")
    assert martian == {"isbn": "9780553418026", "rating": 5.0}
    assert row("SELECT isbn FROM reads WHERE title='Snow Crash'")["isbn"] == "9780385490818"
    assert (
        row("SELECT isbn FROM reads WHERE title='A Canticle for Leibowitz'")["isbn"]
        == "9780553273816"
    )
    assert row("SELECT isbn FROM reads WHERE title='Invalid Identifiers'")["isbn"] is None

    hail_mary_rows = rows(
        "SELECT title, author, additional_authors, rating, read_at, isbn "
        "FROM reads WHERE author='Andy Weir' AND title LIKE 'Project Hail Mary%'"
    )
    assert hail_mary_rows == [
        {
            "title": "Project Hail Mary (Unabridged)",
            "author": "Andy Weir",
            "additional_authors": "Ray Porter",
            "rating": 5.0,
            "read_at": "2025/08/10",
            "isbn": "9780593135204",
        }
    ]

    index = ReadIdentityIndex.from_reads(rows("SELECT * FROM reads"))
    assert index.matches(
        {
            "title": "El Marciano (Edición Española)",
            "author": "Andy Weir",
            "isbn13": "9780553418026",
        }
    )

    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE is_default=1 LIMIT 1"
        ).fetchone()[0]
        cand_id = con.execute(
            "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
            "VALUES(?,?,88,'recommended',?,?)",
            ("Unmatched Weir Work", "Andy Weir", source_id, "unmatched weir work"),
        ).lastrowid
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',"
            "provider='openlibrary',work_id='/works/OL999999W' WHERE candidate_id=?",
            (cand_id,),
        )
    due_batch, total_due = ingestion._select_read_work_identity_batch(25)
    due_isbns = {entry["isbn"] for _priority, entry in due_batch}
    assert "9780553418026" in due_isbns
    assert total_due >= 2

    storygraph_followup = (
        "Title,Authors,ISBN/UID,Read Status,Last Date Read,Star Rating\n"
        '"MaddAddam","Margaret  Atwood",9780307455475,read,2025/10/12,4.75\n'
    ).encode("utf-8")
    assert import_csv(storygraph_followup) == {"imported": 1, "source": "storygraph_csv"}

    maddaddam_rows = rows(
        "SELECT title, author, rating, read_at, isbn FROM reads WHERE title LIKE 'MaddAddam%'"
    )
    assert maddaddam_rows == [
        {
            "title": "MaddAddam (MaddAddam, #1)",
            "author": "Margaret Atwood",
            "rating": 4.75,
            "read_at": "2025/10/12",
            "isbn": "9780385528771",
        }
    ]

def test_local_cpu_scoring_runs_without_model_download(database):
    assert asyncio.run(score_all("local", "hashing-768")) == 4
    assert row("SELECT score FROM candidates ORDER BY score DESC LIMIT 1")["score"] > 0
    first_count = row("SELECT COUNT(*) count FROM embeddings")["count"]
    assert first_count == 8
    assert asyncio.run(score_all("local", "hashing-768")) == 4
    assert row("SELECT COUNT(*) count FROM embeddings")["count"] == first_count


def test_cached_vectors_batches_cache_reads(database, monkeypatch):
    import afterword_engine.scoring as scoring_module

    candidates = rows("SELECT * FROM candidates")
    embedder = get_embedder("local", "hashing-768")
    cache_queries = []
    original_rows = scoring_module.rows

    def capture_rows(query, params=()):
        cache_queries.append(query)
        return original_rows(query, params)

    monkeypatch.setattr(scoring_module, "rows", capture_rows)
    vectors = asyncio.run(cached_vectors(embedder, "candidate", candidates))

    assert len(vectors) == len(candidates)
    assert len(cache_queries) == 1
    assert "entity_id IN" in cache_queries[0]


def test_embedding_rebuild_replaces_every_stored_vector(database):
    assert asyncio.run(score_all("local", "hashing-768")) == 4
    assert row("SELECT COUNT(*) count FROM embeddings")["count"] == 8
    result = asyncio.run(handle_job("rebuild_embeddings"))
    assert result == {"embeddings": 8, "scored": 4}
    assert row("SELECT COUNT(*) count FROM embeddings")["count"] == 8

def test_failed_embedding_rebuild_keeps_previous_provider_cache(database, monkeypatch):
    with transaction() as con:
        con.execute(
            "INSERT INTO embeddings(entity_type,entity_id,backend,model,vector,dimensions,content_hash) VALUES('read',999,'legacy','old-model',?,?,?)",
            (b"\x00\x00\x00\x00", 1, "legacy-hash"),
        )

    async def unavailable(*_args, **_kwargs):
        raise RuntimeError("provider unavailable")

    monkeypatch.setattr("afterword_engine.main.rebuild_all_embeddings", unavailable)
    with pytest.raises(RuntimeError, match="provider unavailable"):
        asyncio.run(handle_job("rebuild_embeddings"))
    assert row("SELECT COUNT(*) count FROM embeddings WHERE backend='legacy'")["count"] == 1


def test_failed_embedding_rebuild_keeps_active_provider_cache(database, monkeypatch):
    assert asyncio.run(score_all("local", "hashing-768")) == 4
    before = rows(
        "SELECT entity_type,entity_id,backend,model,vector,content_hash "
        "FROM embeddings ORDER BY entity_type,entity_id"
    )

    class BrokenEmbedder:
        name = "local"
        model = "hashing-768"

        async def embed(self, _texts):
            raise RuntimeError("provider unavailable")

    monkeypatch.setattr(
        "afterword_engine.scoring.get_embedder",
        lambda *_args, **_kwargs: BrokenEmbedder(),
    )
    with pytest.raises(RuntimeError, match="provider unavailable"):
        asyncio.run(rebuild_all_embeddings("local", "hashing-768"))

    after = rows(
        "SELECT entity_type,entity_id,backend,model,vector,content_hash "
        "FROM embeddings ORDER BY entity_type,entity_id"
    )
    assert after == before


def test_private_source_addresses_are_rejected(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args, **kwargs: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))])
    with pytest.raises(ValueError, match="Private"):
        validate_public_url("https://books.example.test/list")

def test_nyt_source_endpoints_reject_inline_credentials(database):
    url = "https://api.nytimes.com/svc/books/v3/lists/overview.json?api-key=never-store-this"
    with TestClient(app, headers=authenticated_headers()) as client:
        preview = client.post("/api/sources/preview", json={"url": url})
        assert preview.status_code == 400
        assert "encrypted NYT API settings" in preview.json()["detail"]
        created = client.post("/api/sources", json={"name": "NYT", "url": url})
        assert created.status_code == 400
        assert "never-store-this" not in created.text

def test_api_boots_and_serves_recommendations(database):
    with TestClient(app, headers=authenticated_headers()) as client:
        assert client.get("/api/health").json()["ok"] is True
        overview = client.get("/api/overview")
        assert overview.status_code == 200
        assert len(overview.json()["recommendations"]) == 4
        saved = client.post("/api/recommendations/1/feedback", json={"action":"save"})
        assert saved.json()["status"] == "saved"
        assert client.put("/api/sources/99999/toggle").status_code == 404
        with transaction() as con:
            cursor = con.execute(
                "INSERT INTO sources(name,url,enabled) VALUES(?,?,0)",
                ("Filter API", "https://example.com/filter-api"),
            )
            source_id = cursor.lastrowid
        updated = client.put(
            f"/api/sources/{source_id}",
            json={
                "filters": {
                    "include_genres": ["Fantasy", "fantasy"],
                    "exclude_genres": ["Romance"],
                }
            },
        )
        assert updated.status_code == 200
        assert updated.json()["filters"] == {
            "include_genres": ["Fantasy"],
            "exclude_genres": ["Romance"],
        }
        source = next(
            item for item in client.get("/api/overview").json()["sources"]
            if item["id"] == source_id
        )
        assert source["filters"] == updated.json()["filters"]
        token = client.post(
            "/api/settings/api-tokens", json={"name": "Source filter test"}
        ).json()["token"]
        assert next(
            item
            for item in client.get(
                "/api/v1/sources", headers={"Authorization": f"Bearer {token}"}
            ).json()
            if item["id"] == source_id
        )["filters"] == updated.json()["filters"]
        invalid = client.put("/api/settings", json={"embedding_backend":"not-real","embedding_model":"x"})
        assert invalid.status_code == 400
        schedule = client.put("/api/sources/schedule", json={"interval_hours": 168})
        assert schedule.status_code == 200
        assert client.get("/api/overview").json()["settings"]["source_sync_interval_hours"] == 168
        rebuild = client.post("/api/embeddings/rebuild")
        assert rebuild.status_code == 200 and rebuild.json()["job_id"]


def test_mark_read_removes_shortlist_book_and_adds_it_to_read_history(database):
    with transaction() as con:
        con.execute("UPDATE candidates SET status='saved' WHERE id IN (1,2)")
        book = con.execute("SELECT title,author FROM candidates WHERE id=1").fetchone()

    with TestClient(app, headers=authenticated_headers()) as client:
        response = client.post("/api/recommendations/1/read", json={"rating": 4})
        shortlist = client.get("/api/recommendations?status=saved")
        history = client.get("/api/reading-history")

    assert response.status_code == 200
    assert response.json()["status"] == "read"
    assert all(item["id"] != 1 for item in shortlist.json())
    read = next(
        item
        for item in history.json()
        if item["title"] == book["title"] and item["author"] == book["author"]
    )
    assert read["rating"] == 4


def test_recommendations_filter_and_paginate_in_sql(database):
    with transaction() as con:
        con.execute("UPDATE candidates SET status='recommended', score=id")
        con.execute("UPDATE candidates SET status='saved' WHERE id=1")

    with TestClient(app, headers=authenticated_headers()) as client:
        page = client.get("/api/recommendations?status=recommended&limit=2&offset=1")
        assert page.status_code == 200
        assert len(page.json()) == 2
        assert all(item["status"] == "recommended" for item in page.json())

        saved = client.get("/api/recommendations?status=saved")
        assert [item["id"] for item in saved.json()] == [1]
        discover = client.get("/api/recommendations?status=recommended")
        assert 2 in {item["id"] for item in discover.json()}

        with transaction() as con:
            con.execute("UPDATE candidates SET status='imported' WHERE id=2")

        overview = client.get("/api/overview?recommendation_limit=1")
        assert [item["status"] for item in overview.json()["recommendations"]] == [
            "recommended",
            "imported",
            "saved",
        ]


def test_overview_payload_reuses_one_database_connection(database, monkeypatch):
    import afterword_engine.main as main_module

    connections = []
    original_connect = main_module.connect
    unsealed_values = []
    original_unseal = engine_database.unseal
    statements = []

    def capture_connect():
        connection = original_connect()
        connection.set_trace_callback(statements.append)
        connections.append(connection)
        return connection

    def count_unseal(value):
        unsealed_values.append(value)
        return original_unseal(value)

    monkeypatch.setattr(main_module, "connect", capture_connect)
    monkeypatch.setattr(engine_database, "unseal", count_unseal)
    overview = main_module.overview_payload()

    assert len(overview["recommendations"]) == 4
    assert "api_tokens" in overview["settings"]
    assert len(connections) == 1
    assert sum(query.strip() == "SELECT * FROM reads ORDER BY COALESCE(read_at, created_at) DESC, id DESC" for query in statements) == 1
    assert sum("WHERE c.status IN ('saved','imported')" in query for query in statements) == 1
    assert len(unsealed_values) == row(
        "SELECT COUNT(*) count FROM settings WHERE secret=1"
    )["count"]


def test_tracked_recommendations_reuses_a_supplied_database_connection(database, monkeypatch):
    import afterword_engine.main as main_module

    connections = []
    original_connect = main_module.connect

    def capture_connect():
        connection = original_connect()
        connections.append(connection)
        return connection

    monkeypatch.setattr(main_module, "connect", capture_connect)
    with main_module.connect() as connection:
        values, run_id = main_module.tracked_recommendations(
            connection=connection,
            status="recommended",
            limit=100,
        )

    assert run_id
    assert isinstance(values, list)
    assert len(connections) == 1


def test_librarr_only_setting_update_skips_embedding_health(database, monkeypatch):
    import afterword_engine.main as main_module

    def reject_embedding_check(*_args, **_kwargs):
        raise AssertionError("unchanged embedding settings should not be checked")

    monkeypatch.setattr(main_module, "get_embedder", reject_embedding_check)
    with TestClient(app, headers=authenticated_headers()) as client:
        response = client.put("/api/settings", json={"librarr_media_type": "ebook"})

    assert response.status_code == 200
    assert response.json()["embedding"]["checked"] is False
    assert row("SELECT value FROM settings WHERE key='librarr_media_type'")["value"] == "ebook"


def test_overview_bounds_decisions_and_reports_more(database):
    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected'")
        candidate_ids = [
            item["id"]
            for item in con.execute("SELECT id FROM candidates ORDER BY id LIMIT 2")
        ]
        con.executemany(
            "INSERT INTO feedback(candidate_id,action) VALUES(?,'reject')",
            [(candidate_id,) for candidate_id in candidate_ids],
        )

    with TestClient(app, headers=authenticated_headers()) as client:
        response = client.get("/api/overview?decision_limit=1")

    assert response.status_code == 200
    assert len(response.json()["decisions"]) == 1
    assert response.json()["decisions_has_more"] is True


def test_settings_encrypt_and_preserve_api_keys(database):
    payload = {"embedding_backend":"local","embedding_model":"anything","embedding_url":"","embedding_api_key":"embedding-secret","librarr_url":"http://librarr:5050","librarr_api_key":"librarr-secret","librarr_media_type":"ebook"}
    with TestClient(app, headers=authenticated_headers()) as client:
        assert client.put("/api/settings", json=payload).status_code == 200
        payload["embedding_api_key"] = payload["librarr_api_key"] = ""
        assert client.put("/api/settings", json=payload).status_code == 200
    stored = row("SELECT value,secret FROM settings WHERE key='librarr_api_key'")
    assert stored["secret"] == 1 and stored["value"].startswith("fernet:") and "librarr-secret" not in stored["value"]
    assert row("SELECT value FROM settings WHERE key='librarr_media_type'")["value"] == "ebook"


def test_partial_settings_updates_preserve_sibling_fields_and_require_initial_librarr_key(
    database, monkeypatch
):
    import afterword_engine.main as main_module

    with TestClient(app, headers=authenticated_headers()) as client:
        missing_key = client.put(
            "/api/settings",
            json={
                "librarr_url": "http://librarr:5050",
                "librarr_api_key": "",
                "librarr_media_type": "ebook",
            },
        )
        assert missing_key.status_code == 400
        assert missing_key.json()["detail"] == "Enter a Librarr API key for the first connection."

        omitted_key = client.put(
            "/api/settings",
            json={"librarr_url": "http://librarr:5050"},
        )
        assert omitted_key.status_code == 400
        assert omitted_key.json()["detail"] == "Enter a Librarr API key for the first connection."

        saved_librarr = client.put(
            "/api/settings",
            json={
                "librarr_url": "http://librarr:5050",
                "librarr_api_key": "librarr-initial-secret",
                "librarr_media_type": "ebook",
            },
        )
        assert saved_librarr.status_code == 200

        saved_embeddings = client.put(
            "/api/settings",
            json={
                "embedding_backend": "local",
                "embedding_model": "hashing-768",
                "embedding_url": "",
                "embedding_api_key": "embedding-initial-secret",
            },
        )
        assert saved_embeddings.status_code == 200

        def reject_embedding_check(*_args, **_kwargs):
            raise AssertionError("unchanged embedding settings should not be checked")

        monkeypatch.setattr(main_module, "get_embedder", reject_embedding_check)
        updated_format = client.put(
            "/api/settings",
            json={
                "librarr_url": "http://librarr:5050",
                "librarr_api_key": "",
                "librarr_media_type": "audiobook",
            },
        )
        assert updated_format.status_code == 200
        assert updated_format.json()["embedding"]["checked"] is False

    private = main_module.private_settings()
    assert private["librarr_url"] == "http://librarr:5050"
    assert private["librarr_api_key"] == "librarr-initial-secret"
    assert private["librarr_media_type"] == "audiobook"
    assert private["embedding_api_key"] == "embedding-initial-secret"
    assert row("SELECT COUNT(*) count FROM recommendation_runs")["count"] == 0


def test_settings_reject_private_librarr_host_even_with_a_key(database):
    import afterword_engine.main as main_module

    with TestClient(app, headers=authenticated_headers()) as client:
        rejected = client.put(
            "/api/settings",
            json={
                "librarr_url": "http://10.0.0.1:5050",
                "librarr_api_key": "librarr-secret",
                "librarr_media_type": "ebook",
            },
        )
        assert rejected.status_code == 400
    private = main_module.private_settings()
    assert private.get("librarr_url", "") == ""
    assert private.get("librarr_api_key", "") == ""


def test_settings_clear_flags_wipe_keys_and_preserve_on_failed_health_check(
    database, monkeypatch
):
    import afterword_engine.main as main_module
    from afterword_engine.librarr import _service

    monkeypatch.setattr(main_module.settings, "embedding_allowed_hosts", "embed.example.org")

    health_calls: list[tuple[str, str, str, str]] = []
    reject_keyless = False

    class FakeEmbedder:
        def __init__(self, backend: str, model: str, url: str, key: str):
            self.backend = backend
            self.model = model
            self.url = url
            self.key = key

        async def health(self):
            health_calls.append((self.backend, self.model, self.url, self.key))
            if reject_keyless and not self.key:
                return {"ok": False, "error": "401 Unauthorized"}
            return {"ok": True, "backend": self.backend, "model": self.model, "dimensions": 2}

    monkeypatch.setattr(
        main_module,
        "get_embedder",
        lambda backend, model, url, key: FakeEmbedder(backend, model, url, key),
    )

    headers = authenticated_headers()
    with TestClient(app, headers=headers) as client:
        initial = client.put(
            "/api/settings",
            json={
                "embedding_backend": "openai-compatible",
                "embedding_model": "bge-m3",
                "embedding_url": "https://embed.example.org/v1",
                "embedding_api_key": "k-emb1",
                "librarr_url": "http://librarr:5050",
                "librarr_api_key": "k-lib1",
                "librarr_media_type": "ebook",
            },
        )
        assert initial.status_code == 200
        assert health_calls[-1] == (
            "openai-compatible",
            "bge-m3",
            "https://embed.example.org/v1",
            "k-emb1",
        )

        # Clear flags default to False: blank keys still preserve stored values.
        preserved = client.put(
            "/api/settings",
            json={
                "embedding_backend": "openai-compatible",
                "embedding_model": "bge-m3",
                "embedding_url": "https://embed.example.org/v1",
                "embedding_api_key": "",
                "clear_embedding_api_key": False,
                "librarr_url": "http://librarr:5050",
                "librarr_api_key": "",
                "clear_librarr_api_key": False,
                "librarr_media_type": "ebook",
            },
        )
        assert preserved.status_code == 200
        assert preserved.json()["embedding"]["checked"] is False
        assert main_module.private_settings()["embedding_api_key"] == "k-emb1"
        assert main_module.private_settings()["librarr_api_key"] == "k-lib1"

        # Changing a target field while clearing the key still probes the provider and preserves the stored key on failure.
        reject_keyless = True
        calls_before = len(health_calls)
        failed_target_change = client.put(
            "/api/settings",
            json={
                "embedding_backend": "openai-compatible",
                "embedding_model": "bge-large",
                "embedding_url": "https://embed.example.org/v1",
                "embedding_api_key": "",
                "clear_embedding_api_key": True,
            },
        )
        assert failed_target_change.status_code == 400
        assert "401 Unauthorized" in failed_target_change.json()["detail"]
        assert len(health_calls) == calls_before + 1
        assert health_calls[-1] == (
            "openai-compatible",
            "bge-large",
            "https://embed.example.org/v1",
            "",
        )
        assert main_module.private_settings()["embedding_api_key"] == "k-emb1"

        # Key-clear-only request skips live health checks and wipes embedding_api_key even when keyless probes fail.
        calls_before_clear = len(health_calls)
        cleared_emb = client.put(
            "/api/settings",
            json={
                "embedding_backend": "openai-compatible",
                "embedding_model": "bge-m3",
                "embedding_url": "https://embed.example.org/v1",
                "embedding_api_key": "",
                "clear_embedding_api_key": True,
            },
        )
        assert cleared_emb.status_code == 200
        assert cleared_emb.json()["embedding"]["ok"] is True
        assert cleared_emb.json()["embedding"]["checked"] is False
        assert len(health_calls) == calls_before_clear
        assert main_module.private_settings()["embedding_api_key"] == ""
        assert main_module.safe_settings()["embedding_api_key_set"] is False

        # Disconnecting Librarr clears URL and API key; stale Librarr calls are rejected.
        disconnected = client.put(
            "/api/settings",
            json={
                "librarr_url": "",
                "librarr_api_key": "",
                "clear_librarr_api_key": True,
            },
        )
        assert disconnected.status_code == 200
        assert main_module.private_settings()["librarr_url"] == ""
        assert main_module.private_settings()["librarr_api_key"] == ""
        assert main_module.safe_settings()["librarr_api_key_set"] is False
        with pytest.raises(ValueError, match="Connect Librarr first"):
            _service(main_module.private_settings())

        candidate_id = row("SELECT id FROM candidates LIMIT 1")["id"]
        assert (
            client.post(
                f"/api/recommendations/{candidate_id}/feedback",
                json={"action": "save"},
            ).status_code
            == 200
        )
        stale_import = client.post(f"/api/recommendations/{candidate_id}/import", json={})
        assert stale_import.status_code == 409
        assert stale_import.json()["detail"] == "Connect Librarr first"


def test_settings_clear_embedding_api_key_skips_host_check_on_unallowlisted_host(
    database, monkeypatch
):
    import afterword_engine.main as main_module

    # Save a remote embedding provider and API key, then disallow its host.
    main_module.upsert_settings(
        {
            "embedding_backend": "ollama",
            "embedding_model": "nomic-embed-text",
            "embedding_url": "http://unallowlisted-embed.internal:11434",
            "embedding_api_key": "k-emb-unallowlisted",
        }
    )
    monkeypatch.setattr(main_module.settings, "embedding_allowed_hosts", "")

    def _fail_get_embedder(*_args, **_kwargs):
        raise AssertionError("embedder.health() should not run when clearing only the key")

    monkeypatch.setattr(main_module, "get_embedder", _fail_get_embedder)

    with TestClient(app, headers=authenticated_headers()) as client:
        cleared = client.put(
            "/api/settings",
            json={
                "embedding_backend": "ollama",
                "embedding_model": "nomic-embed-text",
                "embedding_url": "http://unallowlisted-embed.internal:11434",
                "embedding_api_key": "",
                "clear_embedding_api_key": True,
            },
        )
        assert cleared.status_code == 200
        body = cleared.json()
        assert body["saved"] is True
        assert body["embedding"]["ok"] is True
        assert body["embedding"]["checked"] is False
        assert body["settings"]["embedding_api_key_set"] is False
        assert main_module.private_settings()["embedding_api_key"] == ""
        assert main_module.safe_settings()["embedding_api_key_set"] is False

        # Setting a new key on the same unallowlisted host must still fail host validation.
        rejected = client.put(
            "/api/settings",
            json={
                "embedding_backend": "ollama",
                "embedding_model": "nomic-embed-text",
                "embedding_url": "http://unallowlisted-embed.internal:11434",
                "embedding_api_key": "k-emb-new",
                "clear_embedding_api_key": False,
            },
        )
        assert rejected.status_code == 400


def test_toggle_default_source_is_atomic_and_returns_404_when_absent(database):
    default_source = row("SELECT id, enabled FROM sources WHERE is_default=1")
    assert default_source["enabled"] == 1

    with TestClient(app, headers=authenticated_headers()) as client:
        disabled = client.put("/api/sources/default/toggle")
        assert disabled.status_code == 200
        disabled_payload = disabled.json()
        assert disabled_payload["id"] == default_source["id"]
        assert disabled_payload["enabled"] == 0
        assert disabled_payload["job_id"] is not None
        assert row("SELECT kind FROM jobs WHERE id=?", (disabled_payload["job_id"],)) == {
            "kind": "score",
        }
        assert row("SELECT COUNT(*) count FROM reads WHERE source='demo'")["count"] == 0
        assert row("SELECT enabled FROM sources WHERE id=?", (default_source["id"],))["enabled"] == 0
        assert (
            row(
                "SELECT COUNT(*) count FROM candidates WHERE source_id=? AND status='recommended'",
                (default_source["id"],),
            )["count"]
            == 0
        )

        reenabled = client.put("/api/sources/default/toggle")
        assert reenabled.status_code == 200
        reenabled_payload = reenabled.json()
        assert reenabled_payload["id"] == default_source["id"]
        assert reenabled_payload["enabled"] == 1
        assert reenabled_payload["job_id"] is not None
        assert row("SELECT enabled FROM sources WHERE id=?", (default_source["id"],))["enabled"] == 1

        with transaction() as con:
            con.execute("UPDATE sources SET is_default=0 WHERE is_default=1")

        missing = client.put("/api/sources/default/toggle")
        assert missing.status_code == 404
        assert missing.json()["detail"] == "Default source not found."

    assert row("SELECT COUNT(*) count FROM recommendation_runs")["count"] == 0


def test_nyt_books_key_is_encrypted_and_only_added_to_outgoing_requests(database):
    with TestClient(app, headers=authenticated_headers()) as client:
        assert client.get("/api/settings/nyt").json() == {"api_key_set": False}
        saved = client.put("/api/settings/nyt", json={"api_key": "nyt-test-key"})
        assert saved.json() == {"saved": True, "api_key_set": True}
        assert client.get("/api/settings/nyt").json() == {"api_key_set": True}

    stored = row("SELECT value,secret FROM settings WHERE key='nyt_api_key'")
    assert stored["secret"] == 1
    assert stored["value"].startswith("fernet:")
    assert "nyt-test-key" not in stored["value"]
    outbound = _nyt_request_url(
        "https://api.nytimes.com/svc/books/v3/lists/overview.json?offset=0&api-key=stale"
    )
    assert parse_qs(urlparse(outbound).query) == {
        "offset": ["0"],
        "api-key": ["nyt-test-key"],
    }


def test_upsert_settings_seals_all_registered_keys_and_clears_empty_values(
    database, monkeypatch
):
    import uuid

    expected_keys = frozenset(
        {
            "association_google_books_api_key",
            "association_librarything_api_key",
            "digest_discord_webhook_url",
            "digest_smtp_password",
            "digest_smtp_username",
            "digest_webhook_auth_header",
            "digest_webhook_secret",
            "digest_webhook_url",
            "embedding_api_key",
            "librarr_api_key",
            "llm_rerank_api_key",
            "nyt_api_key",
        }
    )
    assert engine_database.SECRET_SETTING_KEYS == expected_keys
    assert main.private_settings is engine_database.private_settings

    sample_values = {
        key: f"val-{index}-{uuid.uuid4().hex[:8]}"
        for index, key in enumerate(sorted(expected_keys))
    }
    sealed_inputs: list[str] = []
    original_seal = engine_database.seal

    def count_seal(value: str) -> str:
        sealed_inputs.append(value)
        return original_seal(value)

    monkeypatch.setattr(engine_database, "seal", count_seal)
    engine_database.upsert_settings(
        {**sample_values, "source_sync_interval_hours": "12"}
    )

    assert sorted(sealed_inputs) == sorted(sample_values.values())
    plain_row = row(
        "SELECT value,secret FROM settings WHERE key='source_sync_interval_hours'"
    )
    assert plain_row == {"value": "12", "secret": 0}

    decrypted_all = main.private_settings()
    assert decrypted_all["source_sync_interval_hours"] == "12"
    for key, expected_val in sample_values.items():
        stored_row = row("SELECT value,secret FROM settings WHERE key=?", (key,))
        assert stored_row["secret"] == 1
        assert stored_row["value"].startswith("fernet:")
        assert expected_val not in stored_row["value"]
        assert engine_database.private_setting(key) == expected_val
        assert decrypted_all[key] == expected_val

    sealed_inputs.clear()
    engine_database.upsert_settings({key: "" for key in expected_keys})
    engine_database.upsert_setting("nyt_api_key", "")
    assert sealed_inputs == []

    cleared_all = engine_database.private_settings()
    for key in expected_keys:
        cleared_row = row("SELECT value,secret FROM settings WHERE key=?", (key,))
        assert cleared_row == {"value": "", "secret": 1}
        assert engine_database.private_setting(key) == ""
        assert cleared_all[key] == ""


def test_upsert_setting_and_settings_reuse_supplied_connection_atomically(
    database, monkeypatch
):
    import uuid
    from contextlib import contextmanager

    transaction_calls = 0
    original_transaction = engine_database.transaction

    @contextmanager
    def count_transaction():
        nonlocal transaction_calls
        transaction_calls += 1
        with original_transaction() as con:
            yield con

    monkeypatch.setattr(engine_database, "transaction", count_transaction)

    engine_database.upsert_settings({})
    assert transaction_calls == 0

    sample_nyt = f"val-{uuid.uuid4().hex[:8]}"
    with engine_database.transaction() as con:
        engine_database.upsert_setting(
            "source_sync_interval_hours", "6", connection=con
        )
        engine_database.upsert_settings(
            {"librarr_media_type": "ebook", "nyt_api_key": sample_nyt},
            connection=con,
        )
        assert (
            engine_database.private_setting("nyt_api_key", connection=con)
            == sample_nyt
        )
        in_tx = engine_database.private_settings(con)
        assert in_tx["source_sync_interval_hours"] == "6"
        assert in_tx["librarr_media_type"] == "ebook"
        assert in_tx["nyt_api_key"] == sample_nyt

    assert transaction_calls == 1
    assert engine_database.private_setting("source_sync_interval_hours") == "6"

    with pytest.raises(RuntimeError, match="abort outer"):
        with engine_database.transaction() as con:
            engine_database.upsert_setting(
                "source_sync_interval_hours", "99", connection=con
            )
            raise RuntimeError("abort outer")

    assert transaction_calls == 2
    assert engine_database.private_setting("source_sync_interval_hours") == "6"


def test_nyt_import_uses_key_but_keeps_source_metadata_credential_free(database, monkeypatch):
    with transaction() as con:
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES('nyt_api_key',?,1) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value,secret=1",
            (seal("nyt-import-test-key"),),
        )
    requested = []

    async def fake_fetch(url):
        requested.append(url)
        payload = {
            "results": {
                "lists": [
                    {
                        "books": [
                            {
                                "title": "A Book",
                                "author": "A Writer",
                                "description": "A publisher description.",
                                "list_name": "Hardcover Fiction",
                                "amazon_product_url": "https://books.example/a-book",
                            }
                        ]
                    }
                ]
            }
        }
        return json.dumps(payload).encode(), "application/json"

    monkeypatch.setattr("afterword_engine.ingestion.fetch_bytes", fake_fetch)
    url = "https://api.nytimes.com/svc/books/v3/lists/overview.json"
    _, items = asyncio.run(ingestion._fetch_and_parse_source(url))

    assert parse_qs(urlparse(requested[0]).query) == {
        "api-key": ["nyt-import-test-key"]
    }
    assert items[0]["source_url"] == "https://books.example/a-book"
    assert "nyt-import-test-key" not in json.dumps(items)


def test_existing_subject_cleanup_updates_catalog_artifacts(database):
    with transaction() as con:
        cursor = con.execute(
            "INSERT INTO candidates(title,author,genres,normalized_key) VALUES(?,?,?,?)",
            (
                "Tagged Book",
                "A Writer",
                '["Fiction","nyt:paperback_advice=2007-07-28","89.70 Politics"]',
                "tagged book a writer",
            ),
        )

    assert cursor.lastrowid in _normalize_stored_candidate_subject_ids()
    assert json.loads(row("SELECT genres FROM candidates WHERE id=?", (cursor.lastrowid,))["genres"]) == [
        "Fiction",
        "Politics",
    ]


def test_api_tokens_authenticate_public_api_and_can_be_revoked(database):
    with TestClient(app, headers=authenticated_headers()) as client:
        unauthorized = client.get("/api/v1/recommendations")
        assert unauthorized.status_code == 401
        assert unauthorized.headers["www-authenticate"] == "Bearer"
        schema = client.get("/openapi.json").json()
        assert schema["components"]["securitySchemes"]["HTTPBearer"] == {
            "type": "http",
            "scheme": "bearer",
        }
        assert schema["paths"]["/api/v1/recommendations"]["get"]["security"] == [
            {"HTTPBearer": []}
        ]
        cross_origin = client.options(
            "/api/v1/recommendations",
            headers={
                "Origin": "https://untrusted.example",
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "authorization",
            },
        )
        assert cross_origin.headers.get("access-control-allow-origin") != "https://untrusted.example"
        created = client.post("/api/settings/api-tokens", json={"name": "Home Assistant"})
        assert created.status_code == 200
        token = created.json()["token"]
        assert token.startswith("bkw_")

        listed = client.get("/api/settings/api-tokens").json()["tokens"]
        assert listed[0]["name"] == "Home Assistant"
        assert "token" not in listed[0]
        with profiles.auth_connect() as con:
            stored = con.execute("SELECT token_hash FROM api_tokens WHERE id=?", (created.json()["id"],)).fetchone()
        assert stored["token_hash"] != token

        authorized = client.get(
            "/api/v1/recommendations",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert authorized.status_code == 200
        assert len(authorized.json()) == 4
        with profiles.auth_connect() as con:
            last_used = con.execute("SELECT last_used_at FROM api_tokens WHERE id=?", (created.json()["id"],)).fetchone()
        assert last_used["last_used_at"]
        public_overview = client.get(
            "/api/v1/overview",
            headers={"Authorization": f"Bearer {token}"},
        ).json()
        assert "api_tokens" not in public_overview["settings"]
        assert client.get(
            "/api/v1/recommendations",
            headers={"X-API-Key": token},
        ).status_code == 200

        revoked = client.delete(f"/api/settings/api-tokens/{created.json()['id']}")
        assert revoked.status_code == 200
        assert client.get(
            "/api/v1/recommendations",
            headers={"Authorization": f"Bearer {token}"},
        ).status_code == 401


def test_legacy_api_token_hash_is_upgraded_on_first_use(database):
    with TestClient(app, headers=authenticated_headers()) as client:
        created = client.post("/api/settings/api-tokens", json={"name": "Legacy client"})
        token = created.json()["token"]
        token_id = created.json()["id"]
        with profiles.auth_connect() as con:
            con.execute(
                "UPDATE api_tokens SET token_hash=? WHERE id=?",
                (legacy_hash_api_token(token), token_id),
            )

        authorized = client.get(
            "/api/v1/health",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert authorized.status_code == 200
        with profiles.auth_connect() as con:
            stored = con.execute("SELECT token_hash FROM api_tokens WHERE id=?", (token_id,)).fetchone()
        assert stored["token_hash"] == hash_api_token(token)


def test_api_recommendation_status_filter_applies_before_limit(database):
    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE is_default=1 LIMIT 1"
        ).fetchone()[0]
        con.execute(
            "UPDATE candidates SET status='recommended', source_id=?, score=100",
            (source_id,),
        )
        for index in range(101):
            con.execute(
                "INSERT INTO candidates(title,author,status,score,normalized_key,source_id) "
                "VALUES(?,?,?,?,?,?)",
                (
                    f"Recommended {index}",
                    "Author",
                    "recommended",
                    100 - index,
                    f"recommended {index} author",
                    source_id,
                ),
            )
        con.execute(
            "UPDATE candidates SET status='saved' WHERE title='Recommended 100'"
        )

    with TestClient(app, headers=authenticated_headers()) as client:
        token = client.post(
            "/api/settings/api-tokens", json={"name": "Filter test"}
        ).json()["token"]
        response = client.get(
            "/api/v1/recommendations?status=saved&limit=100",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 200
        assert [item["title"] for item in response.json()] == ["Recommended 100"]

def test_api_token_rejects_unbounded_and_wrong_prefix_candidates(database):
    with TestClient(app, headers=authenticated_headers()) as client:
        oversized = client.get(
            "/api/v1/health",
            headers={"Authorization": f"Bearer {'bkw_' + 'x' * 200}"},
        )
        wrong_prefix = client.get(
            "/api/v1/health",
            headers={"Authorization": "Bearer not-a-bookward-token"},
        )

    assert oversized.status_code == 401
    assert wrong_prefix.status_code == 401

def test_invalid_goodreads_rating_rolls_back(database):
    payload = b"Title,Author,My Rating\nValid,Writer,5\nBroken,Writer,not-a-number\n"
    with pytest.raises(ValueError, match="CSV row 3.*Broken.*No books were imported"):
        import_goodreads_csv(payload)
    assert row("SELECT COUNT(*) count FROM reads WHERE source='goodreads_csv'")["count"] == 0

def test_goodreads_only_imports_read_shelf(database):
    payload = b"Title,Author,My Rating,Exclusive Shelf\nFinished,Writer,5,read\nFuture,Writer,5,to-read\n"
    assert import_goodreads_csv(payload) == 1
    assert row("SELECT COUNT(*) count FROM reads WHERE title='Future'")["count"] == 0

def test_disabled_source_is_removed_from_discovery_and_scoring(database):
    with transaction() as con: con.execute("UPDATE sources SET enabled=0 WHERE is_default=1")
    assert recommendation_list() == []
    assert asyncio.run(score_all("local", "hashing-768")) == 0
    assert row("SELECT COUNT(*) count FROM candidates WHERE status='recommended'")["count"] == 0

def test_json_ld_graph_and_urls_are_normalized():
    payload = b'''<script type="application/ld+json">{"@graph":[{"@type":["Thing","Book"],"name":"Safe","author":[{"name":"Writer"}],"image":"javascript:alert(1)","url":"https://user:pass@books.example/safe","datePublished":"2027-03-04T00:00:00Z"}]}</script>'''
    items = parse_book_items(payload, "text/html", "https://books.example/list")
    assert items == [{"title":"Safe","author":"Writer","description":"","cover_url":"","source_url":"https://books.example/list","release_date":"2027-03-04","date_kind":"day","genres":[]}]

def test_cover_urls_are_https_and_source_or_provider_scoped():
    assert safe_cover_url("javascript:alert(1)") == ""
    assert safe_cover_url("http://covers.openlibrary.org/b/id/42-L.jpg") == ""
    assert safe_cover_url("https://covers.openlibrary.org/b/id/42-L.jpg")
    assert safe_cover_url("https://books.example/cover.jpg", "https://books.example/list")
    assert safe_cover_url("https://tracking.example/cover.jpg", "https://books.example/list") == ""
    assert fallback_cover_url("A Book", "An Author").startswith("https://placehold.co/")


def test_cover_and_source_url_helpers_deduplicate_parses_and_preserve_edge_cases(monkeypatch):
    import afterword_engine.covers as covers_module

    # Credentials, uppercase/trailing-dot hosts, subdomains, and fragment stripping
    assert safe_cover_url("https://user:pass@covers.openlibrary.org/b/id/42-L.jpg") == ""
    assert (
        safe_cover_url("https://COVERS.OPENLIBRARY.ORG./b/id/42-L.jpg#preview")
        == "https://covers.openlibrary.org./b/id/42-L.jpg"
    )
    assert (
        safe_cover_url("https://is1-ssl.MZSTATIC.com/image/thumb/cover.jpg#")
        == "https://is1-ssl.mzstatic.com/image/thumb/cover.jpg"
    )
    assert (
        safe_cover_url(
            "https://BOOKS.EXAMPLE./art/cover.jpg#top",
            "https://books.example/list",
        )
        == "https://books.example./art/cover.jpg"
    )

    # Weak covers fall back to placeholder_cover_url
    expected_placeholder = covers_module.placeholder_cover_url("A Book", "An Author")
    assert (
        fallback_cover_url(
            "A Book",
            "An Author",
            "https://covers.openlibrary.org/b/isbn/9780000000000-L.jpg",
            "https://openlibrary.org/works/OL1W",
        )
        == expected_placeholder
    )
    assert (
        fallback_cover_url(
            "A Book",
            "An Author",
            "https://placehold.co/640x960?text=Old",
            "https://books.example/list",
        )
        == expected_placeholder
    )

    # Known CDN cover without '#' parses supplied once and skips source_url + copy_with
    httpx_calls = []
    real_httpx_url = covers_module.httpx.URL

    def counting_httpx_url(value, *args, **kwargs):
        httpx_calls.append(value)
        return real_httpx_url(value, *args, **kwargs)

    monkeypatch.setattr(covers_module.httpx, "URL", counting_httpx_url)
    assert (
        fallback_cover_url(
            "A Book",
            "An Author",
            "https://covers.openlibrary.org/b/id/42-L.jpg",
            "https://books.example/list",
        )
        == "https://covers.openlibrary.org/b/id/42-L.jpg"
    )
    assert httpx_calls == ["https://covers.openlibrary.org/b/id/42-L.jpg"]

    # canonical_book_source_url parses source_url once and promotes Open Library list links when work ID exists
    urlparse_calls = []
    real_urlparse = covers_module.urlparse

    def counting_urlparse(value, *args, **kwargs):
        urlparse_calls.append(value)
        return real_urlparse(value, *args, **kwargs)

    monkeypatch.setattr(covers_module, "urlparse", counting_urlparse)
    assert (
        canonical_book_source_url(
            "A Book",
            "A Writer",
            "https://www.openlibrary.org./people/reader/lists/OL2L",
            item={"quality_work_id": "/works/OL99W", "quality_provider": "openlibrary"},
        )
        == "https://openlibrary.org/works/OL99W"
    )
    assert (
        canonical_book_source_url(
            "A Book",
            "A Writer",
            "https://openlibrary.org/people/reader/lists/OL2L",
            item={"quality_work_id": "", "quality_provider": ""},
        )
        == "https://openlibrary.org/search?title=A+Book&author=A+Writer"
    )
    assert len(urlparse_calls) == 2


def test_tracked_recommendations_defers_url_formatting_until_after_pagination(database, monkeypatch):
    import afterword_engine.covers as covers_module
    import afterword_engine.main as main_module
    from afterword_engine.decision_evidence import load_decision_evidence

    with transaction() as con:
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM candidate_quality")
        source_id = con.execute("SELECT id FROM sources WHERE enabled=1 LIMIT 1").fetchone()["id"]
        special_cases = [
            (
                "Top Promoted List Book",
                "Writer One",
                "https://covers.openlibrary.org/b/id/501-L.jpg",
                "https://openlibrary.org/people/reader/lists/OL10L",
                "recommended",
                99.0,
                "/works/OL501W",
            ),
            (
                "Top Unpromoted List Book",
                "Writer Two",
                "https://covers.openlibrary.org/b/isbn/9780000000002-L.jpg",
                "https://openlibrary.org/people/reader/lists/OL11L",
                "recommended",
                98.0,
                "",
            ),
            (
                "Top Fragment Publisher Book",
                "Writer Three",
                "https://BOOKS.EXAMPLE./covers/three.jpg#hero",
                "https://books.example/list/three",
                "recommended",
                97.0,
                "",
            ),
            (
                "Top ISBN Search Book",
                "Writer Four",
                "https://placehold.co/600x900",
                "https://openlibrary.org/isbn/9780000000004",
                "recommended",
                96.0,
                "",
            ),
        ]
        for idx in range(196):
            special_cases.append(
                (
                    f"Pool Tail Book {idx}",
                    f"Tail Author {idx}",
                    f"https://covers.openlibrary.org/b/id/{1000 + idx}-L.jpg",
                    f"https://openlibrary.org/people/reader/lists/OL{1000 + idx}L",
                    "recommended",
                    round(90.0 - idx * 0.1, 3),
                    "",
                )
            )
        special_cases.extend(
            [
                (
                    "Saved Weak Cover Book",
                    "Saved Author",
                    "https://covers.openlibrary.org/b/isbn/9780000000099-L.jpg",
                    "https://openlibrary.org/isbn/9780000000099",
                    "saved",
                    85.0,
                    "",
                ),
                (
                    "Rejected List Book",
                    "Rejected Author",
                    "https://covers.openlibrary.org/b/id/900-L.jpg#frag",
                    "https://openlibrary.org/people/reader/lists/OL900L",
                    "rejected",
                    40.0,
                    "/works/OL900W",
                ),
            ]
        )
        for title, author, cover_url, source_url, status, score_val, work_id in special_cases:
            cur = con.execute(
                """INSERT INTO candidates(
                    title,author,description,cover_url,source_url,source_id,
                    release_date,date_kind,genres,score,explanation,status,normalized_key
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    title,
                    author,
                    f"Summary for {title}",
                    cover_url,
                    source_url,
                    source_id,
                    "2026-02-01",
                    "day",
                    json.dumps(["Fiction"]),
                    score_val,
                    json.dumps(["Matched"]),
                    status,
                    normalize_key(title, author),
                ),
            )
            con.execute(
                """INSERT OR REPLACE INTO candidate_quality(
                    candidate_id,quality_status,quality_score,audit_version,metadata_version,work_id,provider
                ) VALUES(?,?,?,?,?,?,?)""",
                (
                    cur.lastrowid,
                    "accepted",
                    1.0,
                    "builtin-curated-v1",
                    "catalog-metadata-v1",
                    work_id,
                    "openlibrary" if work_id else "",
                ),
            )
            if status == "rejected":
                con.execute(
                    "INSERT INTO feedback(candidate_id,action) VALUES(?,?)",
                    (cur.lastrowid, "reject"),
                )

    unformatted = recommendation_list(status="recommended", limit=4, format_urls=False)
    assert unformatted[0]["genres"] == ["Fiction"]
    assert unformatted[0]["explanation"] == ["Matched"]
    assert unformatted[0]["source_url"] == "https://openlibrary.org/people/reader/lists/OL10L"

    httpx_calls = 0
    urlparse_calls = 0
    real_httpx_url = covers_module.httpx.URL
    real_covers_urlparse = covers_module.urlparse
    real_main_urlparse = main_module.urlparse

    def count_httpx_url(*args, **kwargs):
        nonlocal httpx_calls
        httpx_calls += 1
        return real_httpx_url(*args, **kwargs)

    def count_covers_urlparse(*args, **kwargs):
        nonlocal urlparse_calls
        urlparse_calls += 1
        return real_covers_urlparse(*args, **kwargs)

    def count_main_urlparse(*args, **kwargs):
        nonlocal urlparse_calls
        urlparse_calls += 1
        return real_main_urlparse(*args, **kwargs)

    monkeypatch.setattr(covers_module.httpx, "URL", count_httpx_url)
    monkeypatch.setattr(covers_module, "urlparse", count_covers_urlparse)
    monkeypatch.setattr(main_module, "urlparse", count_main_urlparse)

    served, run_id = main_module.tracked_recommendations(status="recommended", limit=8, offset=0)
    assert len(served) == 8
    # Only the 8 served recommendations are URL-formatted (8 source URLs; 8 covers + 1 source-host check)
    assert urlparse_calls == 8
    assert httpx_calls == 9

    assert served[0]["cover_url"] == "https://covers.openlibrary.org/b/id/501-L.jpg"
    assert served[0]["source_url"] == "https://openlibrary.org/works/OL501W"
    assert served[1]["cover_url"].startswith("https://placehold.co/")
    assert (
        served[1]["source_url"]
        == "https://openlibrary.org/search?title=Top+Unpromoted+List+Book&author=Writer+Two"
    )
    assert served[2]["cover_url"] == "https://books.example./covers/three.jpg"
    assert served[2]["source_url"] == "https://books.example/list/three"
    assert served[3]["cover_url"].startswith("https://placehold.co/")
    assert (
        served[3]["source_url"]
        == "https://openlibrary.org/search?title=Top+ISBN+Search+Book&author=Writer+Four"
    )

    with main_module.connect() as con:
        evidence = load_decision_evidence(con, run_id)
    assert evidence is not None and evidence["capture_status"] == "complete"
    assert len(evidence["decision"]["pools"]["base"]) == 200
    assert len(evidence["decision"]["pools"]["final"]) == 200
    assert "cover_url" not in evidence["decision"]["pools"]["final"][0]
    assert "source_url" not in evidence["decision"]["pools"]["final"][0]
    assert len(evidence["served_exposures"]) == 8
    exposure_snapshot = json.loads(evidence["served_exposures"][0]["candidate_snapshot_json"])
    assert "cover_url" not in exposure_snapshot
    assert "source_url" not in exposure_snapshot

    # Non-personalized path (can_personalize is False) still formats URLs for the returned slice
    saved_items, _ = main_module.tracked_recommendations(status="saved", limit=8, offset=0)
    assert len(saved_items) == 1
    assert saved_items[0]["cover_url"].startswith("https://placehold.co/")
    assert (
        saved_items[0]["source_url"]
        == "https://openlibrary.org/search?title=Saved+Weak+Cover+Book&author=Saved+Author"
    )

    decisions = recommendation_list(status="decisions", limit=8)
    assert len(decisions) == 1
    assert decisions[0]["cover_url"] == "https://covers.openlibrary.org/b/id/900-L.jpg"
    assert decisions[0]["source_url"] == "https://openlibrary.org/works/OL900W"

    # Overview path (status=None, recommended_limit=4) formats only 4 recommended + 1 saved
    httpx_calls = 0
    urlparse_calls = 0
    overview_slice, _ = main_module.tracked_recommendations(limit=24, recommended_limit=4)
    assert len(overview_slice) == 5
    assert urlparse_calls == 5

    # Paginated discovery slice (offset=24, limit=8) formats only the 8 returned items
    httpx_calls = 0
    urlparse_calls = 0
    paged_slice, paged_run_id, paged_has_more = main_module.tracked_recommendations_page(
        status="recommended", limit=8, offset=24
    )
    assert len(paged_slice) == 8
    assert paged_run_id
    assert paged_has_more is True
    assert urlparse_calls == 8

    # Non-discovery +1 lookahead formats only the returned cap, never the extra lookahead row
    with main.transaction() as con:
        extra_rejected = con.execute(
            """INSERT INTO candidates(
                title,author,description,cover_url,source_url,source_id,
                genres,score,explanation,status,normalized_key,isbn13
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                "Second Rejected Book",
                "Rejected Writer Two",
                "Description",
                "",
                "https://openlibrary.org/people/reader/lists/OL99L",
                source_id,
                '["Fiction"]',
                12.0,
                '["Rejected"]',
                "rejected",
                "second-rejected-book::rejected-writer-two",
                "",
            ),
        )
        con.execute(
            """INSERT OR REPLACE INTO candidate_quality(
                candidate_id,quality_status,quality_score,audit_version,metadata_version,work_id,provider
            ) VALUES(?,?,?,?,?,?,?)""",
            (
                extra_rejected.lastrowid,
                "accepted",
                1.0,
                "builtin-curated-v1",
                "catalog-metadata-v1",
                "/works/OL901W",
                "openlibrary",
            ),
        )
        con.execute(
            "INSERT INTO feedback(candidate_id,action) VALUES(?,?)",
            (extra_rejected.lastrowid, "reject"),
        )
    httpx_calls = 0
    urlparse_calls = 0
    rejected_page, rejected_run_id, rejected_has_more = main_module.tracked_recommendations_page(
        status="decisions", limit=1, offset=0
    )
    assert len(rejected_page) == 1
    assert rejected_run_id == ""
    assert rejected_has_more is True
    assert urlparse_calls == 1

    # Personalization failure fallback still formats URLs for the returned slice
    def broken_personalize(*_args, **_kwargs):
        raise RuntimeError("simulated personalization failure")

    monkeypatch.setattr(main_module, "personalize_recommendations", broken_personalize)
    httpx_calls = 0
    urlparse_calls = 0
    fallback_served, _ = main_module.tracked_recommendations(status="recommended", limit=4, offset=0)
    assert len(fallback_served) == 4
    assert urlparse_calls == 4
    assert fallback_served[0]["source_url"] == "https://openlibrary.org/works/OL501W"
    assert fallback_served[2]["cover_url"] == "https://books.example./covers/three.jpg"


def test_tracked_recommendations_defers_provenance_hydration_until_after_pagination(
    database, monkeypatch
):
    import afterword_engine.main as main_module
    from afterword_engine.decision_evidence import load_decision_evidence

    with transaction() as con:
        con.execute("DELETE FROM reads")
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM candidate_quality")
        con.execute("DELETE FROM metadata_field_provenance")
        source_id = con.execute(
            "SELECT id FROM sources WHERE enabled=1 LIMIT 1"
        ).fetchone()["id"]
        next_work_seq = 5000

        def insert_candidate(
            title: str,
            author: str,
            *,
            genres: list[str],
            status: str,
            score_val: float,
            series_tags: list[str] | None = None,
        ) -> int:
            nonlocal next_work_seq
            next_work_seq += 1
            work_id = f"/works/OL{next_work_seq}W"
            cur = con.execute(
                """INSERT INTO candidates(
                    title,author,description,cover_url,source_url,source_id,
                    release_date,date_kind,genres,score,explanation,status,normalized_key
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    title,
                    author,
                    f"Summary for {title}",
                    f"https://covers.openlibrary.org/b/id/{next_work_seq}-L.jpg",
                    f"https://openlibrary.org{work_id}",
                    source_id,
                    "2026-02-01",
                    "day",
                    json.dumps(genres),
                    score_val,
                    json.dumps(["Matched"]),
                    status,
                    normalize_key(title, author),
                ),
            )
            cid = int(cur.lastrowid)
            con.execute(
                """INSERT OR REPLACE INTO candidate_quality(
                    candidate_id,quality_status,quality_score,audit_version,metadata_version,work_id,provider
                ) VALUES(?,?,?,?,?,?,?)""",
                (
                    cid,
                    "accepted",
                    1.0,
                    "builtin-curated-v1",
                    "catalog-metadata-v1",
                    work_id,
                    "openlibrary",
                ),
            )
            if status == "rejected":
                con.execute(
                    "INSERT INTO feedback(candidate_id,action) VALUES(?,?)",
                    (cid, "reject"),
                )
            if series_tags:
                con.execute(
                    """INSERT INTO metadata_field_provenance(
                        entity_type,entity_id,field,provider,source_payload
                    ) VALUES('candidate',?,'genres','openlibrary',?)""",
                    (cid, json.dumps({"payload": {"series_tags": series_tags}})),
                )
            return cid

        obelisk_id = insert_candidate(
            "The Obelisk Gate",
            "N. K. Jemisin",
            genres=["Science Fiction", "Fantasy"],
            status="recommended",
            score_val=99.0,
            series_tags=["series:The Broken Earth"],
        )
        hell_bent_id = insert_candidate(
            "Hell Bent",
            "Leigh Bardugo",
            genres=["Fantasy", "series:alex_stern", "Dark Academia"],
            status="recommended",
            score_val=98.0,
        )
        expanse_id = insert_candidate(
            "Caliban's War (The Expanse, #2)",
            "James S. A. Corey",
            genres=["Science Fiction"],
            status="recommended",
            score_val=97.0,
        )
        piranesi_id = insert_candidate(
            "Piranesi",
            "Susanna Clarke",
            genres=["Fantasy"],
            status="recommended",
            score_val=96.0,
        )
        tail_ids = [
            insert_candidate(
                f"Pool Tail Book {idx}",
                f"Tail Author {idx}",
                genres=["Literary Fiction"] if idx >= 4 else ["Fantasy"],
                status="recommended",
                score_val=round(90.0 - idx * 0.1, 3),
                series_tags=["series:Tail Saga"] if idx % 10 == 0 else None,
            )
            for idx in range(196)
        ]
        saved_first_id = insert_candidate(
            "Shadow and Bone",
            "Leigh Bardugo",
            genres=["Fantasy", "series:the_grishaverse"],
            status="saved",
            score_val=85.0,
        )
        saved_second_id = insert_candidate(
            "Saved Second Book",
            "Saved Writer Two",
            genres=["Literary Fiction"],
            status="saved",
            score_val=84.0,
            series_tags=["series:Unused Lookahead"],
        )
        rejected_first_id = insert_candidate(
            "First Rejected Book",
            "Rejected Writer One",
            genres=["Literary Fiction"],
            status="rejected",
            score_val=40.0,
            series_tags=["series:Rejected Trilogy"],
        )
        rejected_second_id = insert_candidate(
            "Second Rejected Book",
            "Rejected Writer Two",
            genres=["Literary Fiction"],
            status="rejected",
            score_val=12.0,
            series_tags=["series:Second Rejected Trilogy"],
        )

    # Direct recommendation_list callers keep hydrate_series=True by default
    direct_hydrated = recommendation_list(status="recommended", limit=4, format_urls=False)
    assert [item["series_label"] for item in direct_hydrated] == [
        "The Broken Earth",
        "Alex Stern",
        "The Expanse #2",
        None,
    ]
    assert direct_hydrated[1]["genres"] == ["Fantasy", "Dark Academia"]
    assert all("_raw_genres" not in item for item in direct_hydrated)

    provenance_batches: list[list[int]] = []
    provenance_connections: list[object] = []
    derive_calls: list[str] = []
    real_load_prov = main_module._load_candidate_provenance_series_tags
    real_derive_series = main_module.derive_series_label

    def counting_load_prov(candidate_ids, connection=None):
        provenance_batches.append(sorted(int(cid) for cid in candidate_ids if cid is not None))
        provenance_connections.append(connection)
        return real_load_prov(candidate_ids, connection)

    def counting_derive_series(title, raw_subjects=None):
        derive_calls.append(str(title or ""))
        return real_derive_series(title, raw_subjects)

    monkeypatch.setattr(
        main_module, "_load_candidate_provenance_series_tags", counting_load_prov
    )
    monkeypatch.setattr(main_module, "derive_series_label", counting_derive_series)

    unhydrated = recommendation_list(
        status="recommended", limit=4, format_urls=False, hydrate_series=False
    )
    assert provenance_batches == []
    assert derive_calls == []
    assert all("series_label" not in item for item in unhydrated)
    assert unhydrated[1]["genres"] == ["Fantasy", "Dark Academia"]
    assert unhydrated[1]["_raw_genres"] == ["Fantasy", "series:alex_stern", "Dark Academia"]

    # First Discover page hydrates only the active slate window
    # (limit + MAX_DISPLACEMENT) before v4 series-cap diversification
    # (never re-querying post-slice) and captures those series_label values
    # in decision evidence for deterministic v4 replay.
    served, run_id = main_module.tracked_recommendations(
        status="recommended", limit=8, offset=0
    )
    assert len(served) == 8
    ordered_recommended_ids = [
        obelisk_id,
        hell_bent_id,
        expanse_id,
        piranesi_id,
        *tail_ids,
    ]
    expected_recommended_ids = sorted(ordered_recommended_ids)
    expected_first_window_ids = sorted(
        ordered_recommended_ids[: 8 + main_module.DISCOVERY_SLATE_MAX_DISPLACEMENT]
    )
    assert provenance_batches == [expected_first_window_ids]
    assert len(derive_calls) == len(expected_first_window_ids)
    assert served[0]["series_label"] == "The Broken Earth"
    assert served[1]["series_label"] == "Alex Stern"
    assert served[1]["genres"] == ["Fantasy", "Dark Academia"]
    assert served[2]["series_label"] == "The Expanse #2"
    assert served[3]["series_label"] is None
    assert served[4]["series_label"] == "Tail Saga #0"
    assert all("_raw_genres" not in item for item in served)

    with main_module.connect() as con:
        evidence = load_decision_evidence(con, run_id)
    assert evidence is not None and evidence["capture_status"] == "complete"
    assert len(evidence["decision"]["pools"]["base"]) == 200
    assert all("_raw_genres" not in item for item in evidence["decision"]["pools"]["base"])
    assert evidence["decision"]["policy"]["discovery_slate"]["slate_size"] == 8
    hydrated_base_ids = sorted(
        item["id"]
        for item in evidence["decision"]["pools"]["base"]
        if "series_label" in item
    )
    assert hydrated_base_ids == expected_first_window_ids
    assert evidence["decision"]["pools"]["base"][0]["series_label"] == "The Broken Earth"
    assert all("_raw_genres" not in item for item in evidence["decision"]["pools"]["final"])
    for exposure in evidence["served_exposures"]:
        snap = json.loads(exposure["candidate_snapshot_json"])
        assert "_raw_genres" not in snap
        assert "series_label" in snap

    # Discover scroll page (offset=24, limit=8) hydrates only offset + limit + MAX_DISPLACEMENT
    # before v4 diversification and never re-queries post-slice
    provenance_batches.clear()
    derive_calls.clear()
    paged_slice, paged_run_id, paged_has_more = main_module.tracked_recommendations_page(
        status="recommended", limit=8, offset=24
    )
    assert len(paged_slice) == 8
    assert paged_run_id
    assert paged_has_more is True
    expected_scroll_window_ids = sorted(
        ordered_recommended_ids[: 24 + 8 + main_module.DISCOVERY_SLATE_MAX_DISPLACEMENT]
    )
    assert provenance_batches == [expected_scroll_window_ids]
    assert len(derive_calls) == len(expected_scroll_window_ids)
    assert all("_raw_genres" not in item for item in paged_slice)

    # Unbounded limit=None covers the full recommended pool; limit=0 skips hydration cleanly
    provenance_batches.clear()
    derive_calls.clear()
    unbounded_slice, _ = main_module.tracked_recommendations(
        status="recommended", limit=None, offset=0, track_impressions=False
    )
    assert len(unbounded_slice) == len(expected_recommended_ids)
    assert provenance_batches == [expected_recommended_ids]
    assert len(derive_calls) == len(expected_recommended_ids)

    provenance_batches.clear()
    derive_calls.clear()
    empty_slice, empty_run_id = main_module.tracked_recommendations(
        status="recommended", limit=0, offset=0, track_impressions=False
    )
    assert empty_slice == []
    assert empty_run_id == ""
    assert provenance_batches == []
    assert derive_calls == []

    # Overview payload (view=None) hydrates only recommendation_limit + MAX_DISPLACEMENT
    # before v4 diversification and still defers saved (non-recommended) cards until after pagination
    provenance_batches.clear()
    provenance_connections.clear()
    derive_calls.clear()
    overview = main_module.overview_payload(recommendation_limit=4, decision_limit=1)
    assert len(overview["recommendations"]) == 6  # 4 recommended + 2 saved
    assert len(overview["decisions"]) == 1
    assert overview["decisions"][0]["id"] == rejected_second_id
    assert overview["decisions"][0]["series_label"] == "Second Rejected Trilogy"
    expected_overview_window_ids = sorted(
        ordered_recommended_ids[: 4 + main_module.DISCOVERY_SLATE_MAX_DISPLACEMENT]
    )
    assert provenance_batches == [
        # Only the visible archive card needs its own catalog tags.
        [rejected_second_id],
        expected_overview_window_ids,
        sorted([saved_first_id, saved_second_id]),
    ]
    assert all(con is not None for con in provenance_connections)
    assert len(derive_calls) == len(expected_overview_window_ids) + 3  # 10 recommended + 2 saved + 1 decision card
    assert all("_raw_genres" not in item for item in overview["recommendations"])
    assert all("_raw_genres" not in item for item in overview["decisions"])

    provenance_batches.clear()
    derive_calls.clear()
    discover_overview = main_module.overview_payload(
        view="discover", recommendation_limit=4
    )
    assert len(discover_overview["recommendations"]) == 4
    assert provenance_batches == [expected_overview_window_ids]
    assert len(derive_calls) == len(expected_overview_window_ids)
    assert all("_raw_genres" not in item for item in discover_overview["recommendations"])

    # Genre filter narrows the pool before v4 pre-diversification hydration so only
    # Fantasy items are hydrated and never re-queried post-slice
    provenance_batches.clear()
    derive_calls.clear()
    fantasy_page, _ = main_module.tracked_recommendations(
        status="recommended", genre="Fantasy", limit=2, offset=0
    )
    expected_fantasy_ids = sorted([obelisk_id, hell_bent_id, piranesi_id, *tail_ids[:4]])
    assert [item["id"] for item in fantasy_page] == [obelisk_id, hell_bent_id]
    assert provenance_batches == [expected_fantasy_ids]
    assert len(derive_calls) == len(expected_fantasy_ids)
    assert [item["series_label"] for item in fantasy_page] == [
        "The Broken Earth",
        "Alex Stern",
    ]
    assert all("_raw_genres" not in item for item in fantasy_page)

    # Genre + non-empty search matches genre first, hydrates only Fantasy items,
    # matches provenance series_tags, and never re-queries post-slice (including standalone None)
    provenance_batches.clear()
    derive_calls.clear()
    searched_series, _ = main_module.tracked_recommendations(
        status="recommended", genre="Fantasy", search="Broken Earth", limit=8, offset=0
    )
    assert [item["id"] for item in searched_series] == [obelisk_id]
    assert searched_series[0]["series_label"] == "The Broken Earth"
    expected_fantasy_ids = sorted([obelisk_id, hell_bent_id, piranesi_id, *tail_ids[:4]])
    assert provenance_batches == [expected_fantasy_ids]
    assert len(derive_calls) == len(expected_fantasy_ids)
    assert all("_raw_genres" not in item for item in searched_series)

    provenance_batches.clear()
    derive_calls.clear()
    searched_standalone, _ = main_module.tracked_recommendations(
        status="recommended", genre="Fantasy", search="Piranesi", limit=8, offset=0
    )
    assert [item["id"] for item in searched_standalone] == [piranesi_id]
    assert searched_standalone[0]["series_label"] is None
    # Standalone None is recorded in item["series_label"] so post-slice hydration does not re-query
    assert provenance_batches == [expected_fantasy_ids]
    assert len(derive_calls) == len(expected_fantasy_ids)
    assert all("_raw_genres" not in item for item in searched_standalone)

    # Non-personalized +1 lookahead hydrates only the returned cap, never the lookahead row
    provenance_batches.clear()
    derive_calls.clear()
    saved_page, saved_run_id, saved_has_more = main_module.tracked_recommendations_page(
        status="saved", limit=1, offset=0
    )
    assert len(saved_page) == 1
    assert saved_run_id == ""
    assert saved_has_more is True
    assert saved_page[0]["id"] == saved_first_id
    assert saved_page[0]["series_label"] == "The Grishaverse"
    assert saved_page[0]["genres"] == ["Fantasy"]
    assert provenance_batches == [[saved_first_id]]
    assert len(derive_calls) == 1
    assert "_raw_genres" not in saved_page[0]

    provenance_batches.clear()
    derive_calls.clear()
    decisions_page, decisions_run_id, decisions_has_more = (
        main_module.tracked_recommendations_page(status="decisions", limit=1, offset=0)
    )
    assert len(decisions_page) == 1
    assert decisions_run_id == ""
    assert decisions_has_more is True
    assert decisions_page[0]["id"] == rejected_second_id
    assert rejected_first_id != rejected_second_id
    assert decisions_page[0]["series_label"] == "Second Rejected Trilogy"
    assert provenance_batches == [[rejected_second_id]]
    assert len(derive_calls) == 1
    assert "_raw_genres" not in decisions_page[0]


def test_tracked_recommendations_provenance_hydration_reuses_connection_forwards_kwargs_and_handles_fallbacks(
    database, monkeypatch
):
    import afterword_engine.main as main_module

    with transaction() as con:
        con.execute("DELETE FROM reads")
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM candidate_quality")
        con.execute("DELETE FROM metadata_field_provenance")
        source_id = con.execute(
            "SELECT id FROM sources WHERE enabled=1 LIMIT 1"
        ).fetchone()["id"]
        inserted_ids: list[int] = []
        for idx, (title, author, genres, series_tags) in enumerate(
            [
                (
                    "The Fifth Season",
                    "N. K. Jemisin",
                    ["Fantasy", "Science Fiction"],
                    ["series:The Broken Earth"],
                ),
                (
                    "Ninth House",
                    "Leigh Bardugo",
                    ["Fantasy", "series:alex_stern"],
                    None,
                ),
                ("Standalone One", "Writer Three", ["Literary Fiction"], None),
                ("Standalone Two", "Writer Four", ["Fantasy"], None),
                ("Tail Extra One", "Writer Five", ["Literary Fiction"], ["series:Tail One"]),
                ("Tail Extra Two", "Writer Six", ["Literary Fiction"], ["series:Tail Two"]),
            ]
        ):
            cur = con.execute(
                """INSERT INTO candidates(
                    title,author,description,cover_url,source_url,source_id,
                    genres,score,explanation,status,normalized_key
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    title,
                    author,
                    f"Summary {idx}",
                    f"https://covers.openlibrary.org/b/id/{7000 + idx}-L.jpg",
                    f"https://openlibrary.org/works/OL{7000 + idx}W",
                    source_id,
                    json.dumps(genres),
                    95.0 - idx,
                    json.dumps(["Matched"]),
                    "recommended",
                    normalize_key(title, author),
                ),
            )
            cid = int(cur.lastrowid)
            inserted_ids.append(cid)
            con.execute(
                "INSERT OR REPLACE INTO candidate_quality(candidate_id,quality_status,quality_score) "
                "VALUES(?, 'accepted', 1.0)",
                (cid,),
            )
            if series_tags:
                con.execute(
                    """INSERT INTO metadata_field_provenance(
                        entity_type,entity_id,field,provider,source_payload
                    ) VALUES('candidate',?,'genres','openlibrary',?)""",
                    (cid, json.dumps({"payload": {"series_tags": series_tags}})),
                )

    opened_connections = []
    original_main_connect = main_module.connect
    original_db_connect = engine_database.connect
    seen_prov_calls: list[tuple[list[int], object]] = []
    real_load_prov = main_module._load_candidate_provenance_series_tags

    def tracking_main_connect():
        con = original_main_connect()
        opened_connections.append(con)
        return con

    def tracking_db_connect():
        con = original_db_connect()
        opened_connections.append(con)
        return con

    def tracking_load_prov(candidate_ids, connection=None):
        seen_prov_calls.append(
            (sorted(int(cid) for cid in candidate_ids if cid is not None), connection)
        )
        return real_load_prov(candidate_ids, connection)

    orig_rec_list = main_module.recommendation_list
    seen_hydrate_flags: list[object] = []

    def tracking_recommendation_list(connection=None, **kwargs):
        seen_hydrate_flags.append(kwargs.get("hydrate_series"))
        return orig_rec_list(connection, **kwargs)

    monkeypatch.setattr(main_module, "connect", tracking_main_connect)
    monkeypatch.setattr(engine_database, "connect", tracking_db_connect)
    monkeypatch.setattr(
        main_module, "_load_candidate_provenance_series_tags", tracking_load_prov
    )
    monkeypatch.setattr(
        main_module, "recommendation_list", tracking_recommendation_list
    )

    # 1. Supplied connection is reused for pre-diversification provenance hydration (no extra connect() calls)
    with main_module.connect() as supplied_con:
        opened_connections.clear()
        seen_prov_calls.clear()
        seen_hydrate_flags.clear()
        recs, run_id = main_module.tracked_recommendations(
            connection=supplied_con,
            status="recommended",
            limit=2,
            track_impressions=False,
        )
    assert run_id == ""
    assert len(opened_connections) == 0
    assert seen_hydrate_flags == [False]
    assert seen_prov_calls == [(sorted(inserted_ids), supplied_con)]
    assert [item["series_label"] for item in recs] == [
        "The Broken Earth",
        "Alex Stern",
    ]
    assert all("_raw_genres" not in item for item in recs)

    # 2. Post-LLM connection=None path hydrates recommended items via rows() without holding read_con
    with original_main_connect() as prep_con:
        prepared = main_module._prepare_tracked_recommendations(
            connection=prep_con,
            status="recommended",
            limit=2,
            track=False,
            track_impressions=False,
        )
    seen_prov_calls.clear()
    llm_released_recs, _ = main_module._complete_tracked_recommendations(
        prepared,
        connection=None,
        track=False,
        track_impressions=False,
    )
    assert seen_prov_calls == [(sorted(inserted_ids), None)]
    assert [item["series_label"] for item in llm_released_recs] == [
        "The Broken Earth",
        "Alex Stern",
    ]
    assert all("_raw_genres" not in item for item in llm_released_recs)

    # 3. Post-personalization fallback (both connection=supplied_con and connection=None) + search parity
    def broken_diversify(*_args, **_kwargs):
        raise RuntimeError("simulated post-personalization failure")

    monkeypatch.setattr(main_module, "diversify_discovery_slate", broken_diversify)
    with original_main_connect() as supplied_con:
        seen_prov_calls.clear()
        seen_hydrate_flags.clear()
        fb_recs, _ = main_module.tracked_recommendations(
            connection=supplied_con,
            status="recommended",
            limit=2,
            track_impressions=False,
        )
    assert seen_hydrate_flags == [False, False]
    assert seen_prov_calls == [
        (sorted(inserted_ids), supplied_con),
        (sorted(inserted_ids[:2]), supplied_con),
    ]
    assert [item["series_label"] for item in fb_recs] == [
        "The Broken Earth",
        "Alex Stern",
    ]
    assert all("_raw_genres" not in item for item in fb_recs)

    with original_main_connect() as prep_con:
        prepared_fb_none = main_module._prepare_tracked_recommendations(
            connection=prep_con,
            status="recommended",
            limit=2,
            track=False,
            track_impressions=False,
        )
    seen_prov_calls.clear()
    fb_none_recs, _ = main_module._complete_tracked_recommendations(
        prepared_fb_none,
        connection=None,
        track=False,
        track_impressions=False,
    )
    assert len(seen_prov_calls) == 2
    assert seen_prov_calls[0] == (sorted(inserted_ids), None)
    assert seen_prov_calls[1][0] == sorted(inserted_ids[:2])
    assert seen_prov_calls[1][1] is not None
    assert [item["series_label"] for item in fb_none_recs] == [
        "The Broken Earth",
        "Alex Stern",
    ]
    assert all("_raw_genres" not in item for item in fb_none_recs)

    # 4. Pre-personalization fallback (personalize_recommendations raises) preserves slice deferral & search parity
    def broken_personalize(*_args, **_kwargs):
        raise RuntimeError("simulated personalization failure")

    monkeypatch.setattr(main_module, "personalize_recommendations", broken_personalize)
    seen_prov_calls.clear()
    seen_hydrate_flags.clear()
    pre_fb_slice, _ = main_module.tracked_recommendations(
        status="recommended", limit=2, track_impressions=False
    )
    assert seen_hydrate_flags == [False, False]
    assert len(seen_prov_calls) == 1
    assert seen_prov_calls[0][0] == sorted(inserted_ids[:2])
    assert [item["series_label"] for item in pre_fb_slice] == [
        "The Broken Earth",
        "Alex Stern",
    ]
    assert all("_raw_genres" not in item for item in pre_fb_slice)

    seen_prov_calls.clear()
    pre_fb_search, _ = main_module.tracked_recommendations(
        status="recommended",
        genre="Fantasy",
        search="Broken Earth",
        limit=4,
        track_impressions=False,
    )
    assert [item["id"] for item in pre_fb_search] == [inserted_ids[0]]
    assert pre_fb_search[0]["series_label"] == "The Broken Earth"
    # Only Fantasy items (indices 0, 1, 3) were hydrated before search
    assert len(seen_prov_calls) == 1
    assert seen_prov_calls[0][0] == sorted([inserted_ids[0], inserted_ids[1], inserted_ids[3]])
    assert all("_raw_genres" not in item for item in pre_fb_search)


def test_provenance_series_tags_handles_malformed_json_and_skips_redundant_hydration(
    database, monkeypatch
):
    import afterword_engine.main as main_module

    with transaction() as con:
        con.execute("DELETE FROM metadata_field_provenance")
        # 1. Valid payload without series_tags (filtered out by SQL instr)
        con.execute(
            """INSERT INTO metadata_field_provenance(
                entity_type,entity_id,field,provider,source_payload
            ) VALUES('candidate',101,'genres','openlibrary',?)""",
            (json.dumps({"payload": {"subjects": ["Fantasy"]}}),),
        )
        # 2. Malformed JSON containing "series_tags" (passes SQL instr, safely skipped in Python)
        con.execute(
            """INSERT INTO metadata_field_provenance(
                entity_type,entity_id,field,provider,source_payload
            ) VALUES('candidate',102,'genres','openlibrary',?)""",
            ('{"payload": {"series_tags": ["series:Broken"',),
        )
        # 3. Malformed JSON without "series_tags" (filtered out in SQL)
        con.execute(
            """INSERT INTO metadata_field_provenance(
                entity_type,entity_id,field,provider,source_payload
            ) VALUES('candidate',103,'genres','openlibrary',?)""",
            ("{not valid json",),
        )
        # 4. Valid payload with series_tags alongside a malformed row for the same candidate
        con.execute(
            """INSERT INTO metadata_field_provenance(
                entity_type,entity_id,field,provider,source_payload
            ) VALUES('candidate',104,'genres','openlibrary',?)""",
            ('{"payload": {"series_tags": [truncated',),
        )
        con.execute(
            """INSERT INTO metadata_field_provenance(
                entity_type,entity_id,field,provider,source_payload
            ) VALUES('candidate',104,'genres','google_books',?)""",
            (json.dumps({"payload": {"series_tags": ["series:Wayfarers"]}}),),
        )

    with main_module.connect() as con:
        loaded = main_module._load_candidate_provenance_series_tags(
            [101, 102, 103, 104], connection=con
        )
    assert loaded == {104: ["series:Wayfarers"]}

    # Already-hydrated items pop _raw_genres without parsing genres JSON or calling derive_series_label
    parse_calls: list[object] = []
    derive_args: list[tuple[object, object]] = []
    real_parse = main_module._parse_json_list
    real_derive = main_module.derive_series_label

    def spy_parse(raw):
        parse_calls.append(raw)
        return real_parse(raw)

    def spy_derive(title, raw_subjects=None):
        derive_args.append((title, raw_subjects))
        return real_derive(title, raw_subjects)

    monkeypatch.setattr(main_module, "_parse_json_list", spy_parse)
    monkeypatch.setattr(main_module, "derive_series_label", spy_derive)

    already_hydrated = [
        {
            "id": 101,
            "title": "Standalone",
            "genres": '["Fantasy"]',
            "_raw_genres": ["Fantasy"],
            "series_label": None,
        },
        {
            "id": 104,
            "title": "The Long Way to a Small, Angry Planet",
            "genres": '["Science Fiction"]',
            "_raw_genres": ["Science Fiction"],
            "series_label": "Wayfarers",
        },
    ]
    main_module._hydrate_recommendation_series_labels(already_hydrated)
    assert all("_raw_genres" not in item for item in already_hydrated)
    assert parse_calls == []
    assert derive_args == []

    # Pending items pass None for raw_subjects when prov_tags is empty and genres have no "series"/dict
    pending_items = [
        {"id": 101, "title": "Piranesi", "genres": '["Fantasy", "Mystery"]'},
        {"id": 102, "title": "Hell Bent", "genres": '["Fantasy", "series:alex_stern"]'},
        {"id": 103, "title": "Dict Genre", "genres": [{"name": "series:dict_saga"}]},
        {"id": 104, "title": "A Closed and Common Orbit", "genres": '["Science Fiction"]'},
    ]
    main_module._hydrate_recommendation_series_labels(pending_items)
    assert derive_args[0] == ("Piranesi", None)
    assert derive_args[1] == ("Hell Bent", ["Fantasy", "series:alex_stern"])
    assert derive_args[2] == ("Dict Genre", [{"name": "series:dict_saga"}])
    assert derive_args[3] == ("A Closed and Common Orbit", ["Science Fiction", "series:Wayfarers"])
    assert pending_items[0]["series_label"] is None
    assert pending_items[1]["series_label"] == "Alex Stern"
    assert pending_items[2]["series_label"] == "Dict Saga"
    assert pending_items[3]["series_label"] == "Wayfarers"

@respx.mock
def test_book_metadata_lookup_supplies_summary_and_year():
    route = respx.get(OPEN_LIBRARY_SEARCH).mock(
        return_value=httpx.Response(
            200,
            json={
                "docs": [
                    {
                        "title": "A Book",
                        "author_name": ["An Author"],
                        "cover_i": 12345,
                        "first_publish_year": 1998,
                        "first_sentence": ["A quiet story about becoming brave."],
                        "subject": ["Literary fiction", "Coming of age"],
                    }
                ]
            },
        )
    )
    metadata = asyncio.run(resolve_book_metadata("A Book", "An Author"))
    assert route.called
    assert metadata["description"] == "A quiet story about becoming brave."
    assert metadata["release_date"] == "1998-01-01"
    assert metadata["date_kind"] == "year"
    assert metadata["cover_url"] == "https://covers.openlibrary.org/b/id/12345-L.jpg"


@respx.mock
def test_metadata_enrichment_reuses_duplicate_provider_lookups():
    route = respx.get(OPEN_LIBRARY_SEARCH).mock(
        return_value=httpx.Response(
            200,
            json={
                "docs": [
                    {
                        "title": "A Book",
                        "author_name": ["An Author"],
                        "cover_i": 12345,
                        "first_publish_year": 1998,
                        "first_sentence": ["A quiet story about becoming brave."],
                    }
                ]
            },
        )
    )
    items = [
        {"title": "A Book", "author": "An Author"},
        {"title": "A Book", "author": "An Author"},
    ]

    enriched = asyncio.run(enrich_book_metadata(items))

    assert route.call_count == 1
    assert len(enriched) == 2
    assert all(item["release_date"] == "1998-01-01" for item in enriched)


@pytest.mark.usefixtures("google_books_key")
@respx.mock
def test_metadata_rejects_wrong_author_and_falls_back_to_verified_google_record():
    open_library = respx.get(OPEN_LIBRARY_SEARCH).mock(
        return_value=httpx.Response(
            200,
            json={"docs": [
                {"key": "/works/OLWRONG", "title": "A Book", "author_name": ["B Writer"], "first_sentence": ["Wrong book."]},
                {"key": "/works/OLNOAUTHOR", "title": "A Book", "first_sentence": ["No author evidence."]},
            ]},
        )
    )
    google = respx.get(GOOGLE_BOOKS_SEARCH).mock(
        return_value=httpx.Response(
            200,
            json={
                "items": [
                    {
                        "id": "volume-1",
                        "volumeInfo": {
                            "title": "A Book",
                            "authors": ["An Author"],
                            "description": "A verified description.",
                            "categories": ["Literary fiction", "Mystery"],
                        },
                    }
                ]
            },
        )
    )

    metadata = asyncio.run(resolve_book_metadata("A Book", "An Author"))

    assert open_library.called and google.called
    assert metadata["description"] == "A verified description."
    assert metadata["genres"] == ["Literary fiction", "Mystery"]
    assert metadata["provider"] == "google_books"
    assert metadata["provider_id"] == "volume-1"


@respx.mock
def test_metadata_does_not_use_an_exact_provider_id_with_wrong_author():
    respx.get(OPEN_LIBRARY_SEARCH).mock(
        return_value=httpx.Response(
            200,
            json={"docs": [{"key": "/works/OL1W", "title": "A Book", "author_name": ["B Writer"], "first_sentence": ["Wrong book."], "subject": ["Wrong genre"]}]},
        )
    )
    respx.get(GOOGLE_BOOKS_SEARCH).mock(
        return_value=httpx.Response(
            200,
            json={"items": [{"id": "volume-1", "volumeInfo": {"title": "A Book", "authors": ["An Author"], "description": "Also not the recorded provider."}}]},
        )
    )

    metadata = asyncio.run(
        resolve_book_metadata(
            "A Book",
            "An Author",
            description="Curated description.",
            genres=["Curated genre"],
            expected_provider="openlibrary",
            expected_provider_id="/works/OL1W",
        )
    )

    assert metadata["description"] == "Curated description."
    assert metadata["genres"] == []
    assert metadata["provider"] == ""


@pytest.mark.usefixtures("google_books_key")
@respx.mock
def test_refresh_metadata_preserves_curated_description_and_serializes_genres(database):
    with transaction() as con:
        source_id = con.execute("SELECT id FROM sources WHERE url='builtin://upcoming'").fetchone()[0]
        candidate_id = con.execute(
            """INSERT INTO candidates(title,author,description,cover_url,source_url,source_id,genres,normalized_key)
            VALUES(?,?,?,?,?,?,?,?)""",
            (
                "A Curated Book",
                "An Author",
                "Carefully edited publisher copy.",
                "https://placehold.co/640x960",
                "https://example.com/book",
                source_id,
                '[]',
                "curated-metadata-backfill",
            ),
        ).lastrowid
    respx.get(OPEN_LIBRARY_SEARCH).mock(
        return_value=httpx.Response(
            200,
            json={
                "docs": [
                    {
                        "key": "/works/OLCURATED",
                        "title": "A Curated Book",
                        "author_name": ["An Author"],
                        "cover_i": 42,
                        "first_publish_year": 2001,
                    }
                ]
            },
        )
    )
    respx.get(GOOGLE_BOOKS_SEARCH).mock(
        return_value=httpx.Response(
            200,
            json={
                "items": [
                    {
                        "id": "volume-fallback",
                        "volumeInfo": {
                            "title": "A Curated Book",
                            "authors": ["An Author"],
                            "description": "A provider summary.",
                            "categories": ["Literary fiction", "Family life"],
                        },
                    }
                ]
            },
        )
    )
    with transaction() as con:
        con.execute(
            "UPDATE candidate_quality SET provider='openlibrary',provider_id='/works/OLCURATED',work_id='/works/OLCURATED' WHERE candidate_id=?",
            (candidate_id,),
        )

    changed = asyncio.run(refresh_missing_candidate_metadata())

    candidate = row("SELECT * FROM candidates WHERE id=?", (candidate_id,))
    quality = row("SELECT * FROM candidate_quality WHERE candidate_id=?", (candidate_id,))
    assert changed == 1
    assert candidate["description"] == "Carefully edited publisher copy."
    assert json.loads(candidate["genres"]) == ["Literary fiction", "Family life"]
    assert candidate["cover_url"] == "https://covers.openlibrary.org/b/id/42-L.jpg"
    assert quality["provider"] == "openlibrary"
    assert quality["provider_id"] == "/works/OLCURATED"
    assert quality["work_id"] == "/works/OLCURATED"
    # The legacy metadata provider is the only prior description attribution
    # available to older rows, so adding genres/covers must not replace it.
    assert quality["metadata_provider"] == ""
    assert quality["metadata_provider_id"] == ""
    assert quality["metadata_checked_at"]


def test_metadata_refresh_rotates_through_sparse_candidates(database, monkeypatch):
    with transaction() as con:
        source_id = con.execute("SELECT id FROM sources WHERE url='builtin://upcoming'").fetchone()[0]
        candidate_ids = []
        for candidate_score in range(51):
            candidate_ids.append(
                con.execute(
                    """INSERT INTO candidates(title,author,source_url,source_id,score,normalized_key)
                    VALUES(?,?,?,?,?,?)""",
                    (f"Sparse book {candidate_score}", "A Writer", "https://example.com/book", source_id, candidate_score, f"sparse-{candidate_score}"),
                ).lastrowid
            )

    batches = []

    async def no_match(items):
        batches.append([item["id"] for item in items])
        return items

    monkeypatch.setattr(ingestion, "enrich_book_metadata", no_match)
    assert asyncio.run(refresh_missing_candidate_metadata()) == 0
    assert len(batches[0]) == 50
    remaining = set(candidate_ids) - set(batches[0])
    assert len(remaining) == 1

    assert asyncio.run(refresh_missing_candidate_metadata()) == 0
    assert remaining.issubset(set(batches[1]))

    metadata_checked = rows(
        "SELECT metadata_checked_at FROM candidate_quality WHERE candidate_id IN (%s)" % ",".join("?" for _ in candidate_ids),
        tuple(candidate_ids),
    )
    assert len(metadata_checked) == 51
    assert all(item["metadata_checked_at"] for item in metadata_checked)

def test_existing_seed_isbn_cover_urls_are_migrated(database):
    with transaction() as con:
        con.execute("UPDATE candidates SET cover_url='https://covers.openlibrary.org/b/isbn/9781668056767-L.jpg' WHERE title='The Last Contract of Isako'")
    initialize()
    assert row("SELECT cover_url FROM candidates WHERE title='The Last Contract of Isako'")["cover_url"] == "https://covers.openlibrary.org/b/id/15154431-L.jpg"

def test_service_url_only_allows_explicit_private_host(monkeypatch):
    assert validate_service_url("http://librarr:5050", {"librarr"})
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args, **kwargs: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 5050))])
    with pytest.raises(ValueError, match="Private"):
        validate_service_url("http://other-service:5050", {"librarr"})

@respx.mock
def test_source_fetch_pins_the_validated_address(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args, **kwargs: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))])
    route = respx.get("https://93.184.216.34/list").mock(return_value=httpx.Response(200, text="books", headers={"content-type":"text/plain"}))
    content, _ = asyncio.run(fetch_bytes("https://books.example.test/list"))
    assert content == b"books" and route.called
    assert route.calls[0].request.headers["host"] == "books.example.test"

def test_invalid_embedding_vectors_are_rejected(database):
    class BadEmbedder:
        name, model = "bad", "bad"
        async def embed(self, texts): return [[1.0, float("nan")]] * len(texts)
    with pytest.raises(ValueError, match="invalid"):
        asyncio.run(cached_vectors(BadEmbedder(), "read", [{"id":99,"title":"Bad","author":"Vector"}]))


@pytest.mark.parametrize(
    ("blob", "dimensions"),
    [
        (np.asarray([float("nan"), 0.0, 1.0], dtype=np.float32).tobytes(), 3),
        (b"", 3),
        (b"\x01\x02", 3),
        (np.asarray([0.0, 1.0, 2.0], dtype=np.float32).tobytes(), 2),
    ],
)
def test_corrupt_matching_hash_cache_is_reembedded(database, blob, dimensions):
    import numpy as np

    from afterword_engine.embeddings import content_hash
    from afterword_engine.scoring import document

    class FixedEmbedder:
        name, model = "cache-repair", "fixture-v1"

        def __init__(self):
            self.calls = 0

        async def embed(self, texts):
            self.calls += 1
            return [[0.25, 0.5, 0.75] for _ in texts]

    item = {"id": 987, "title": "Cache repair", "author": "Fixture", "description": "A stable description."}
    digest = content_hash(document(item))
    with transaction() as con:
        con.execute(
            "INSERT INTO embeddings(entity_type,entity_id,backend,model,vector,dimensions,content_hash) VALUES(?,?,?,?,?,?,?)",
            ("candidate", item["id"], "cache-repair", "fixture-v1", blob, dimensions, digest),
        )

    embedder = FixedEmbedder()
    result = asyncio.run(cached_vectors(embedder, "candidate", [item]))
    stored = row(
        "SELECT vector,dimensions,content_hash FROM embeddings WHERE entity_type='candidate' AND entity_id=? AND backend=? AND model=?",
        (item["id"], embedder.name, embedder.model),
    )
    vector = np.frombuffer(stored["vector"], dtype=np.float32)
    assert embedder.calls == 1
    assert result == [[0.25, 0.5, 0.75]]
    assert stored["dimensions"] == 3
    assert stored["content_hash"] == digest
    assert np.isfinite(vector).all()


def test_zero_vector_is_a_valid_cached_embedding(database):
    import numpy as np

    from afterword_engine.embeddings import content_hash
    from afterword_engine.scoring import document

    class UnexpectedEmbedder:
        name, model = "zero-cache", "fixture-v1"

        async def embed(self, texts):
            raise AssertionError("A valid cached zero vector should be reused")

    item = {"id": 988, "title": "Empty text", "author": "", "description": ""}
    digest = content_hash(document(item))
    with transaction() as con:
        con.execute(
            "INSERT INTO embeddings(entity_type,entity_id,backend,model,vector,dimensions,content_hash) VALUES(?,?,?,?,?,?,?)",
            ("candidate", item["id"], "zero-cache", "fixture-v1", np.zeros(3, dtype=np.float32).tobytes(), 3, digest),
        )
    assert asyncio.run(cached_vectors(UnexpectedEmbedder(), "candidate", [item])) == [[0.0, 0.0, 0.0]]


def test_cached_and_new_embedding_dimension_mismatch_fails_before_persist(database):
    import numpy as np

    from afterword_engine.embeddings import content_hash
    from afterword_engine.scoring import document

    class WrongDimensionEmbedder:
        name, model = "dimension-check", "fixture-v1"

        async def embed(self, texts):
            return [[1.0, 0.0] for _ in texts]

    cached_item = {"id": 989, "title": "Valid cached", "author": "Fixture"}
    missing_item = {"id": 990, "title": "New vector", "author": "Fixture"}
    with transaction() as con:
        con.execute(
            "INSERT INTO embeddings(entity_type,entity_id,backend,model,vector,dimensions,content_hash) VALUES(?,?,?,?,?,?,?)",
            ("candidate", cached_item["id"], "dimension-check", "fixture-v1", np.asarray([1.0, 0.0, 0.0], dtype=np.float32).tobytes(), 3, content_hash(document(cached_item))),
        )
    with pytest.raises(ValueError, match="differ from valid cached vectors"):
        asyncio.run(cached_vectors(WrongDimensionEmbedder(), "candidate", [cached_item, missing_item]))
    assert row(
        "SELECT 1 present FROM embeddings WHERE entity_type='candidate' AND entity_id=? AND backend='dimension-check'",
        (missing_item["id"],),
    ) is None


def test_expected_embedding_dimension_rejects_provider_output_before_persist(database):
    class TwoDimEmbedder:
        name, model = "expected-dimension", "fixture-v1"

        async def embed(self, texts):
            return [[1.0, 0.0] for _ in texts]

    item = {"id": 992, "title": "Expected width", "author": "Fixture"}
    with pytest.raises(ValueError, match="provider dimensions differ from expected"):
        asyncio.run(
            cached_vectors(
                TwoDimEmbedder(),
                "candidate",
                [item],
                expected_dimensions=3,
            )
        )
    assert row(
        "SELECT 1 present FROM embeddings WHERE entity_type='candidate' AND entity_id=? AND backend='expected-dimension'",
        (item["id"],),
    ) is None


def test_expected_embedding_dimension_rejects_valid_cached_vector(database):
    import numpy as np

    from afterword_engine.embeddings import content_hash
    from afterword_engine.scoring import document

    class UnexpectedEmbedder:
        name, model = "expected-cached-dimension", "fixture-v1"

        async def embed(self, _texts):
            raise AssertionError("A valid but incompatible cached vector must abstain")

    item = {"id": 993, "title": "Cached width", "author": "Fixture"}
    with transaction() as con:
        con.execute(
            "INSERT INTO embeddings(entity_type,entity_id,backend,model,vector,dimensions,content_hash) VALUES(?,?,?,?,?,?,?)",
            (
                "candidate",
                item["id"],
                "expected-cached-dimension",
                "fixture-v1",
                np.asarray([1.0, 0.0], dtype=np.float32).tobytes(),
                2,
                content_hash(document(item)),
            ),
        )
    with pytest.raises(ValueError, match="Cached embedding dimensions differ from expected"):
        asyncio.run(
            cached_vectors(
                UnexpectedEmbedder(),
                "candidate",
                [item],
                expected_dimensions=3,
            )
        )


def test_float32_overflow_from_finite_provider_values_is_not_persisted(database):
    class OverflowEmbedder:
        name, model = "overflow-check", "fixture-v1"

        async def embed(self, texts):
            return [[1e100, 0.0, 1.0] for _ in texts]

    item = {"id": 991, "title": "Overflow", "author": "Fixture"}
    with pytest.raises(ValueError, match="invalid or inconsistent"):
        asyncio.run(cached_vectors(OverflowEmbedder(), "candidate", [item]))
    assert row(
        "SELECT 1 present FROM embeddings WHERE entity_type='candidate' AND entity_id=? AND backend='overflow-check'",
        (item["id"],),
    ) is None


def test_cached_vectors_persists_completed_batches_incrementally(database):
    class FailOnThirdBatchEmbedder:
        name, model = "incremental-persist", "fixture-v1"

        def __init__(self):
            self.fail_on_call = 3
            self.batch_sizes = []

        async def embed(self, texts):
            self.batch_sizes.append(len(texts))
            if len(self.batch_sizes) == self.fail_on_call:
                raise RuntimeError("transient provider failure on batch 3")
            return [[float(idx + 1), 0.5, 0.25] for idx, _ in enumerate(texts)]

    items = [
        {"id": 1000 + i, "title": f"Book {i}", "author": f"Author {i}"}
        for i in range(130)
    ]
    embedder = FailOnThirdBatchEmbedder()

    with pytest.raises(RuntimeError, match="transient provider failure on batch 3"):
        asyncio.run(cached_vectors(embedder, "candidate", items, persist=True))

    assert embedder.batch_sizes == [64, 64, 2]
    assert (
        row(
            "SELECT COUNT(*) count FROM embeddings "
            "WHERE entity_type='candidate' AND backend='incremental-persist' AND model='fixture-v1'"
        )["count"]
        == 128
    )

    embedder.fail_on_call = None
    embedder.batch_sizes.clear()
    vectors = asyncio.run(cached_vectors(embedder, "candidate", items, persist=True))

    assert embedder.batch_sizes == [2]
    assert len(vectors) == 130
    assert (
        row(
            "SELECT COUNT(*) count FROM embeddings "
            "WHERE entity_type='candidate' AND backend='incremental-persist' AND model='fixture-v1'"
        )["count"]
        == 130
    )


def test_cached_vectors_rejects_mid_run_dimension_change_before_persist(database):
    class MidRunDimensionChangeEmbedder:
        name, model = "mid-run-dim-change", "fixture-v1"

        def __init__(self):
            self.calls = 0

        async def embed(self, texts):
            self.calls += 1
            width = 3 if self.calls == 1 else 2
            return [[1.0] + [0.0] * (width - 1) for _ in texts]

    items = [
        {"id": 2000 + i, "title": f"Width Book {i}", "author": f"Author {i}"}
        for i in range(70)
    ]
    embedder = MidRunDimensionChangeEmbedder()

    with pytest.raises(ValueError, match="differ from valid cached vectors"):
        asyncio.run(cached_vectors(embedder, "candidate", items, persist=True))

    assert embedder.calls == 2
    assert (
        row(
            "SELECT COUNT(*) count FROM embeddings "
            "WHERE entity_type='candidate' AND backend='mid-run-dim-change' AND model='fixture-v1'"
        )["count"]
        == 64
    )
    assert (
        row(
            "SELECT COUNT(*) count FROM embeddings "
            "WHERE entity_type='candidate' AND backend='mid-run-dim-change' AND entity_id>=2064"
        )["count"]
        == 0
    )


def test_score_all_recovers_from_corrupt_matching_hash_cache(database):
    import numpy as np

    from afterword_engine.embeddings import content_hash, get_embedder
    from afterword_engine.scoring import document

    embedder = get_embedder("local", "hashing-768")
    assert asyncio.run(score_all(embedder=embedder)) == 4
    baseline_scores = [float(candidate["score"]) for candidate in rows("SELECT score FROM candidates ORDER BY id")]
    assert len(baseline_scores) == 4
    assert all(np.isfinite(score) for score in baseline_scores)
    item = rows("SELECT id,title,author,description,genres FROM candidates ORDER BY id LIMIT 1")[0]
    digest = content_hash(document(item))
    with transaction() as con:
        con.execute(
            "UPDATE embeddings SET vector=?,dimensions=768,content_hash=? WHERE entity_type='candidate' AND entity_id=? AND backend=? AND model=?",
            (np.asarray([float("nan")] + [0.0] * 767, dtype=np.float32).tobytes(), digest, item["id"], embedder.name, embedder.model),
        )
    assert asyncio.run(score_all(embedder=embedder)) == 4
    repaired = row(
        "SELECT vector,dimensions,content_hash FROM embeddings WHERE entity_type='candidate' AND entity_id=? AND backend=? AND model=?",
        (item["id"], embedder.name, embedder.model),
    )
    scores = [float(candidate["score"]) for candidate in rows("SELECT score FROM candidates ORDER BY id")]
    assert repaired["dimensions"] == 768
    assert repaired["content_hash"] == digest
    assert np.isfinite(np.frombuffer(repaired["vector"], dtype=np.float32)).all()
    assert all(np.isfinite(score) for score in scores)
    assert scores == baseline_scores


def test_score_all_rejects_candidate_provider_dimension_change_before_persist(database):
    import numpy as np

    from afterword_engine.embeddings import content_hash
    from afterword_engine.scoring import document

    class TwoDimEmbedder:
        name, model = "cross-kind-provider", "fixture-v1"

        async def embed(self, texts):
            return [[1.0, 0.0] for _ in texts]

    reads = rows("SELECT * FROM reads WHERE rating BETWEEN 1 AND 5 ORDER BY id")
    assert reads
    with transaction() as con:
        for item in reads:
            con.execute(
                "INSERT INTO embeddings(entity_type,entity_id,backend,model,vector,dimensions,content_hash) VALUES(?,?,?,?,?,?,?)",
                (
                    "read",
                    item["id"],
                    "cross-kind-provider",
                    "fixture-v1",
                    np.asarray([1.0, 0.0, 0.0], dtype=np.float32).tobytes(),
                    3,
                    content_hash(document(item)),
                ),
            )

    with pytest.raises(ValueError, match="provider dimensions differ from expected"):
        asyncio.run(score_all(embedder=TwoDimEmbedder()))
    assert row(
        "SELECT COUNT(*) count FROM embeddings WHERE entity_type='candidate' AND backend='cross-kind-provider'"
    )["count"] == 0


def test_score_all_rejects_cross_kind_valid_cache_dimension_mismatch(database):
    import numpy as np

    from afterword_engine.embeddings import content_hash
    from afterword_engine.scoring import document

    class UnexpectedEmbedder:
        name, model = "cross-kind-cache", "fixture-v1"

        def __init__(self):
            self.calls = 0

        async def embed(self, texts):
            self.calls += 1
            return [[1.0, 0.0, 0.0] for _ in texts]

    reads = rows("SELECT * FROM reads WHERE rating BETWEEN 1 AND 5 ORDER BY id")
    candidates = rows("SELECT * FROM candidates ORDER BY id")
    assert reads and candidates
    with transaction() as con:
        for item in reads:
            con.execute(
                "INSERT INTO embeddings(entity_type,entity_id,backend,model,vector,dimensions,content_hash) VALUES(?,?,?,?,?,?,?)",
                (
                    "read",
                    item["id"],
                    "cross-kind-cache",
                    "fixture-v1",
                    np.asarray([1.0, 0.0, 0.0], dtype=np.float32).tobytes(),
                    3,
                    content_hash(document(item)),
                ),
            )
        for item in candidates:
            con.execute(
                "INSERT INTO embeddings(entity_type,entity_id,backend,model,vector,dimensions,content_hash) VALUES(?,?,?,?,?,?,?)",
                (
                    "candidate",
                    item["id"],
                    "cross-kind-cache",
                    "fixture-v1",
                    np.asarray([1.0, 0.0], dtype=np.float32).tobytes(),
                    2,
                    content_hash(document(item)),
                ),
            )

    embedder = UnexpectedEmbedder()
    with pytest.raises(ValueError, match="Cached embedding dimensions differ from expected"):
        asyncio.run(score_all(embedder=embedder))
    assert embedder.calls == 0


def test_forced_nonpersistent_rebuild_rejects_cross_kind_dimension_change(database, monkeypatch):
    class ChangingDimensionEmbedder:
        name, model = "forced-cross-kind", "fixture-v1"

        def __init__(self):
            self.calls = 0

        async def embed(self, texts):
            self.calls += 1
            width = 3 if self.calls == 1 else 2
            return [[1.0] + [0.0] * (width - 1) for _ in texts]

    embedder = ChangingDimensionEmbedder()
    monkeypatch.setattr(
        "afterword_engine.scoring.get_embedder",
        lambda *_args, **_kwargs: embedder,
    )
    with transaction() as con:
        con.execute(
            "INSERT INTO embeddings(entity_type,entity_id,backend,model,vector,dimensions,content_hash) VALUES(?,?,?,?,?,?,?)",
            (
                "read",
                9999,
                "forced-cross-kind",
                "fixture-v1",
                np.asarray([0.5], dtype=np.float32).tobytes(),
                1,
                "old-cache-entry",
            ),
        )
    with pytest.raises(ValueError, match="provider dimensions differ from expected"):
        asyncio.run(rebuild_all_embeddings("forced-cross-kind", "fixture-v1"))
    assert embedder.calls == 2
    retained = row(
        "SELECT vector,dimensions,content_hash FROM embeddings "
        "WHERE backend='forced-cross-kind' AND entity_id=9999"
    )
    assert retained["vector"] == np.asarray([0.5], dtype=np.float32).tobytes()
    assert retained["dimensions"] == 1
    assert retained["content_hash"] == "old-cache-entry"
    assert row(
        "SELECT COUNT(*) count FROM embeddings WHERE backend='forced-cross-kind'"
    )["count"] == 1


def test_rebuild_all_embeddings_keeps_persist_false_and_preserves_cache_on_batch_failure(
    database, monkeypatch
):
    import numpy as np
    from afterword_engine import scoring as scoring_module

    class FailOnSecondBatchEmbedder:
        name, model = "rebuild-atomic-check", "fixture-v1"

        def __init__(self):
            self.calls = 0

        async def embed(self, texts):
            self.calls += 1
            if self.calls == 2:
                raise RuntimeError("provider failure on batch 2")
            return [[1.0, 0.0, 0.0] for _ in texts]

    with transaction() as con:
        for i in range(70):
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) VALUES(?,?,?,?,?)",
                (f"Rebuild Batch Read {i}", f"Author {i}", 5, "2026-01-01", "test"),
            )
        con.execute(
            "INSERT INTO embeddings(entity_type,entity_id,backend,model,vector,dimensions,content_hash) VALUES(?,?,?,?,?,?,?)",
            (
                "read",
                9998,
                "rebuild-atomic-check",
                "fixture-v1",
                np.asarray([0.25, 0.75], dtype=np.float32).tobytes(),
                2,
                "existing-cache-entry",
            ),
        )

    embedder = FailOnSecondBatchEmbedder()
    monkeypatch.setattr(
        "afterword_engine.scoring.get_embedder",
        lambda *_args, **_kwargs: embedder,
    )
    persist_flags = []
    real_cached_vectors = scoring_module.cached_vectors

    async def spy_cached_vectors(*args, **kwargs):
        persist_flags.append(kwargs.get("persist", True))
        return await real_cached_vectors(*args, **kwargs)

    monkeypatch.setattr(scoring_module, "cached_vectors", spy_cached_vectors)

    with pytest.raises(RuntimeError, match="provider failure on batch 2"):
        asyncio.run(rebuild_all_embeddings("rebuild-atomic-check", "fixture-v1"))

    assert persist_flags == [False]
    assert embedder.calls == 2
    retained = row(
        "SELECT vector,dimensions,content_hash FROM embeddings "
        "WHERE backend='rebuild-atomic-check' AND entity_id=9998"
    )
    assert retained["vector"] == np.asarray([0.25, 0.75], dtype=np.float32).tobytes()
    assert retained["dimensions"] == 2
    assert retained["content_hash"] == "existing-cache-entry"
    assert (
        row(
            "SELECT COUNT(*) count FROM embeddings WHERE backend='rebuild-atomic-check'"
        )["count"]
        == 1
    )


def test_reading_history_score_path_rejects_cross_kind_dimension_change(database, monkeypatch):
    import numpy as np

    from afterword_engine.embeddings import content_hash
    from afterword_engine.main import reading_history_scores
    from afterword_engine.scoring import document

    class TwoDimEmbedder:
        name, model = "history-cross-kind", "fixture-v1"

        async def embed(self, texts):
            return [[1.0, 0.0] for _ in texts]

    reads = rows("SELECT * FROM reads WHERE rating BETWEEN 1 AND 5 ORDER BY id")
    assert reads
    with transaction() as con:
        for item in reads:
            con.execute(
                "INSERT INTO embeddings(entity_type,entity_id,backend,model,vector,dimensions,content_hash) VALUES(?,?,?,?,?,?,?)",
                (
                    "read",
                    item["id"],
                    "history-cross-kind",
                    "fixture-v1",
                    np.asarray([1.0, 0.0, 0.0], dtype=np.float32).tobytes(),
                    3,
                    content_hash(document(item)),
                ),
            )
    monkeypatch.setattr(
        "afterword_engine.main.get_embedder",
        lambda *_args, **_kwargs: TwoDimEmbedder(),
    )
    with pytest.raises(ValueError, match="provider dimensions differ from expected"):
        asyncio.run(reading_history_scores(offset=0, limit=20))
    assert row(
        "SELECT COUNT(*) count FROM embeddings WHERE entity_type='read_candidate' AND backend='history-cross-kind'"
    )["count"] == 0

def test_initialize_is_versioned_and_uses_actual_builtin_source_id(tmp_path):
    settings.db = str(tmp_path / "legacy.db")
    import sqlite3
    with sqlite3.connect(settings.db) as con:
        con.execute("CREATE TABLE sources (id INTEGER PRIMARY KEY, name TEXT NOT NULL, url TEXT NOT NULL UNIQUE, kind TEXT NOT NULL DEFAULT 'web', enabled INTEGER NOT NULL DEFAULT 1, is_default INTEGER NOT NULL DEFAULT 0, weight REAL NOT NULL DEFAULT 1, last_status TEXT, last_scanned_at TEXT, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)")
        con.execute("INSERT INTO sources(id,name,url) VALUES(7,'Existing','https://example.com')")
    initialize()
    assert row("SELECT COUNT(*) count FROM schema_migrations")["count"] == len(MIGRATIONS)
    assert row(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='api_tokens'"
    )["name"] == "api_tokens"
    assert row("SELECT source_id FROM candidates LIMIT 1")["source_id"] != 1


def test_failed_migration_rolls_back_ddl_and_can_be_retried(tmp_path, monkeypatch):
    settings.db = str(tmp_path / "rollback.db")
    initialize(seed_demo=False)
    version = max(item[0] for item in MIGRATIONS) + 1
    monkeypatch.setattr(
        engine_database,
        "MIGRATIONS",
        [*MIGRATIONS, (version, "CREATE TABLE migration_probe(value TEXT); SELECT * FROM missing_migration_table;")],
    )

    with pytest.raises(engine_database.sqlite3.DatabaseError, match=f"Schema migration {version} failed"):
        initialize(seed_demo=False)
    assert row(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='migration_probe'"
    ) is None
    assert row("SELECT 1 FROM schema_migrations WHERE version=?", (version,)) is None

    monkeypatch.setattr(
        engine_database,
        "MIGRATIONS",
        [*MIGRATIONS, (version, "CREATE TABLE migration_probe(value TEXT);")],
    )
    initialize(seed_demo=False)
    assert row(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='migration_probe'"
    ) is not None
    assert row("SELECT 1 FROM schema_migrations WHERE version=?", (version,)) is not None


def test_concurrent_initializers_recheck_migration_versions_under_lock(tmp_path):
    settings.db = str(tmp_path / "concurrent-migrations.db")
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(initialize, seed_demo=False) for _ in range(2)]
        for future in futures:
            future.result(timeout=10)
    assert row("SELECT COUNT(*) count FROM schema_migrations")["count"] == len(MIGRATIONS)


def test_initialize_upgrades_existing_v3_database_to_api_tokens(tmp_path):
    settings.db = str(tmp_path / "v3.db")
    import sqlite3

    with sqlite3.connect(settings.db) as con:
        con.execute(
            "CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
        )
        for version, script in MIGRATIONS[:3]:
            con.executescript(script)
            con.execute("INSERT INTO schema_migrations(version) VALUES(?)", (version,))
        source_id = con.execute(
            "INSERT INTO sources(name,url) VALUES(?,?) RETURNING id",
            ("Existing source", "https://example.com/existing"),
        ).fetchone()[0]
        con.execute(
            "INSERT INTO candidates(title,author,source_id,normalized_key) VALUES(?,?,?,?)",
            ("Existing book", "Existing author", source_id, "existing book existing author"),
        )

    initialize()
    assert row("SELECT COUNT(*) count FROM schema_migrations")["count"] == len(MIGRATIONS)
    _assert_retired_llm_removed()
    assert {item["version"] for item in rows("SELECT version FROM schema_migrations")} >= {6, 9, 12}
    assert row("SELECT name FROM sqlite_master WHERE type='table' AND name='api_tokens'")["name"] == "api_tokens"
    assert row("SELECT title FROM candidates WHERE normalized_key=?", ("existing book existing author",))["title"] == "Existing book"
    existing_quality = row(
        "SELECT metadata_confidence FROM candidate_quality "
        "WHERE candidate_id=(SELECT id FROM candidates WHERE normalized_key=?)",
        ("existing book existing author",),
    )
    assert existing_quality["metadata_confidence"] == 0.5

    with transaction() as con:
        con.execute(
            "INSERT INTO candidates(title,author,source_id,normalized_key) VALUES(?,?,?,?)",
            ("New book", "New author", source_id, "new book new author"),
        )
    new_quality = row(
        "SELECT quality_status,metadata_confidence FROM candidate_quality "
        "WHERE candidate_id=(SELECT id FROM candidates WHERE normalized_key=?)",
        ("new book new author",),
    )
    assert new_quality == {"quality_status": "pending", "metadata_confidence": 0.5}

    initialize()
    assert row("SELECT COUNT(*) count FROM schema_migrations")["count"] == len(MIGRATIONS)
    assert row("SELECT COUNT(*) count FROM candidates WHERE normalized_key=?", ("existing book existing author",))["count"] == 1


def test_initialize_upgrades_v25_database_to_index_goodreads_shelf_title_author(tmp_path, monkeypatch):
    settings.db = str(tmp_path / "v25.db")
    import sqlite3

    with sqlite3.connect(settings.db) as con:
        con.execute(
            "CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
        )
        for version, script in MIGRATIONS:
            if version > 25:
                break
            con.executescript(script)
            con.execute("INSERT INTO schema_migrations(version) VALUES(?)", (version,))
        assert {item[0] for item in con.execute("SELECT version FROM schema_migrations")} == set(range(1, 26))
        assert (
            con.execute(
                "SELECT 1 FROM sqlite_master WHERE type='index' AND name='idx_goodreads_shelf_items_title_author'"
            ).fetchone()
            is None
        )
        pre_upgrade_plan = [
            item[3]
            for item in con.execute(
                "EXPLAIN QUERY PLAN DELETE FROM goodreads_shelf_items WHERE title=? AND author=?",
                ("CSV Promoted", "Author One"),
            )
        ]
        assert any("SCAN goodreads_shelf_items" in detail for detail in pre_upgrade_plan)
        con.executemany(
            "INSERT INTO goodreads_shelf_items(shelf, title, author) VALUES(?, ?, ?)",
            [
                ("to-read", "CSV Promoted", "Author One"),
                ("currently-reading", "CSV Promoted", "Author One"),
                ("to-read", "RSS Promoted", "Author Two"),
                ("currently-reading", "RSS Promoted", "Author Two"),
                ("to-read", "Still Queued", "Author Three"),
            ],
        )

    initialize(seed_demo=False)
    assert row("SELECT COUNT(*) count FROM schema_migrations")["count"] == len(MIGRATIONS)
    assert row("SELECT 1 FROM schema_migrations WHERE version=26") is not None
    post_upgrade_plan = rows(
        "EXPLAIN QUERY PLAN DELETE FROM goodreads_shelf_items WHERE title=? AND author=?",
        ("CSV Promoted", "Author One"),
    )
    assert any(
        "SEARCH goodreads_shelf_items USING INDEX idx_goodreads_shelf_items_title_author"
        in item["detail"]
        for item in post_upgrade_plan
    )

    # Rerunning initialize() remains idempotent with IF NOT EXISTS.
    initialize(seed_demo=False)
    assert row("SELECT COUNT(*) count FROM schema_migrations")["count"] == len(MIGRATIONS)

    csv_count = import_goodreads_csv(
        b"Title,Author,My Rating,Date Read,Date Added,ISBN13\n"
        b"CSV Promoted,Author One,5,2026/03/01,2026/02/01,=\"9780593135204\"\n"
    )
    assert csv_count == 1
    assert (
        row(
            "SELECT COUNT(*) count FROM goodreads_shelf_items WHERE title=? AND author=?",
            ("CSV Promoted", "Author One"),
        )["count"]
        == 0
    )

    async def fetch_bytes(*_args, **_kwargs):
        return b"", "application/rss+xml"

    class Feed:
        entries = [
            {
                "title": "RSS Promoted",
                "author_name": "Author Two",
                "user_rating": "4",
                "user_read_at": "2026/03/02",
                "isbn13": "9781635575637",
            }
        ]

    monkeypatch.setattr(ingestion, "fetch_bytes", fetch_bytes)
    monkeypatch.setattr(ingestion.feedparser, "parse", lambda _content: Feed())
    rss_count = asyncio.run(
        import_goodreads_rss("https://www.goodreads.com/review/list_rss/reader?shelf=read")
    )
    assert rss_count == 1
    remaining = rows("SELECT shelf, title, author FROM goodreads_shelf_items ORDER BY shelf, title")
    assert remaining == [{"shelf": "to-read", "title": "Still Queued", "author": "Author Three"}]


def test_initialize_upgrades_v29_database_to_add_additional_authors(tmp_path):
    from afterword_engine.identity import ReadIdentityIndex, read_metadata_identity_hash

    settings.db = str(tmp_path / "v29.db")
    import sqlite3

    with sqlite3.connect(settings.db) as con:
        con.row_factory = sqlite3.Row
        con.execute(
            "CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
        )
        for version, script in MIGRATIONS:
            if version > 29:
                break
            con.executescript(script)
            con.execute("INSERT INTO schema_migrations(version) VALUES(?)", (version,))
        assert {item[0] for item in con.execute("SELECT version FROM schema_migrations")} == set(range(1, 30))
        assert "additional_authors" not in {
            item["name"] for item in con.execute("PRAGMA table_info(reads)")
        }
        assert "additional_authors" not in {
            item["name"] for item in con.execute("PRAGMA table_info(goodreads_shelf_items)")
        }
        read_id = con.execute(
            "INSERT INTO reads(title,author,rating,read_at,isbn,source,openlibrary_work_id) "
            "VALUES(?,?,?,?,?,?,?) RETURNING id",
            ("Good Omens", "Neil Gaiman", 4.0, "2025-05-01", "9780060853983", "goodreads_csv", "/works/OL262458W"),
        ).fetchone()[0]
        pre_read = dict(con.execute("SELECT * FROM reads WHERE id=?", (read_id,)).fetchone())
        con.execute(
            "INSERT INTO read_metadata(read_id,verified_work_id,identity_provider,"
            "identity_provider_id,identity_hash,description) VALUES(?,?,?,?,?,?)",
            (
                read_id,
                "/works/OL262458W",
                "openlibrary",
                "/works/OL262458W",
                read_metadata_identity_hash(pre_read),
                "Existing cached read metadata.",
            ),
        )
        con.executemany(
            "INSERT INTO goodreads_shelf_items(shelf,title,author,isbn,added_at) VALUES(?,?,?,?,?)",
            [
                ("to-read", "This Is How You Lose the Time War", "Amal El-Mohtar", "9781534431003", "2026-01-10"),
                ("currently-reading", "The Talisman", "Stephen King", "9781982115524", "2026-02-01"),
            ],
        )

    initialize(seed_demo=False)
    assert row("SELECT COUNT(*) count FROM schema_migrations")["count"] == len(MIGRATIONS)
    assert row("SELECT 1 FROM schema_migrations WHERE version=30") is not None

    for table_name in ("reads", "goodreads_shelf_items"):
        col_info = {item["name"]: item for item in rows(f"PRAGMA table_info({table_name})")}
        assert "additional_authors" in col_info
        assert col_info["additional_authors"]["notnull"] == 1
        assert col_info["additional_authors"]["dflt_value"] == "''"

    upgraded_read = row("SELECT * FROM reads WHERE id=?", (read_id,))
    assert upgraded_read["title"] == "Good Omens"
    assert upgraded_read["author"] == "Neil Gaiman"
    assert upgraded_read["additional_authors"] == ""
    assert upgraded_read["openlibrary_work_id"] == "/works/OL262458W"
    assert row("SELECT description FROM read_metadata WHERE read_id=?", (read_id,)) == {
        "description": "Existing cached read metadata."
    }
    assert rows(
        "SELECT shelf,title,author,additional_authors FROM goodreads_shelf_items ORDER BY shelf"
    ) == [
        {
            "shelf": "currently-reading",
            "title": "The Talisman",
            "author": "Stephen King",
            "additional_authors": "",
        },
        {
            "shelf": "to-read",
            "title": "This Is How You Lose the Time War",
            "author": "Amal El-Mohtar",
            "additional_authors": "",
        },
    ]

    # Without a CSV re-import there is no backfill, so title/author matching
    # does not yet match secondary-author-only candidates.
    pre_reimport_index = ReadIdentityIndex.from_reads([
        {"title": upgraded_read["title"], "author": upgraded_read["author"], "additional_authors": upgraded_read["additional_authors"]}
    ])
    assert not pre_reimport_index.matches({"title": "Good Omens", "author": "Terry Pratchett"})

    reimported = import_goodreads_csv(
        b"Title,Author,Additional Authors,My Rating,Date Read,Date Added,Exclusive Shelf,ISBN13\n"
        b"Good Omens,Neil Gaiman,Terry Pratchett,5,2025/05/01,2025/04/01,read,=\"9780060853983\"\n"
    )
    assert reimported == 1
    post_reimport_read = row("SELECT * FROM reads WHERE id=?", (read_id,))
    assert post_reimport_read["additional_authors"] == "Terry Pratchett"
    assert row("SELECT description FROM read_metadata WHERE read_id=?", (read_id,)) == {
        "description": "Existing cached read metadata."
    }
    post_reimport_index = ReadIdentityIndex.from_reads([
        {
            "title": post_reimport_read["title"],
            "author": post_reimport_read["author"],
            "additional_authors": post_reimport_read["additional_authors"],
        }
    ])
    assert post_reimport_index.matches({"title": "Good Omens", "author": "Terry Pratchett"})


def test_initialize_removes_retired_llm_data_from_v11_database(tmp_path):
    settings.db = str(tmp_path / "retired-model.db")
    import sqlite3

    with sqlite3.connect(settings.db) as con:
        con.execute(
            "CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
        )
        for version, script in MIGRATIONS:
            if version > 11:
                break
            con.executescript(script)
            con.execute("INSERT INTO schema_migrations(version) VALUES(?)", (version,))

        assert {item[0] for item in con.execute("SELECT version FROM schema_migrations")} == set(range(1, 12))
        assert con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='llm_connections'"
        ).fetchone()
        connection_id = con.execute(
            "INSERT INTO llm_connections(name,provider_id,model_id,secret) VALUES(?,?,?,?) RETURNING id",
            ("Retired provider", "openai", "legacy-model", "sealed legacy credential"),
        ).fetchone()[0]
        policy_id = con.execute(
            "INSERT INTO llm_policies(name,connection_id) VALUES(?,?) RETURNING id",
            ("Retired shadow policy", connection_id),
        ).fetchone()[0]
        con.execute(
            "INSERT INTO llm_runs(id,policy_id,connection_id,request_hash,candidate_hash,status) VALUES(?,?,?,?,?,?)",
            ("legacy-run", policy_id, connection_id, "request", "candidates", "complete"),
        )
        candidate_id = con.execute(
            "INSERT INTO candidates(title,author,normalized_key) VALUES(?,?,?) RETURNING id",
            ("Legacy candidate", "Legacy author", "legacy candidate legacy author"),
        ).fetchone()[0]
        con.execute(
            "INSERT INTO llm_scores(run_id,candidate_id,rank,score) VALUES(?,?,?,?)",
            ("legacy-run", candidate_id, 1, 0.9),
        )
        con.executemany(
            "INSERT INTO settings(key,value,secret) VALUES(?,?,?)",
            [
                ("llm_shadow_enabled", "1", 0),
                ("llm_provider_key", "sealed legacy credential", 1),
                ("models_catalog_etag", "legacy-catalog", 0),
                ("librarr_url", "http://librarr:5050", 0),
            ],
        )

    initialize()
    _assert_retired_llm_removed()
    assert {item["version"] for item in rows("SELECT version FROM schema_migrations")} == {
        version for version, _ in MIGRATIONS
    }
    assert row("SELECT value FROM settings WHERE key='librarr_url'")["value"] == "http://librarr:5050"


@respx.mock
def test_openai_compatible_normalizes_v1_and_orders_vectors(monkeypatch):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))],
    )
    route = respx.post("https://93.184.216.34/v1/embeddings").mock(return_value=httpx.Response(200, json={"data":[{"index":1,"embedding":[0,1]},{"index":0,"embedding":[1,0]}]}))
    embedder = get_embedder("openai-compatible", "test-model", "https://embeddings.example/v1", "secret")
    assert asyncio.run(embedder.embed(["first","second"])) == [[1,0],[0,1]]
    assert route.called
    assert route.calls[0].request.headers["authorization"] == "Bearer secret"
    assert route.calls[0].request.headers["host"] == "embeddings.example"
    assert route.calls[0].request.extensions["sni_hostname"] == "embeddings.example"

@respx.mock
def test_librarr_import_contract_and_idempotency(database):
    with transaction() as con:
        con.execute("UPDATE candidates SET status='saved' WHERE id=1")
        con.execute("INSERT INTO settings(key,value,secret) VALUES('librarr_url','http://librarr:5050',0)")
        con.execute("INSERT INTO settings(key,value,secret) VALUES('librarr_api_key',?,1)", (seal("test-key"),))
    route = respx.post("http://librarr:5050/api/wishlist").mock(return_value=httpx.Response(200, json={"id":"remote-1"}))
    with TestClient(app, headers=authenticated_headers()) as client:
        first = client.post("/api/recommendations/1/import")
        second = client.post("/api/recommendations/1/import")
    assert first.json()["remote_id"] == "remote-1"
    assert second.json()["duplicate"] is True
    assert route.call_count == 1
    assert route.calls[0].request.headers["x-api-key"] == "test-key"
    assert json.loads(route.calls[0].request.content)["media_type"] == "audiobook"

@respx.mock
def test_librarr_search_and_direct_download_forward_selected_media(database):
    with transaction() as con:
        con.execute("INSERT INTO settings(key,value,secret) VALUES('librarr_url','http://librarr:5050',0)")
        con.execute("INSERT INTO settings(key,value,secret) VALUES('librarr_api_key',?,1)", (seal("test-key"),))
    search_route = respx.get("http://librarr:5050/api/search").mock(return_value=httpx.Response(200, json={"results":[{"title":"A Book","author":"A Writer","id":"book-1"}]}))
    audio_search_route = respx.get("http://librarr:5050/api/search/audiobooks").mock(return_value=httpx.Response(200, json={"items":[{"title":"An Audio Book","author":"A Writer","id":"audio-1"}]}))
    download_route = respx.post("http://librarr:5050/api/download").mock(return_value=httpx.Response(200, json={"id":"download-1"}))
    audio_download_route = respx.post("http://librarr:5050/api/download/audiobook").mock(return_value=httpx.Response(200, json={"id":"audio-download-1"}))
    with TestClient(app, headers=authenticated_headers()) as client:
        found = client.get("/api/librarr/search", params={"q":"A Book","media_type":"ebook"})
        found_audio = client.get("/api/librarr/search", params={"q":"An Audio Book","media_type":"audiobook"})
        added = client.post("/api/librarr/download", json={"media_type":"ebook","result":{"title":"A Book","author":"A Writer","id":"book-1"}})
        added_audio = client.post("/api/librarr/download", json={"media_type":"audiobook","result":{"title":"An Audio Book","author":"A Writer","id":"audio-1"}})
    assert found.status_code == 200 and found.json()["results"][0]["id"] == "book-1"
    assert search_route.calls[0].request.url.params["q"] == "A Book"
    assert search_route.calls[0].request.headers["x-api-key"] == "test-key"
    assert found_audio.status_code == 200 and found_audio.json()["results"][0]["id"] == "audio-1"
    assert audio_search_route.calls[0].request.url.params["q"] == "An Audio Book"
    assert added.status_code == 200 and added.json()["result"]["id"] == "download-1"
    assert json.loads(download_route.calls[0].request.content)["id"] == "book-1"
    assert download_route.calls[0].request.headers["x-api-key"] == "test-key"
    assert added_audio.status_code == 200 and added_audio.json()["result"]["id"] == "audio-download-1"
    assert json.loads(audio_download_route.calls[0].request.content)["id"] == "audio-1"


@respx.mock
def test_librarr_stream_search_forwards_sse_and_preserves_event_frames(database):
    with transaction() as con:
        con.execute("INSERT INTO settings(key,value,secret) VALUES('librarr_url','http://librarr:5050',0)")
        con.execute("INSERT INTO settings(key,value,secret) VALUES('librarr_api_key',?,1)", (seal("test-key"),))
    body = (
        'event: started\ndata: {"search_id":"search-1"}\n\n'
        'event: results\ndata: {"results":[{"id":"book-1","title":"A Book"}]}\n\n'
        'event: complete\ndata: {"status":"complete"}\n\n'
    )
    ebook_route = respx.get("http://librarr:5050/api/search/stream").mock(
        return_value=httpx.Response(
            200,
            text=body,
            headers={"content-type": "text/event-stream; charset=utf-8"},
        )
    )
    audiobook_route = respx.get("http://librarr:5050/api/search/audiobooks/stream").mock(
        return_value=httpx.Response(
            200,
            text=body,
            headers={"content-type": "text/event-stream"},
        )
    )

    with TestClient(app, headers=authenticated_headers()) as client:
        ebook = client.get("/api/librarr/search/stream", params={"q": "A Book", "media_type": "ebook"})
        audiobook = client.get("/api/librarr/search/stream", params={"q": "Audio Book", "media_type": "audiobook"})

    assert ebook.status_code == 200
    assert ebook.headers["content-type"].startswith("text/event-stream")
    assert "no-cache" in ebook.headers["cache-control"]
    assert "no-transform" in ebook.headers["cache-control"]
    assert "private" in ebook.headers["cache-control"]
    assert "no-store" in ebook.headers["cache-control"]
    assert ebook.headers["x-accel-buffering"] == "no"
    assert ebook.text == body
    assert ebook_route.calls[0].request.url.params["q"] == "A Book"
    assert ebook_route.calls[0].request.headers["x-api-key"] == "test-key"
    assert ebook_route.calls[0].request.headers["accept"] == "text/event-stream"
    assert audiobook.status_code == 200 and audiobook.text == body
    assert audiobook_route.calls[0].request.url.params["q"] == "Audio Book"


@respx.mock
def test_librarr_stream_search_signals_unsupported_legacy_service(database):
    with transaction() as con:
        con.execute("INSERT INTO settings(key,value,secret) VALUES('librarr_url','http://librarr:5050',0)")
        con.execute("INSERT INTO settings(key,value,secret) VALUES('librarr_api_key',?,1)", (seal("test-key"),))
    respx.get("http://librarr:5050/api/search/stream").mock(
        return_value=httpx.Response(404, json={"detail": "Not found"})
    )
    with TestClient(app, headers=authenticated_headers()) as client:
        response = client.get("/api/librarr/search/stream", params={"q": "A Book", "media_type": "ebook"})
    assert response.status_code == 501
    assert "does not support streaming" in response.json()["detail"]

def test_librarr_media_type_is_validated(database):
    with TestClient(app, headers=authenticated_headers()) as client:
        response = client.put("/api/settings", json={"embedding_backend":"local","embedding_model":"hashing-768","librarr_media_type":"vinyl"})
    assert response.status_code == 400


def test_digest_settings_are_safe_and_bulk_feedback_is_idempotent(database):
    with TestClient(app, headers=authenticated_headers()) as client:
        saved = client.put(
            "/api/digest/settings",
            json={
                "enabled": True,
                "channels": [],
                "day": 1,
                "time": "09:00",
                "timezone": "UTC",
                "minimum_score": 80,
                "maximum_books": 5,
                "only_new": True,
                "app_url": "https://afterword.example",
            },
        )
        assert saved.status_code == 200
        digest = client.get("/api/digest/settings").json()
        assert digest["enabled"] is True and digest["channels"] == []
        assert "discord_webhook_url" not in digest
        assert client.post("/api/recommendations/bulk-feedback", json={"ids": [1, 2, 99999], "action": "save"}).json()["updated"] == 2
        assert client.post("/api/recommendations/bulk-feedback", json={"ids": [1, 2], "action": "save"}).json()["updated"] == 2


def test_digest_scheduler_window_and_preview(database):
    from datetime import UTC, datetime

    values = {
        "digest_enabled": "1",
        "digest_channels": "discord",
        "digest_day": "1",
        "digest_time": "09:00",
        "digest_timezone": "UTC",
        "digest_minimum_score": "0",
        "digest_maximum_books": "2",
        "digest_only_new": "1",
        "digest_last_period": "",
    }
    monday = datetime(2026, 9, 21, 10, 0, tzinfo=UTC)
    assert digest_is_due(values, monday)
    values["digest_last_period"] = "2026-W39"
    assert not digest_is_due(values, monday)
    preview = digest_preview(values)
    assert preview["count"] == 2
    with transaction() as con:
        con.execute("UPDATE sources SET enabled=0")
    assert digest_preview(values)["count"] == 0


@respx.mock
def test_discord_digest_is_idempotent_and_records_delivery(database, monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args, **kwargs: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("162.159.135.42", 443))])
    route = respx.post("https://162.159.135.42/api/webhooks/123/token").mock(return_value=httpx.Response(204))
    with transaction() as con:
        con.execute("UPDATE candidates SET status='recommended',score=99")
        con.execute("UPDATE settings SET value='1' WHERE key='digest_enabled'")
        con.execute("UPDATE settings SET value='discord' WHERE key='digest_channels'")
        con.execute("UPDATE settings SET value='0' WHERE key='digest_minimum_score'")
        con.execute("UPDATE settings SET value=? WHERE key='digest_discord_webhook_url'", ("https://discord.com/api/webhooks/123/token",))
    config = {
        "digest_enabled": "1",
        "digest_channels": "discord",
        "digest_minimum_score": "0",
        "digest_maximum_books": "2",
        "digest_discord_webhook_url": "https://discord.com/api/webhooks/123/token",
        "digest_app_url": "https://afterword.example",
    }
    first = asyncio.run(send_digest(config))
    assert first["status"] == "sent" and route.call_count == 1
    discord_body = json.loads(route.calls[0].request.content)
    assert "digest=1" in discord_body["content"]
    with TestClient(app, headers=authenticated_headers()) as client:
        review = client.get("/api/digest/review", params={"period": first["period"]})
        assert review.status_code == 200 and review.json()["found"] is True and len(review.json()["ids"]) == 2
    assert row("SELECT COUNT(*) count FROM notification_deliveries WHERE status='sent'")["count"] == 1
    assert row("SELECT COUNT(*) count FROM digest_items")["count"] == 2
    second = asyncio.run(send_digest(config))
    assert second["status"] == "skipped" and route.call_count == 1
    third = asyncio.run(send_digest(config))
    assert third["status"] == "skipped" and route.call_count == 1


def test_digest_review_marks_unknown_period_as_stale(database):
    with TestClient(app, headers=authenticated_headers()) as client:
        response = client.get("/api/digest/review", params={"period": "2026-W52"})
    assert response.status_code == 200
    assert response.json() == {"period": "2026-W52", "ids": [], "found": False}


def test_partial_digest_delivery_retries_only_failed_channel(database, monkeypatch):
    import afterword_engine.digest as digest_module

    calls = {"discord": 0, "email": 0}

    async def discord(_config, _payload):
        calls["discord"] += 1
        return "discord webhook"

    async def email(_config, _subject, _body, _html=None):
        calls["email"] += 1
        if calls["email"] == 1:
            raise RuntimeError("SMTP temporarily unavailable")
        return "reader@example.com"

    monkeypatch.setattr(digest_module, "_send_discord", discord)
    monkeypatch.setattr(digest_module, "_send_email", email)
    config = {
        "digest_enabled": "1",
        "digest_channels": "discord,email",
        "digest_minimum_score": "0",
        "digest_maximum_books": "2",
        "digest_app_url": "https://afterword.example",
        "digest_email_to": "reader@example.com",
        "digest_email_from": "afterword@example.com",
        "digest_smtp_host": "smtp.example.com",
        "digest_smtp_security": "none",
    }
    first = asyncio.run(send_digest(config))
    assert first["status"] == "failed"
    assert calls == {"discord": 1, "email": 1}
    assert row("SELECT value FROM settings WHERE key='digest_last_period'")["value"] == ""
    second = asyncio.run(send_digest(config))
    assert second["status"] == "sent"
    assert calls == {"discord": 1, "email": 2}
    assert row("SELECT COUNT(*) count FROM digest_items")["count"] == 2


def test_discord_webhook_cannot_be_redirected_to_an_arbitrary_host():
    with pytest.raises(ValueError, match="must point to Discord"):
        validate_digest_config(
            {
                "enabled": True,
                "channels": ["discord"],
                "day": 1,
                "time": "09:00",
                "timezone": "UTC",
                "minimum_score": 80,
                "maximum_books": 5,
                "only_new": True,
                "app_url": "https://afterword.example",
                "discord_webhook_url": "https://attacker.example/collect",
            }
        )


def test_digest_can_be_disabled_with_stale_provider_settings():
    from afterword_engine.digest import validate_digest_config

    base = {
        "enabled": False,
        "channels": ["discord", "email"],
        "day": 1,
        "time": "09:00",
        "timezone": "UTC",
        "minimum_score": 80,
        "maximum_books": 5,
        "only_new": True,
        "app_url": "https://afterword.example",
        "discord_webhook_url": "",
        "email_to": "",
        "email_from": "",
        "smtp_host": "",
        "smtp_security": "starttls",
    }
    validate_digest_config(base)

    with pytest.raises(ValueError, match="Discord webhook URL must point to Discord"):
        validate_digest_config({**base, "discord_webhook_url": "https://not-discord.example/webhook"})

    with pytest.raises(ValueError, match="Valid email to is required"):
        validate_digest_config({**base, "email_to": "not-an-email"})


def test_digest_rejects_unknown_channels():
    from afterword_engine.digest import validate_digest_config

    with pytest.raises(ValueError, match="Unsupported digest channel"):
        validate_digest_config(
            {
                "enabled": False,
                "channels": ["pagerduty"],
                "day": 1,
                "time": "09:00",
                "timezone": "UTC",
                "minimum_score": 80,
                "maximum_books": 5,
                "only_new": True,
                "app_url": "https://afterword.example",
                "smtp_security": "starttls",
            }
        )


def test_failed_digest_delivery_has_scheduler_backoff(database):
    from datetime import UTC, datetime
    from afterword_engine.digest import period_key

    now = datetime.now(UTC)
    values = {
        "digest_enabled": "1",
        "digest_channels": "discord",
        "digest_day": str(now.isoweekday()),
        "digest_time": "00:00",
        "digest_timezone": "UTC",
        "digest_last_period": "",
    }
    with transaction() as con:
        con.execute(
            "INSERT INTO notification_deliveries(id,period_key,channel,status,updated_at) VALUES(?,?,?,?,?)",
            ("failed-delivery", period_key(now), "discord", "failed", now.isoformat()),
        )
    assert digest_is_due(values, now) is False


def test_smtp_digest_uses_starttls_and_never_exposes_credentials(database, monkeypatch):
    import afterword_engine.digest as digest_module

    class FakeSMTP:
        instance = None

        def __init__(self, host, port, timeout):
            self.host, self.port, self.timeout = host, port, timeout
            self.started_tls = False
            self.logged_in = None
            self.message = None
            FakeSMTP.instance = self

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def ehlo(self):
            return None

        def starttls(self, context):
            self.started_tls = context is not None

        def login(self, username, password):
            self.logged_in = (username, password)

        def send_message(self, message):
            self.message = message

    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *_a, **_kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 587))],
    )
    monkeypatch.setattr(digest_module.smtplib, "SMTP", FakeSMTP)
    config = {
        "smtp_host": "smtp.example.com",
        "smtp_port": 587,
        "smtp_security": "starttls",
        "smtp_username": "smtp-user",
        "smtp_password": "secret-password",
        "email_from": "afterword@example.com",
        "email_to": "reader@example.com",
    }
    assert asyncio.run(digest_module._send_email(config, "Subject", "Body")) == "reader@example.com"
    assert FakeSMTP.instance.host == "93.184.216.34"
    assert FakeSMTP.instance._host == "smtp.example.com"
    assert FakeSMTP.instance.started_tls is True
    assert FakeSMTP.instance.logged_in == ("smtp-user", "secret-password")
    assert FakeSMTP.instance.message["To"] == "reader@example.com"
    assert FakeSMTP.instance.message.get_content().strip() == "Body"


def test_retry_of_corrupt_delivery_is_recorded_as_a_failure(database):
    from afterword_engine.digest import retry_delivery

    with transaction() as con:
        con.execute(
            "INSERT INTO notification_deliveries(id,period_key,channel,status,payload) VALUES(?,?,?,?,?)",
            ("bad-delivery", "2026-W39", "email", "failed", "not-json"),
        )
    result = asyncio.run(retry_delivery("bad-delivery", {"digest_channels": "email"}))
    assert result["status"] == "failed"
    assert row("SELECT error,attempts FROM notification_deliveries WHERE id='bad-delivery'") == {
        "error": "Stored delivery payload is invalid",
        "attempts": 1,
    }


def _seed_demo_derived_artifacts_for_test():
    """Populate scoring batches, serving snapshots, outcomes, and stale read status from demo reads."""
    from datetime import UTC, datetime, timedelta
    from afterword_engine.learning import attribute_read_outcomes

    past_ts = (datetime.now(UTC) - timedelta(days=2)).isoformat()
    with transaction() as con:
        web_source_id = con.execute(
            "SELECT id FROM sources WHERE is_default=0 AND enabled=1 LIMIT 1"
        ).fetchone()[0]
        piranesi_candidate_id = con.execute(
            "INSERT INTO candidates(title,author,description,genres,source_id,score,status,normalized_key) "
            "VALUES(?,?,?,?,?,80,'recommended',?)",
            (
                "Piranesi",
                "Susanna Clarke",
                "A house of infinite halls and statues flooded by tides.",
                json.dumps(["fantasy"]),
                web_source_id,
                normalize_key("Piranesi", "Susanna Clarke"),
            ),
        ).lastrowid
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',metadata_confidence=0.9 "
            "WHERE candidate_id=?",
            (piranesi_candidate_id,),
        )

    assert asyncio.run(score_all("local", "hashing-768")) >= 4
    served, run_id = tracked_recommendations()
    assert served and run_id

    # Create an exposure for Piranesi preceding the demo read timestamp so
    # attribute_read_outcomes() records a synthetic demo outcome + read event.
    with transaction() as con:
        con.execute(
            "INSERT OR IGNORE INTO recommendation_impressions"
            "(run_id,candidate_id,rank,score,propensity,presented_at,visible_at) "
            "VALUES(?,?,99,80.0,1.0,?,?)",
            (run_id, piranesi_candidate_id, past_ts, past_ts),
        )
        # Simulate the pre-fix mark-read state where a candidate's status became
        # 'read' while its matching reads row remained source='demo'.
        con.execute(
            "UPDATE candidates SET status='read' WHERE id=?",
            (piranesi_candidate_id,),
        )

    attributed = attribute_read_outcomes()
    assert attributed["reads_attributed"] >= 1
    assert row("SELECT COUNT(*) count FROM recommendation_outcomes")["count"] >= 1
    assert row("SELECT COUNT(*) count FROM scoring_batch_reads")["count"] >= 4
    assert row("SELECT COUNT(*) count FROM recommendation_run_evidence")["count"] >= 1
    return piranesi_candidate_id, run_id


def test_disabling_builtin_demo_source_purges_demo_reads_derived_evidence_and_preserves_toggle_off(
    database,
):
    from afterword_engine.database import initialize as init_db

    piranesi_candidate_id, _run_id = _seed_demo_derived_artifacts_for_test()
    with transaction() as con:
        builtin_candidate_id = con.execute(
            "SELECT c.id FROM candidates c JOIN sources s ON s.id=c.source_id "
            "WHERE s.url='builtin://upcoming' ORDER BY c.id LIMIT 1"
        ).fetchone()[0]
        demo_read_id = con.execute(
            "SELECT id FROM reads WHERE source='demo' ORDER BY id LIMIT 1"
        ).fetchone()[0]
        con.execute(
            "UPDATE candidates SET status='read' WHERE id=?",
            (builtin_candidate_id,),
        )
        con.execute(
            "INSERT INTO recommendation_events(event_key,candidate_id,event_type,value,source,metadata) "
            "VALUES(?,?,'read',5.0,'manual_read',?)",
            (
                f"manual-read:{builtin_candidate_id}:{demo_read_id:08d}",
                builtin_candidate_id,
                json.dumps({"read_source": "demo", "time_precision": "timestamp"}),
            ),
        )

    assert row("SELECT COUNT(*) count FROM reads WHERE source='demo'")["count"] == 4
    assert row("SELECT COUNT(*) count FROM embeddings WHERE entity_type='read'")["count"] == 4

    client = TestClient(app, headers=authenticated_headers())
    initial_overview = client.get("/api/overview").json()
    builtin = next(item for item in initial_overview["sources"] if item["is_default"])
    assert builtin["enabled"] == 1

    toggled = client.put(f"/api/sources/{builtin['id']}/toggle")
    assert toggled.status_code == 200
    job_id = toggled.json()["job_id"]
    assert job_id is not None

    assert row("SELECT kind,status FROM jobs WHERE id=?", (job_id,)) == {
        "kind": "score",
        "status": "queued",
    }
    assert row("SELECT COUNT(*) count FROM reads WHERE source='demo'")["count"] == 0
    assert row("SELECT COUNT(*) count FROM embeddings WHERE entity_type='read'")["count"] == 0
    assert row("SELECT COUNT(*) count FROM recommendation_outcomes")["count"] == 0
    assert row("SELECT COUNT(*) count FROM recommendation_events WHERE event_type='read'")["count"] == 0
    assert row("SELECT COUNT(*) count FROM recommendation_evidence_outcomes")["count"] == 0
    assert row("SELECT COUNT(*) count FROM recommendation_evidence_events")["count"] == 0
    assert row("SELECT COUNT(*) count FROM scoring_batches")["count"] == 0
    assert row("SELECT COUNT(*) count FROM scoring_batch_reads")["count"] == 0
    assert row("SELECT COUNT(*) count FROM recommendation_run_evidence")["count"] == 0
    assert row("SELECT COUNT(*) count FROM recommendation_evidence_vectors")["count"] == 0
    expected_exposure_bytes = row(
        "SELECT COALESCE(SUM(160 + length(CAST(candidate_snapshot_json AS BLOB))), 0) bytes "
        "FROM recommendation_evidence_exposures"
    )["bytes"]
    assert (
        row("SELECT used_bytes FROM recommendation_evidence_budget WHERE id=1")["used_bytes"]
        == expected_exposure_bytes
    )
    assert row("SELECT status,score FROM candidates WHERE id=?", (builtin_candidate_id,)) == {
        "status": "new",
        "score": 0.0,
    }
    assert row("SELECT status FROM candidates WHERE id=?", (piranesi_candidate_id,)) == {
        "status": "recommended",
    }
    assert row("SELECT enabled,is_default FROM sources WHERE url='builtin://upcoming'") == {
        "enabled": 0,
        "is_default": 1,
    }

    updated_overview = client.get("/api/overview").json()
    assert "Piranesi" in {item["title"] for item in updated_overview["recommendations"]}

    # Even if both candidates and reads are empty, re-running initialize(seed_demo=True)
    # must respect the user's toggle-off and never re-enable or re-seed demo data.
    with transaction() as con:
        con.execute("DELETE FROM candidates")
    init_db(seed_demo=True)
    assert row("SELECT enabled FROM sources WHERE url='builtin://upcoming'") == {
        "enabled": 0,
    }
    assert row("SELECT COUNT(*) count FROM candidates")["count"] == 0
    assert row("SELECT COUNT(*) count FROM reads")["count"] == 0


def test_goodreads_csv_import_updates_matching_demo_title_and_cleans_derived_artifacts(
    database,
):
    piranesi_id, _run_id = _seed_demo_derived_artifacts_for_test()

    # While synthetic demo reads and status='read' are present, Piranesi is hidden.
    assert "Piranesi" not in {item["title"] for item in recommendation_list()}

    csv_payload = (
        b"Title,Author,My Rating,Date Read,ISBN13,Exclusive Shelf\n"
        b"Sea of Tranquility,Emily St. John Mandel,3,2025/04/01,9780593321447,read\n"
        b"Project Hail Mary,Andy Weir,5,2025/05/01,9780593135204,read\n"
    )
    assert import_goodreads_csv(csv_payload) == 2
    assert row("SELECT COUNT(*) count FROM reads WHERE source='demo'")["count"] == 0
    assert row("SELECT COUNT(*) count FROM recommendation_outcomes")["count"] == 0
    assert row("SELECT COUNT(*) count FROM scoring_batch_reads")["count"] == 0
    assert row("SELECT COUNT(*) count FROM recommendation_run_evidence")["count"] == 0
    assert row(
        "SELECT rating,source,isbn FROM reads WHERE title='Sea of Tranquility'"
    ) == {
        "rating": 3.0,
        "source": "goodreads_csv",
        "isbn": "9780593321447",
    }
    assert row("SELECT COUNT(*) count FROM reads")["count"] == 2
    assert row("SELECT status FROM candidates WHERE id=?", (piranesi_id,)) == {
        "status": "recommended",
    }
    assert "Piranesi" in {item["title"] for item in recommendation_list()}

    asyncio.run(score_all("local", "hashing-768"))
    assert "Piranesi" in {item["title"] for item in recommendation_list()}


def test_goodreads_rss_and_manual_read_replace_demo_source_preserve_already_present_and_reset_candidates(
    database, monkeypatch
):
    async def fake_fetch_bytes(*_args, **_kwargs):
        return b"", "application/rss+xml"

    class Feed:
        entries = [
            {
                "title": "Piranesi",
                "author_name": "Susanna Clarke",
                "user_rating": "4",
                "user_read_at": "2025/03/10",
                "isbn13": "9781635575637",
            },
            {
                "title": "Dune",
                "author_name": "Frank Herbert",
                "user_rating": "5",
                "user_read_at": "2025/03/12",
                "isbn13": "9780441172719",
            },
        ]

    monkeypatch.setattr(ingestion, "fetch_bytes", fake_fetch_bytes)
    monkeypatch.setattr(ingestion.feedparser, "parse", lambda _content: Feed())

    assert asyncio.run(
        import_goodreads_rss("https://www.goodreads.com/review/list_rss/reader?shelf=read")
    ) == 2
    assert row("SELECT COUNT(*) count FROM reads WHERE source='demo'")["count"] == 0
    assert row("SELECT rating,source,isbn FROM reads WHERE title='Piranesi'") == {
        "rating": 4.0,
        "source": "goodreads_rss",
        "isbn": "9781635575637",
    }

    # Re-seed synthetic demo reads to verify Mark Read preserves already_present=True
    # for a matching demo row without inheriting its synthetic rating, purges other
    # demo reads, and resets stale status='read' on other demo-backed candidates.
    with transaction() as con:
        con.execute("DELETE FROM reads")
        con.execute(
            "INSERT INTO reads(title,author,rating,source) VALUES"
            "('Sea of Tranquility','Emily St. John Mandel',5,'demo'),"
            "('The Fifth Season','N. K. Jemisin',5,'demo')"
        )
        web_source_id = con.execute(
            "SELECT id FROM sources WHERE is_default=0 AND enabled=1 LIMIT 1"
        ).fetchone()[0]
        candidate_id = con.execute(
            "INSERT INTO candidates(title,author,source_id,score,status,normalized_key) "
            "VALUES('Sea of Tranquility','Emily St. John Mandel',?,82,'recommended',?)",
            (web_source_id, normalize_key("Sea of Tranquility", "Emily St. John Mandel")),
        ).lastrowid
        fifth_season_candidate_id = con.execute(
            "INSERT INTO candidates(title,author,source_id,score,status,normalized_key) "
            "VALUES('The Fifth Season','N. K. Jemisin',?,85,'read',?)",
            (web_source_id, normalize_key("The Fifth Season", "N. K. Jemisin")),
        ).lastrowid
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted' WHERE candidate_id IN (?,?)",
            (candidate_id, fifth_season_candidate_id),
        )

    client = TestClient(app, headers=authenticated_headers())
    marked = client.post(f"/api/recommendations/{candidate_id}/read", json={})

    assert marked.status_code == 200
    assert marked.json()["already_present"] is True
    assert row("SELECT COUNT(*) count FROM reads WHERE source='demo'")["count"] == 0
    assert row("SELECT rating,source FROM reads WHERE title='Sea of Tranquility'") == {
        "rating": None,
        "source": "manual",
    }
    assert row("SELECT status FROM candidates WHERE id=?", (candidate_id,)) == {
        "status": "read",
    }
    assert row("SELECT status FROM candidates WHERE id=?", (fifth_season_candidate_id,)) == {
        "status": "recommended",
    }


def test_migration_31_purges_stale_demo_reads_derived_rows_and_is_idempotent(
    tmp_path, monkeypatch
):
    from afterword_engine.database import initialize as init_db

    monkeypatch.setattr(settings, "db", str(tmp_path / "upgrade-migration-31.db"))
    init_db(seed_demo=True)
    piranesi_candidate_id, _run_id = _seed_demo_derived_artifacts_for_test()

    with transaction() as con:
        web_source_id = con.execute(
            "SELECT id FROM sources WHERE is_default=0 AND enabled=1 LIMIT 1"
        ).fetchone()[0]
        mandel_candidate_id = con.execute(
            "INSERT INTO candidates(title,author,description,genres,source_id,score,status,normalized_key) "
            "VALUES(?,?,?,?,?,0,'new',?)",
            (
                "The Glass Hotel",
                "Emily St. John Mandel",
                "A financial collapse and disappearance at the edge of the wilderness.",
                json.dumps(["literary fiction"]),
                web_source_id,
                normalize_key("The Glass Hotel", "Emily St. John Mandel"),
            ),
        ).lastrowid
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',metadata_confidence=0.9 "
            "WHERE candidate_id=?",
            (mandel_candidate_id,),
        )
        # Simulate an installation upgraded from before demo-read purging where real
        # reads coexist alongside the 4 seeded demo reads.
        con.execute(
            "INSERT INTO reads(title,author,rating,source) "
            "VALUES('Dune','Frank Herbert',5,'goodreads_csv')"
        )

    asyncio.run(score_all("local", "hashing-768"))
    pre_upgrade_reasons = json.loads(
        row("SELECT explanation FROM candidates WHERE id=?", (mandel_candidate_id,))["explanation"]
    )
    assert "You rated a book by this author highly" in pre_upgrade_reasons
    assert row("SELECT COUNT(*) count FROM recommendation_outcomes")["count"] >= 1
    assert row("SELECT COUNT(*) count FROM scoring_batch_reads")["count"] >= 5

    with transaction() as con:
        con.execute("DELETE FROM jobs")
        con.execute("DELETE FROM schema_migrations WHERE version=31")

    init_db(seed_demo=True)

    assert row("SELECT COUNT(*) count FROM reads WHERE source='demo'")["count"] == 0
    assert row("SELECT COUNT(*) count FROM reads WHERE title='Dune' AND source='goodreads_csv'")["count"] == 1
    assert row("SELECT COUNT(*) count FROM embeddings WHERE entity_type='read'")["count"] == 1
    assert row("SELECT COUNT(*) count FROM recommendation_outcomes")["count"] == 0
    assert row("SELECT COUNT(*) count FROM scoring_batches")["count"] == 0
    assert row("SELECT COUNT(*) count FROM scoring_batch_reads")["count"] == 0
    assert row("SELECT COUNT(*) count FROM recommendation_run_evidence")["count"] == 0
    assert row("SELECT status FROM candidates WHERE id=?", (piranesi_candidate_id,)) == {
        "status": "recommended",
    }
    assert row("SELECT COUNT(*) count FROM jobs WHERE kind='score' AND status='queued'")["count"] == 1

    asyncio.run(score_all("local", "hashing-768"))
    post_upgrade_reasons = json.loads(
        row("SELECT explanation FROM candidates WHERE id=?", (mandel_candidate_id,))["explanation"]
    )
    assert "You rated a book by this author highly" not in post_upgrade_reasons

    # Re-running initialize() and re-applying migration 31 must be idempotent and
    # preserve post-upgrade real scoring batches without queuing duplicate jobs.
    with transaction() as con:
        con.execute("DELETE FROM jobs")
    init_db(seed_demo=True)
    assert row("SELECT COUNT(*) count FROM jobs WHERE kind='score'")["count"] == 0
    assert row("SELECT COUNT(*) count FROM scoring_batches")["count"] == 1

    with transaction() as con:
        con.execute("DELETE FROM schema_migrations WHERE version=31")
    init_db(seed_demo=True)
    assert row("SELECT COUNT(*) count FROM jobs WHERE kind='score'")["count"] == 0
    assert row("SELECT COUNT(*) count FROM reads WHERE title='Dune'")["count"] == 1
    assert row("SELECT COUNT(*) count FROM scoring_batches")["count"] == 1


def test_migration_31_purges_demo_reads_when_builtin_disabled_with_zero_real_reads(
    tmp_path, monkeypatch
):
    from afterword_engine.database import initialize as init_db

    monkeypatch.setattr(
        settings, "db", str(tmp_path / "upgrade-migration-31-disabled-builtin.db")
    )
    init_db(seed_demo=True)
    piranesi_candidate_id, _run_id = _seed_demo_derived_artifacts_for_test()

    with transaction() as con:
        builtin_candidate_id = con.execute(
            "SELECT c.id FROM candidates c JOIN sources s ON s.id=c.source_id "
            "WHERE s.url='builtin://upcoming' ORDER BY c.id LIMIT 1"
        ).fetchone()[0]
        demo_read_id = con.execute(
            "SELECT id FROM reads WHERE source='demo' ORDER BY id LIMIT 1"
        ).fetchone()[0]
        con.execute(
            "UPDATE candidates SET status='read' WHERE id=?",
            (builtin_candidate_id,),
        )
        # Every event-key form a demo read can leave behind must be purged.
        for demo_event_key in (
            f"manual-read:{builtin_candidate_id}:{demo_read_id:08d}",
            f"read:{demo_read_id:08d}:{builtin_candidate_id}",
            f"attribution:read:{demo_read_id:08d}:{builtin_candidate_id}",
        ):
            con.execute(
                "INSERT INTO recommendation_events(event_key,candidate_id,event_type,value,source,metadata) "
                "VALUES(?,?,'read',5.0,'manual_read',?)",
                (
                    demo_event_key,
                    builtin_candidate_id,
                    json.dumps({"read_source": "demo", "time_precision": "timestamp"}),
                ),
            )
        con.execute("UPDATE sources SET enabled=0 WHERE url='builtin://upcoming'")
        con.execute("DELETE FROM jobs")
        con.execute("DELETE FROM schema_migrations WHERE version=31")

    init_db(seed_demo=True)

    assert row("SELECT COUNT(*) count FROM reads")["count"] == 0
    assert row("SELECT COUNT(*) count FROM embeddings WHERE entity_type='read'")["count"] == 0
    assert row("SELECT COUNT(*) count FROM recommendation_outcomes")["count"] == 0
    assert row("SELECT COUNT(*) count FROM recommendation_events WHERE event_type='read'")["count"] == 0
    assert row("SELECT COUNT(*) count FROM scoring_batches")["count"] == 0
    assert row("SELECT COUNT(*) count FROM scoring_batch_reads")["count"] == 0
    assert row("SELECT COUNT(*) count FROM recommendation_run_evidence")["count"] == 0
    assert row("SELECT status,score FROM candidates WHERE id=?", (builtin_candidate_id,)) == {
        "status": "new",
        "score": 0.0,
    }
    assert row("SELECT status FROM candidates WHERE id=?", (piranesi_candidate_id,)) == {
        "status": "recommended",
    }
    assert row("SELECT enabled FROM sources WHERE url='builtin://upcoming'") == {
        "enabled": 0,
    }
    assert row("SELECT COUNT(*) count FROM jobs WHERE kind='score' AND status='queued'")["count"] == 1

    # Re-running migration 31 when already clean is a no-op.
    with transaction() as con:
        con.execute("DELETE FROM jobs")
        con.execute("DELETE FROM schema_migrations WHERE version=31")
    init_db(seed_demo=True)
    assert row("SELECT COUNT(*) count FROM jobs WHERE kind='score'")["count"] == 0
    assert row("SELECT COUNT(*) count FROM reads")["count"] == 0


def test_migration_31_keeps_demo_only_reads_when_builtin_enabled(tmp_path, monkeypatch):
    from afterword_engine.database import initialize as init_db

    monkeypatch.setattr(
        settings, "db", str(tmp_path / "upgrade-migration-31-keep-demo.db")
    )
    init_db(seed_demo=True)
    assert asyncio.run(score_all("local", "hashing-768")) == 4
    served, run_id = tracked_recommendations()
    assert len(served) == 4 and run_id

    with transaction() as con:
        con.execute("DELETE FROM jobs")
        con.execute("DELETE FROM schema_migrations WHERE version=31")

    init_db(seed_demo=True)

    assert row("SELECT enabled FROM sources WHERE url='builtin://upcoming'") == {
        "enabled": 1,
    }
    assert row("SELECT COUNT(*) count FROM reads WHERE source='demo'")["count"] == 4
    assert row("SELECT COUNT(*) count FROM embeddings WHERE entity_type='read'")["count"] == 4
    assert row("SELECT COUNT(*) count FROM scoring_batches")["count"] == 1
    assert row("SELECT COUNT(*) count FROM scoring_batch_reads")["count"] == 4
    assert row("SELECT COUNT(*) count FROM recommendation_run_evidence")["count"] == 1
    assert row("SELECT COUNT(*) count FROM jobs WHERE kind='score'")["count"] == 0


def _seed_shared_run_with_demo_and_real_data():
    """Create a serving run shared by a demo read outcome, a real read outcome, and real feedback."""
    from datetime import UTC, datetime, timedelta
    from afterword_engine.learning import attribute_read_outcomes

    past_ts = (datetime.now(UTC) - timedelta(days=3)).isoformat()
    real_read_ts = (datetime.now(UTC) - timedelta(days=1)).isoformat()

    with transaction() as con:
        web_source_id = con.execute(
            "SELECT id FROM sources WHERE is_default=0 AND enabled=1 LIMIT 1"
        ).fetchone()[0]
        piranesi_candidate_id = con.execute(
            "INSERT INTO candidates(title,author,description,genres,source_id,score,status,normalized_key) "
            "VALUES(?,?,?,?,?,80,'recommended',?)",
            (
                "Piranesi",
                "Susanna Clarke",
                "A house of infinite halls and statues flooded by tides.",
                json.dumps(["fantasy"]),
                web_source_id,
                normalize_key("Piranesi", "Susanna Clarke"),
            ),
        ).lastrowid
        dune_candidate_id = con.execute(
            "INSERT INTO candidates(title,author,description,genres,source_id,score,status,normalized_key) "
            "VALUES(?,?,?,?,?,88,'recommended',?)",
            (
                "Dune",
                "Frank Herbert",
                "Politics and ecology on a desert world.",
                json.dumps(["science fiction"]),
                web_source_id,
                normalize_key("Dune", "Frank Herbert"),
            ),
        ).lastrowid
        jemisin_candidate_id = con.execute(
            "INSERT INTO candidates(title,author,description,genres,source_id,score,status,normalized_key) "
            "VALUES(?,?,?,?,?,85,'read',?)",
            (
                "The Fifth Season",
                "N. K. Jemisin",
                "Orogenes and seismic catastrophe across the Stillness.",
                json.dumps(["fantasy"]),
                web_source_id,
                normalize_key("The Fifth Season", "N. K. Jemisin"),
            ),
        ).lastrowid
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',metadata_confidence=0.9 "
            "WHERE candidate_id IN (?,?,?)",
            (piranesi_candidate_id, dune_candidate_id, jemisin_candidate_id),
        )
        attr_demo_cid = con.execute(
            "INSERT INTO candidates(title,author,description,genres,source_id,score,status,normalized_key) "
            "VALUES(?,?,?,?,?,81,'recommended',?)",
            (
                "Mongrels",
                "Stephen Graham Jones",
                "Coming-of-age werewolf road novel across the American South.",
                json.dumps(["horror"]),
                web_source_id,
                normalize_key("Mongrels", "Stephen Graham Jones"),
            ),
        ).lastrowid
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',metadata_confidence=0.9 "
            "WHERE candidate_id=?",
            (attr_demo_cid,),
        )

    assert asyncio.run(score_all("local", "hashing-768")) >= 6
    served, shared_run_id = tracked_recommendations()
    assert len(served) >= 6 and shared_run_id
    builtin_ids = [
        int(item["id"])
        for item in served
        if int(item["id"])
        not in {
            piranesi_candidate_id,
            dune_candidate_id,
            jemisin_candidate_id,
            attr_demo_cid,
        }
    ]
    feedback_candidate_id, mark_read_candidate_id, stale_prior_cid, manual_demo_cid = (
        builtin_ids[0],
        builtin_ids[1],
        builtin_ids[2],
        builtin_ids[3],
    )

    with transaction() as con:
        for rank_offset, cid in enumerate(
            (
                piranesi_candidate_id,
                dune_candidate_id,
                jemisin_candidate_id,
                mark_read_candidate_id,
                manual_demo_cid,
                attr_demo_cid,
            ),
            start=90,
        ):
            con.execute(
                "INSERT INTO recommendation_impressions"
                "(run_id,candidate_id,rank,score,propensity,presented_at,visible_at) "
                "VALUES(?,?,?,82.0,1.0,?,?) "
                "ON CONFLICT(run_id,candidate_id) DO UPDATE SET presented_at=excluded.presented_at, visible_at=excluded.visible_at",
                (shared_run_id, cid, rank_offset, past_ts, past_ts),
            )
        jemisin_demo_id = int(
            con.execute(
                "SELECT id FROM reads WHERE source='demo' AND title='The Fifth Season'"
            ).fetchone()[0]
        )
        from afterword_engine.learning import record_event_in_connection

        # Seed a prior 2-part read event on stale_prior_cid so attribute_read_outcomes()
        # natively emits a 3-part read:<demo_id>:<jemisin_candidate_id> event and an
        # unlinked retraction revision for the superseded 2-part key.
        record_event_in_connection(
            con,
            event_key=f"read:{jemisin_demo_id:08d}",
            candidate_id=stale_prior_cid,
            event_type="read",
            run_id=shared_run_id,
            value=5.0,
            source="read_import",
            metadata={"read_source": "demo", "time_precision": "timestamp"},
            occurred_at=real_read_ts,
        )
        real_read_id = con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source) "
            "VALUES('Dune','Frank Herbert',5,?,'goodreads_csv')",
            (real_read_ts,),
        ).lastrowid

    profiles.initialize_auth()
    client = TestClient(app, headers=authenticated_headers())
    fb = client.post(
        f"/api/recommendations/{feedback_candidate_id}/feedback",
        json={"action": "save", "run_id": shared_run_id},
    )
    assert fb.status_code == 200
    feedback_decision_id = fb.json()["decision_id"]

    attributed = attribute_read_outcomes()
    assert attributed["reads_attributed"] == 3

    with transaction() as con:
        from afterword_engine.learning import record_event_in_connection

        piranesi_demo_id = int(
            con.execute(
                "SELECT id FROM reads WHERE source='demo' AND title='Piranesi'"
            ).fetchone()[0]
        )
        mandel_demo_id = int(
            con.execute(
                "SELECT id FROM reads WHERE source='demo' AND title='Sea of Tranquility'"
            ).fetchone()[0]
        )
        jones_demo_id = int(
            con.execute(
                "SELECT id FROM reads WHERE source='demo' AND title='The Only Good Indians'"
            ).fetchone()[0]
        )
        demo_manual_key = f"manual-read:{manual_demo_cid}:{mandel_demo_id:08d}"
        demo_attr_key = f"attribution:read:{jones_demo_id:08d}:{attr_demo_cid}"
        record_event_in_connection(
            con,
            event_key=demo_manual_key,
            candidate_id=manual_demo_cid,
            event_type="read",
            run_id=shared_run_id,
            value=5.0,
            source="manual_read",
            metadata={"read_source": "demo", "time_precision": "timestamp"},
            occurred_at=real_read_ts,
            label=1.0,
            label_kind="rating_positive",
            confidence=1.0,
            read_id=mandel_demo_id,
        )
        record_event_in_connection(
            con,
            event_key=demo_attr_key,
            candidate_id=attr_demo_cid,
            event_type="read",
            run_id=shared_run_id,
            value=4.0,
            source="read_import",
            metadata={"read_source": "demo", "time_precision": "timestamp"},
            occurred_at=real_read_ts,
            label=1.0,
            label_kind="rating_positive",
            confidence=1.0,
            read_id=jones_demo_id,
        )

    demo_keys = {
        f"read:{piranesi_demo_id:08d}",
        f"read:{jemisin_demo_id:08d}:{jemisin_candidate_id}",
        demo_manual_key,
        demo_attr_key,
    }
    for table in (
        "recommendation_events",
        "recommendation_evidence_events",
        "recommendation_evidence_outcomes",
    ):
        present = {
            item["event_key"]
            for item in rows(f"SELECT DISTINCT event_key FROM {table}")
        }
        assert demo_keys.issubset(present)
    assert (
        row(
            "SELECT COUNT(*) count FROM recommendation_evidence_events "
            "WHERE event_key=? AND run_id IS NULL",
            (f"read:{jemisin_demo_id:08d}",),
        )["count"]
        == 1
    )
    assert (
        row(
            "SELECT COUNT(*) count FROM recommendation_outcomes o "
            "JOIN recommendation_impressions i ON i.id=o.impression_id "
            "WHERE i.run_id=?",
            (shared_run_id,),
        )["count"]
        == 6
    )
    return {
        "shared_run_id": shared_run_id,
        "piranesi_candidate_id": piranesi_candidate_id,
        "dune_candidate_id": dune_candidate_id,
        "real_read_id": real_read_id,
        "feedback_candidate_id": feedback_candidate_id,
        "feedback_event_key": f"feedback:{feedback_decision_id}",
        "mark_read_candidate_id": mark_read_candidate_id,
        "three_part_demo_cid": jemisin_candidate_id,
    }


def test_runtime_purge_and_migration_31_preserve_real_outcomes_and_feedback_on_shared_run(
    tmp_path, monkeypatch
):
    from afterword_engine.database import initialize as init_db

    # 1. Runtime purge_demo_reads via manual Mark Read on a shared run.
    monkeypatch.setattr(settings, "db", str(tmp_path / "shared-run-runtime.db"))
    init_db(seed_demo=True)
    ctx = _seed_shared_run_with_demo_and_real_data()
    shared_run_id = ctx["shared_run_id"]
    real_event_key = f"read:{ctx['real_read_id']:08d}"
    feedback_event_key = ctx["feedback_event_key"]
    impression_count_before = row(
        "SELECT COUNT(*) count FROM recommendation_impressions WHERE run_id=?",
        (shared_run_id,),
    )["count"]
    exposures_before = {
        int(item["candidate_id"])
        for item in rows(
            "SELECT candidate_id FROM recommendation_evidence_exposures WHERE run_id=?",
            (shared_run_id,),
        )
    }
    demo_tainted_exposures = {
        int(item["candidate_id"])
        for item in rows(
            "SELECT DISTINCT e.candidate_id "
            "FROM recommendation_exposure_explanation_reads e "
            "JOIN reads r ON r.id = e.read_id "
            "WHERE e.run_id=? AND r.source='demo'",
            (shared_run_id,),
        )
    }
    expected_untainted_exposures = exposures_before - demo_tainted_exposures
    assert expected_untainted_exposures

    client = TestClient(app, headers=authenticated_headers())
    marked = client.post(
        f"/api/recommendations/{ctx['mark_read_candidate_id']}/read",
        json={"rating": 4},
    )
    assert marked.status_code == 200
    manual_read_id = marked.json()["read_id"]
    manual_event_key = f"manual-read:{ctx['mark_read_candidate_id']}:{manual_read_id:08d}"

    assert row("SELECT COUNT(*) count FROM reads WHERE source='demo'")["count"] == 0
    assert row("SELECT status FROM candidates WHERE id=?", (ctx["three_part_demo_cid"],)) == {
        "status": "recommended",
    }
    assert row("SELECT 1 ok FROM recommendation_runs WHERE id=?", (shared_run_id,)) == {"ok": 1}
    assert (
        row(
            "SELECT COUNT(*) count FROM recommendation_impressions WHERE run_id=?",
            (shared_run_id,),
        )["count"]
        == impression_count_before
    )
    assert {
        int(item["candidate_id"])
        for item in rows(
            "SELECT candidate_id FROM recommendation_evidence_exposures WHERE run_id=?",
            (shared_run_id,),
        )
    } == expected_untainted_exposures
    # Demo outcome and event are gone, while real read outcome, explicit feedback outcome,
    # and the newly recorded manual read outcome on the shared run all remain intact.
    remaining_events = rows(
        "SELECT event_key, run_id, event_type FROM recommendation_events ORDER BY event_key"
    )
    assert {item["event_key"] for item in remaining_events} == {
        feedback_event_key,
        manual_event_key,
        real_event_key,
    }
    assert all(item["run_id"] == shared_run_id for item in remaining_events)
    remaining_outcomes = rows(
        "SELECT o.read_id, o.label_kind, e.event_key "
        "FROM recommendation_outcomes o "
        "JOIN recommendation_events e ON e.id=o.event_id "
        "ORDER BY e.event_key"
    )
    assert remaining_outcomes == [
        {
            "read_id": None,
            "label_kind": "explicit_feedback",
            "event_key": feedback_event_key,
        },
        {
            "read_id": manual_read_id,
            "label_kind": "rating_positive",
            "event_key": manual_event_key,
        },
        {
            "read_id": ctx["real_read_id"],
            "label_kind": "rating_positive",
            "event_key": real_event_key,
        },
    ]
    assert {
        item["event_key"]
        for item in rows(
            "SELECT event_key FROM recommendation_evidence_outcomes WHERE run_id=?",
            (shared_run_id,),
        )
    } == {feedback_event_key, manual_event_key, real_event_key}
    assert {
        item["event_key"]
        for item in rows("SELECT event_key FROM recommendation_evidence_events")
    } == {feedback_event_key, manual_event_key, real_event_key}

    # 2. Migration 31 on a shared run with demo outcome + real outcome + real feedback.
    monkeypatch.setattr(settings, "db", str(tmp_path / "shared-run-migration-31.db"))
    init_db(seed_demo=True)
    mctx = _seed_shared_run_with_demo_and_real_data()
    mrun_id = mctx["shared_run_id"]
    m_real_event_key = f"read:{mctx['real_read_id']:08d}"
    m_feedback_event_key = mctx["feedback_event_key"]
    m_impressions_before = row(
        "SELECT COUNT(*) count FROM recommendation_impressions WHERE run_id=?",
        (mrun_id,),
    )["count"]
    m_exposures_before = row(
        "SELECT COUNT(*) count FROM recommendation_evidence_exposures WHERE run_id=?",
        (mrun_id,),
    )["count"]

    with transaction() as con:
        con.execute("DELETE FROM jobs")
        con.execute("DELETE FROM schema_migrations WHERE version=31")

    init_db(seed_demo=True)

    assert row("SELECT COUNT(*) count FROM reads WHERE source='demo'")["count"] == 0
    assert row("SELECT COUNT(*) count FROM reads WHERE id=?", (mctx["real_read_id"],))["count"] == 1
    assert row("SELECT status FROM candidates WHERE id=?", (mctx["three_part_demo_cid"],)) == {
        "status": "recommended",
    }
    assert row("SELECT 1 ok FROM recommendation_runs WHERE id=?", (mrun_id,)) == {"ok": 1}
    assert (
        row(
            "SELECT COUNT(*) count FROM recommendation_impressions WHERE run_id=?",
            (mrun_id,),
        )["count"]
        == m_impressions_before
    )
    assert (
        row(
            "SELECT COUNT(*) count FROM recommendation_evidence_exposures WHERE run_id=?",
            (mrun_id,),
        )["count"]
        == m_exposures_before
    )
    assert rows(
        "SELECT event_key, run_id FROM recommendation_events ORDER BY event_key"
    ) == [
        {"event_key": m_feedback_event_key, "run_id": mrun_id},
        {"event_key": m_real_event_key, "run_id": mrun_id},
    ]
    assert rows(
        "SELECT o.read_id, o.label_kind, e.event_key "
        "FROM recommendation_outcomes o "
        "JOIN recommendation_events e ON e.id=o.event_id "
        "ORDER BY e.event_key"
    ) == [
        {
            "read_id": None,
            "label_kind": "explicit_feedback",
            "event_key": m_feedback_event_key,
        },
        {
            "read_id": mctx["real_read_id"],
            "label_kind": "rating_positive",
            "event_key": m_real_event_key,
        },
    ]
    assert {
        item["event_key"]
        for item in rows(
            "SELECT event_key FROM recommendation_evidence_outcomes WHERE run_id=?",
            (mrun_id,),
        )
    } == {m_feedback_event_key, m_real_event_key}
    assert {
        item["event_key"]
        for item in rows("SELECT event_key FROM recommendation_evidence_events")
    } == {m_feedback_event_key, m_real_event_key}
    assert row("SELECT COUNT(*) count FROM recommendation_run_evidence")["count"] == 0


def test_update_custom_source_persists_name_and_url_and_returns_409_on_duplicate(
    database, monkeypatch
):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )
    scanned_urls: list[str] = []

    async def fake_scan_source(source):
        scanned_urls.append(source["url"])
        with transaction() as con:
            con.execute(
                "UPDATE sources SET last_scanned_at=CURRENT_TIMESTAMP, last_status='ok:2' WHERE id=?",
                (source["id"],),
            )
        return 2

    monkeypatch.setattr(main, "scan_source", fake_scan_source)

    with transaction() as con:
        first_id = con.execute(
            "INSERT INTO sources(name,url,enabled,lifecycle,last_status,last_scanned_at) "
            "VALUES(?,?,1,'one_time','error:404','2026-01-01T00:00:00+00:00')",
            ("goodreads.com", "https://books.example.test/old-feed.xml"),
        ).lastrowid
        second_id = con.execute(
            "INSERT INTO sources(name,url,enabled,lifecycle) VALUES(?,?,1,'permanent')",
            ("goodreads.com", "https://books.example.test/other-feed.xml"),
        ).lastrowid

    client = TestClient(app, headers=authenticated_headers())
    listed = {item["id"]: item for item in client.get("/api/sources").json()}
    assert listed[first_id]["is_custom"] is True
    default_row = next(
        item
        for item in listed.values()
        if item["url"] == engine_database.DEFAULT_SOURCES[0][1]
    )
    assert default_row["is_custom"] is False

    updated = client.put(
        f"/api/sources/{first_id}",
        json={
            "name": "  Sci-Fi Weekly  ",
            "url": "https://books.example.test/moved-feed.xml",
        },
    )
    assert updated.status_code == 200
    body = updated.json()
    assert body["name"] == "Sci-Fi Weekly"
    assert body["url"] == "https://books.example.test/moved-feed.xml"
    assert body["job_id"]

    stored = row(
        "SELECT name,url,last_scanned_at,last_status FROM sources WHERE id=?",
        (first_id,),
    )
    assert stored == {
        "name": "Sci-Fi Weekly",
        "url": "https://books.example.test/moved-feed.xml",
        "last_scanned_at": None,
        "last_status": None,
    }

    conflict = client.put(
        f"/api/sources/{first_id}",
        json={
            "name": "Conflicting Feed",
            "url": "https://books.example.test/other-feed.xml",
        },
    )
    assert conflict.status_code == 409
    assert conflict.json()["detail"] == "A source with that URL already exists"
    assert row("SELECT name,url FROM sources WHERE id=?", (first_id,)) == {
        "name": "Sci-Fi Weekly",
        "url": "https://books.example.test/moved-feed.xml",
    }

    with transaction() as con:
        con.execute("CREATE UNIQUE INDEX idx_test_unique_source_name ON sources(name)")
    try:
        name_conflict = client.put(
            f"/api/sources/{second_id}",
            json={"name": "Sci-Fi Weekly"},
        )
        assert name_conflict.status_code == 409
        assert (
            name_conflict.json()["detail"]
            == "A source with that name already exists"
        )
    finally:
        with transaction() as con:
            con.execute("DROP INDEX idx_test_unique_source_name")

    token = client.post(
        "/api/settings/api-tokens",
        json={"name": "Source update v1", "scope": "read_write"},
    ).json()["token"]
    v1_headers = {"Authorization": f"Bearer {token}"}
    v1_ok = client.put(
        f"/api/v1/sources/{second_id}",
        headers=v1_headers,
        json={"name": "Mystery Shelf", "url": "https://books.example.test/mystery.xml"},
    )
    assert v1_ok.status_code == 200
    assert v1_ok.json()["name"] == "Mystery Shelf"
    assert v1_ok.json()["url"] == "https://books.example.test/mystery.xml"

    v1_conflict = client.put(
        f"/api/v1/sources/{second_id}",
        headers=v1_headers,
        json={"url": "https://books.example.test/moved-feed.xml"},
    )
    assert v1_conflict.status_code == 409

    monkeypatch.setattr(main, "score_all", lambda *_args, **_kwargs: asyncio.sleep(0, result=2))
    result = asyncio.run(handle_job(f"source:{first_id}"))
    assert result["collected"] == 2
    assert scanned_urls == ["https://books.example.test/moved-feed.xml"]

    with transaction() as con:
        con.execute("DELETE FROM jobs WHERE kind='score'")
    renamed_only = client.put(
        f"/api/sources/{first_id}",
        json={"name": "Sci-Fi Weekly Digest"},
    )
    assert renamed_only.status_code == 200
    assert renamed_only.json()["name"] == "Sci-Fi Weekly Digest"
    assert renamed_only.json()["job_id"] is None
    renamed_same_url = client.put(
        f"/api/sources/{first_id}",
        json={
            "name": "Sci-Fi Weekly Archive",
            "url": "https://books.example.test/moved-feed.xml",
        },
    )
    assert renamed_same_url.status_code == 200
    assert renamed_same_url.json()["name"] == "Sci-Fi Weekly Archive"
    assert renamed_same_url.json()["job_id"] is None
    assert row("SELECT 1 FROM jobs WHERE kind='score' LIMIT 1") is None


def test_update_or_refresh_during_running_source_scan_reenqueues_and_scans_one_time_source(
    database, monkeypatch
):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )
    monkeypatch.setattr(
        main, "score_all", lambda *_args, **_kwargs: asyncio.sleep(0, result=1)
    )
    with transaction() as con:
        source_id = con.execute(
            "INSERT INTO sources(name,url,enabled,lifecycle) VALUES(?,?,1,'one_time')",
            ("Initial Feed", "https://books.example.test/initial-one-time.xml"),
        ).lastrowid
        con.execute(
            "INSERT INTO jobs(id,kind,status) VALUES(?,?, 'running')",
            ("running-initial-job", f"source:{source_id}"),
        )

    client = TestClient(app, headers=authenticated_headers())
    scanned_urls: list[str] = []
    mid_run_edit_response: dict[str, object] = {}

    async def scan_with_mid_run_url_edit(source):
        scanned_urls.append(source["url"])
        if len(scanned_urls) == 1:
            resp = client.put(
                f"/api/sources/{source['id']}",
                json={
                    "name": "Edited Mid-Scan",
                    "url": "https://books.example.test/edited-mid-scan.xml",
                },
            )
            assert resp.status_code == 200
            mid_run_edit_response.update(resp.json())
        status = "ok:1" if len(scanned_urls) == 1 else "ok:3"
        with transaction() as con:
            con.execute(
                "UPDATE sources SET last_scanned_at=CURRENT_TIMESTAMP, last_status=? WHERE id=?",
                (status, source["id"]),
            )
        return 1 if len(scanned_urls) == 1 else 3

    monkeypatch.setattr(main, "scan_source", scan_with_mid_run_url_edit)

    first_run = asyncio.run(handle_job(f"source:{source_id}"))
    assert first_run["collected"] == 1
    followup_job_id = mid_run_edit_response["job_id"]
    assert followup_job_id and followup_job_id != "running-initial-job"
    assert row("SELECT kind,status FROM jobs WHERE id=?", (followup_job_id,)) == {
        "kind": f"source:{source_id}",
        "status": "queued",
    }
    assert row(
        "SELECT name,url,last_scanned_at,last_status FROM sources WHERE id=?",
        (source_id,),
    ) == {
        "name": "Edited Mid-Scan",
        "url": "https://books.example.test/edited-mid-scan.xml",
        "last_scanned_at": None,
        "last_status": None,
    }

    with transaction() as con:
        con.execute(
            "UPDATE jobs SET status='complete' WHERE id='running-initial-job'"
        )
        con.execute(
            "UPDATE jobs SET status='running' WHERE id=?",
            (followup_job_id,),
        )

    second_run = asyncio.run(handle_job(f"source:{source_id}"))
    assert "skipped" not in second_run
    assert second_run["collected"] == 3
    assert scanned_urls == [
        "https://books.example.test/initial-one-time.xml",
        "https://books.example.test/edited-mid-scan.xml",
    ]
    after_second = row(
        "SELECT last_scanned_at,last_status FROM sources WHERE id=?",
        (source_id,),
    )
    assert after_second["last_scanned_at"] is not None
    assert after_second["last_status"] == "ok:3"

    # Now verify a manual refresh landing while a one-time scan is running.
    with transaction() as con:
        con.execute(
            "UPDATE jobs SET status='complete' WHERE id=?",
            (followup_job_id,),
        )
        con.execute(
            "UPDATE sources SET last_scanned_at=NULL WHERE id=?",
            (source_id,),
        )
        con.execute(
            "INSERT INTO jobs(id,kind,status) VALUES(?,?, 'running')",
            ("running-refresh-job", f"source:{source_id}"),
        )

    refresh_scans: list[str] = []
    mid_run_refresh_response: dict[str, object] = {}

    async def scan_with_mid_run_refresh(source):
        refresh_scans.append(source["url"])
        if len(refresh_scans) == 1:
            resp = client.post(f"/api/sources/{source['id']}/refresh")
            assert resp.status_code == 200
            mid_run_refresh_response.update(resp.json())
        with transaction() as con:
            con.execute(
                "UPDATE sources SET last_scanned_at=CURRENT_TIMESTAMP, last_status='ok:2' WHERE id=?",
                (source["id"],),
            )
        return 2

    monkeypatch.setattr(main, "scan_source", scan_with_mid_run_refresh)

    asyncio.run(handle_job(f"source:{source_id}"))
    refresh_followup_id = mid_run_refresh_response["job_id"]
    assert refresh_followup_id and refresh_followup_id != "running-refresh-job"
    assert row(
        "SELECT kind,status FROM jobs WHERE id=?", (refresh_followup_id,)
    ) == {
        "kind": f"source:{source_id}",
        "status": "queued",
    }
    assert (
        row("SELECT last_scanned_at FROM sources WHERE id=?", (source_id,))[
            "last_scanned_at"
        ]
        is None
    )

    with transaction() as con:
        con.execute(
            "UPDATE jobs SET status='complete' WHERE id='running-refresh-job'"
        )
        con.execute(
            "UPDATE jobs SET status='running' WHERE id=?",
            (refresh_followup_id,),
        )

    followup_refresh_run = asyncio.run(handle_job(f"source:{source_id}"))
    assert "skipped" not in followup_refresh_run
    assert followup_refresh_run["collected"] == 2
    assert len(refresh_scans) == 2
    assert (
        row("SELECT last_scanned_at FROM sources WHERE id=?", (source_id,))[
            "last_scanned_at"
        ]
        is not None
    )


def test_switching_scanned_one_time_source_to_permanent_reenqueues_and_scans(
    database, monkeypatch
):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )
    monkeypatch.setattr(
        main, "score_all", lambda *_args, **_kwargs: asyncio.sleep(0, result=2)
    )
    with transaction() as con:
        source_id = con.execute(
            "INSERT INTO sources(name,url,enabled,lifecycle,last_status,last_scanned_at,last_attempted_at) "
            "VALUES(?,?,1,'one_time','ok:2','2026-01-01T00:00:00+00:00','2026-01-01T00:00:00+00:00')",
            ("Promoted Feed", "https://books.example.test/promoted.xml"),
        ).lastrowid

    skipped = asyncio.run(handle_job(f"source:{source_id}"))
    assert skipped == {"skipped": "already_scanned", "source_id": source_id}

    client = TestClient(app, headers=authenticated_headers())
    noop_one_time = client.put(
        f"/api/sources/{source_id}", json={"lifecycle": "one_time"}
    )
    assert noop_one_time.status_code == 200
    assert noop_one_time.json()["job_id"] is None
    same_url_rename = client.put(
        f"/api/sources/{source_id}",
        json={
            "name": "Promoted Feed Renamed",
            "url": "https://books.example.test/promoted.xml",
        },
    )
    assert same_url_rename.status_code == 200
    assert same_url_rename.json()["job_id"] is None
    assert row(
        "SELECT name,last_scanned_at,last_attempted_at FROM sources WHERE id=?",
        (source_id,),
    ) == {
        "name": "Promoted Feed Renamed",
        "last_scanned_at": "2026-01-01T00:00:00+00:00",
        "last_attempted_at": "2026-01-01T00:00:00+00:00",
    }

    scanned_urls: list[str] = []

    async def fake_scan_source(source):
        scanned_urls.append(source["url"])
        with transaction() as con:
            con.execute(
                "UPDATE sources SET last_scanned_at=CURRENT_TIMESTAMP, last_status='ok:2' WHERE id=?",
                (source["id"],),
            )
        return 2

    monkeypatch.setattr(main, "scan_source", fake_scan_source)

    promoted = client.put(
        f"/api/sources/{source_id}", json={"lifecycle": "permanent"}
    )
    assert promoted.status_code == 200
    body = promoted.json()
    assert body["lifecycle"] == "permanent"
    assert body["job_id"]
    assert row("SELECT kind,status FROM jobs WHERE id=?", (body["job_id"],)) == {
        "kind": f"source:{source_id}",
        "status": "queued",
    }

    result = asyncio.run(handle_job(f"source:{source_id}"))
    assert result["collected"] == 2
    assert scanned_urls == ["https://books.example.test/promoted.xml"]

    with transaction() as con:
        con.execute("DELETE FROM jobs WHERE kind=?", (f"source:{source_id}",))
    noop_permanent = client.put(
        f"/api/sources/{source_id}", json={"lifecycle": "permanent"}
    )
    assert noop_permanent.status_code == 200
    assert noop_permanent.json()["job_id"] is None
    assert (
        row(
            "SELECT 1 FROM jobs WHERE kind=? AND status='queued' LIMIT 1",
            (f"source:{source_id}",),
        )
        is None
    )


def test_permanent_source_mid_run_url_edit_and_error_path_reenqueue_cleanly(
    database, monkeypatch
):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )
    monkeypatch.setattr(
        main, "score_all", lambda *_args, **_kwargs: asyncio.sleep(0, result=2)
    )
    with transaction() as con:
        source_id = con.execute(
            "INSERT INTO sources(name,url,enabled,lifecycle,last_status,last_scanned_at) "
            "VALUES(?,?,1,'permanent','ok:1','2026-01-01T00:00:00+00:00')",
            ("Permanent Feed", "https://books.example.test/perm-initial.xml"),
        ).lastrowid
        con.execute(
            "INSERT INTO jobs(id,kind,status) VALUES(?,?, 'running')",
            ("running-perm-job", f"source:{source_id}"),
        )

    client = TestClient(app, headers=authenticated_headers())
    perm_scanned_urls: list[str] = []
    mid_run_perm_edit: dict[str, object] = {}

    async def scan_perm_with_mid_run_edit(source):
        perm_scanned_urls.append(source["url"])
        if len(perm_scanned_urls) == 1:
            resp = client.put(
                f"/api/sources/{source['id']}",
                json={
                    "name": "Permanent Moved",
                    "url": "https://books.example.test/perm-updated.xml",
                },
            )
            assert resp.status_code == 200
            mid_run_perm_edit.update(resp.json())
        status = "ok:1" if len(perm_scanned_urls) == 1 else "ok:4"
        with transaction() as con:
            con.execute(
                "UPDATE sources SET last_scanned_at=CURRENT_TIMESTAMP, last_status=? WHERE id=?",
                (status, source["id"]),
            )
        return 1 if len(perm_scanned_urls) == 1 else 4

    monkeypatch.setattr(main, "scan_source", scan_perm_with_mid_run_edit)

    first_perm_run = asyncio.run(handle_job(f"source:{source_id}"))
    assert first_perm_run["collected"] == 1
    perm_followup_id = mid_run_perm_edit["job_id"]
    assert perm_followup_id and perm_followup_id != "running-perm-job"
    assert row(
        "SELECT COUNT(*) count FROM jobs WHERE kind=? AND status='queued'",
        (f"source:{source_id}",),
    ) == {"count": 1}
    assert row(
        "SELECT name,url,last_scanned_at,last_status FROM sources WHERE id=?",
        (source_id,),
    ) == {
        "name": "Permanent Moved",
        "url": "https://books.example.test/perm-updated.xml",
        "last_scanned_at": None,
        "last_status": None,
    }

    with transaction() as con:
        con.execute("UPDATE jobs SET status='complete' WHERE id='running-perm-job'")
        con.execute("UPDATE jobs SET status='running' WHERE id=?", (perm_followup_id,))

    second_perm_run = asyncio.run(handle_job(f"source:{source_id}"))
    assert second_perm_run["collected"] == 4
    assert perm_scanned_urls == [
        "https://books.example.test/perm-initial.xml",
        "https://books.example.test/perm-updated.xml",
    ]
    assert (
        row("SELECT last_status FROM sources WHERE id=?", (source_id,))["last_status"]
        == "ok:4"
    )

    # Error-path mid-run case: old scan raises after a mid-run URL edit.
    with transaction() as con:
        con.execute("UPDATE jobs SET status='complete' WHERE id=?", (perm_followup_id,))
        con.execute(
            "INSERT INTO jobs(id,kind,status) VALUES(?,?, 'running')",
            ("running-error-job", f"source:{source_id}"),
        )

    error_path_scans: list[str] = []
    mid_error_edit: dict[str, object] = {}

    async def failing_scan_after_mid_run_edit(source):
        error_path_scans.append(source["url"])
        if len(error_path_scans) == 1:
            resp = client.put(
                f"/api/sources/{source['id']}",
                json={"url": "https://books.example.test/perm-recovered.xml"},
            )
            assert resp.status_code == 200
            mid_error_edit.update(resp.json())
            raise RuntimeError("old feed upstream 502")
        with transaction() as con:
            con.execute(
                "UPDATE sources SET last_scanned_at=CURRENT_TIMESTAMP, last_status='ok:5' WHERE id=?",
                (source["id"],),
            )
        return 5

    monkeypatch.setattr(main, "scan_source", failing_scan_after_mid_run_edit)

    with pytest.raises(RuntimeError, match="old feed upstream 502"):
        asyncio.run(handle_job(f"source:{source_id}"))

    error_followup_id = mid_error_edit["job_id"]
    assert error_followup_id and error_followup_id != "running-error-job"
    assert row(
        "SELECT url,last_scanned_at,last_status FROM sources WHERE id=?",
        (source_id,),
    ) == {
        "url": "https://books.example.test/perm-recovered.xml",
        "last_scanned_at": None,
        "last_status": None,
    }
    assert row("SELECT kind,status FROM jobs WHERE id=?", (error_followup_id,)) == {
        "kind": f"source:{source_id}",
        "status": "queued",
    }

    with transaction() as con:
        con.execute("UPDATE jobs SET status='failed' WHERE id='running-error-job'")
        con.execute("UPDATE jobs SET status='running' WHERE id=?", (error_followup_id,))

    recovered_run = asyncio.run(handle_job(f"source:{source_id}"))
    assert recovered_run["collected"] == 5
    assert error_path_scans == [
        "https://books.example.test/perm-updated.xml",
        "https://books.example.test/perm-recovered.xml",
    ]
    assert (
        row("SELECT last_status FROM sources WHERE id=?", (source_id,))["last_status"]
        == "ok:5"
    )


def test_update_source_url_rejects_unsafe_addresses_and_inline_nyt_keys(
    database, monkeypatch
):
    with transaction() as con:
        source_id = con.execute(
            "INSERT INTO sources(name,url,enabled) VALUES(?,?,1)",
            ("Custom Feed", "https://books.example.test/feed.xml"),
        ).lastrowid

    with TestClient(app, headers=authenticated_headers()) as client:
        for unsafe_url in (
            "http://books.example.test/plain-http.xml",
            "https://127.0.0.1/loopback.xml",
            "https://localhost/loopback.xml",
            "https://10.0.0.12/private.xml",
            "https://169.254.169.254/latest/meta-data",
            "https://internal.local/feed.xml",
        ):
            response = client.put(
                f"/api/sources/{source_id}", json={"url": unsafe_url}
            )
            assert response.status_code == 400, unsafe_url

        monkeypatch.setattr(
            socket,
            "getaddrinfo",
            lambda *args, **kwargs: [
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.168.1.25", 443))
            ],
        )
        dns_private = client.put(
            f"/api/sources/{source_id}",
            json={"url": "https://rebind.example.test/feed.xml"},
        )
        assert dns_private.status_code == 400

        nyt_inline = client.put(
            f"/api/sources/{source_id}",
            json={
                "url": "https://api.nytimes.com/svc/books/v3/lists/overview.json?api-key=never-echo-secret"
            },
        )
        assert nyt_inline.status_code == 400
        assert "encrypted NYT API settings" in nyt_inline.json()["detail"]
        assert "never-echo-secret" not in nyt_inline.text

        bad_name = client.put(f"/api/sources/{source_id}", json={"name": " "})
        assert bad_name.status_code == 400

    assert row("SELECT name,url FROM sources WHERE id=?", (source_id,)) == {
        "name": "Custom Feed",
        "url": "https://books.example.test/feed.xml",
    }


def test_update_source_guardrails_protect_builtin_association_and_seeded_defaults(
    database, monkeypatch
):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )
    with transaction() as con:
        builtin_id = con.execute(
            "SELECT id FROM sources WHERE url='builtin://upcoming'"
        ).fetchone()["id"]
        assoc_id = con.execute(
            "INSERT INTO sources(name,url,kind,enabled) VALUES(?,?,?,1)",
            ("Open Library Lists", "association://openlibrary_lists", "association"),
        ).lastrowid
        seeded = con.execute(
            "SELECT id,url FROM sources WHERE url=?",
            (engine_database.DEFAULT_SOURCES[0][1],),
        ).fetchone()
        con.execute(
            "UPDATE sources SET lifecycle='permanent', last_scanned_at=?, last_status='ok:3' WHERE id=?",
            ("2026-01-01T00:00:00+00:00", seeded["id"]),
        )

    with TestClient(app, headers=authenticated_headers()) as client:
        for locked_id in (builtin_id, assoc_id):
            for payload in (
                {"name": "Renamed Locked Source"},
                {"url": "https://books.example.test/override.xml"},
                {"filters": {"include_genres": ["Fantasy"], "exclude_genres": []}},
                {"lifecycle": "one_time"},
            ):
                resp = client.put(f"/api/sources/{locked_id}", json=payload)
                assert resp.status_code == 400, (locked_id, payload)

        seeded_url_resp = client.put(
            f"/api/sources/{seeded['id']}",
            json={"url": "https://books.example.test/override-default.xml"},
        )
        assert seeded_url_resp.status_code == 400
        assert row("SELECT url FROM sources WHERE id=?", (seeded["id"],))["url"] == seeded["url"]

        to_one_time = client.put(
            f"/api/sources/{seeded['id']}", json={"lifecycle": "one_time"}
        )
        assert to_one_time.status_code == 200
        assert to_one_time.json()["lifecycle"] == "one_time"
        assert to_one_time.json()["job_id"] is None
        assert row(
            "SELECT last_scanned_at, last_status FROM sources WHERE id=?",
            (seeded["id"],),
        ) == {
            "last_scanned_at": "2026-01-01T00:00:00+00:00",
            "last_status": "ok:3",
        }

        to_permanent = client.put(
            f"/api/sources/{seeded['id']}", json={"lifecycle": "permanent"}
        )
        assert to_permanent.status_code == 200
        assert to_permanent.json()["lifecycle"] == "permanent"


def test_refresh_single_source_scans_one_time_and_preserves_recommended_scores(
    database, monkeypatch
):
    with transaction() as con:
        builtin_id = con.execute(
            "SELECT id FROM sources WHERE url='builtin://upcoming'"
        ).fetchone()["id"]
        assoc_id = con.execute(
            "INSERT INTO sources(name,url,kind,enabled) VALUES(?,?,?,1)",
            ("Assoc Provider", "association://test_provider", "association"),
        ).lastrowid
        disabled_id = con.execute(
            "INSERT INTO sources(name,url,enabled) VALUES(?,?,0)",
            ("Disabled Feed", "https://books.example.test/disabled.xml"),
        ).lastrowid
        source_id = con.execute(
            "INSERT INTO sources(name,url,enabled,lifecycle,last_status,last_scanned_at) "
            "VALUES(?,?,1,'one_time','error:timeout','2026-01-01T00:00:00+00:00')",
            ("Retry Feed", "https://books.example.test/retry.xml"),
        ).lastrowid
        candidate_id = 1
        con.execute(
            "UPDATE candidates SET source_id=?, status='recommended', score=92.4 WHERE id=?",
            (source_id, candidate_id),
        )

    client = TestClient(app, headers=authenticated_headers())
    assert client.post("/api/sources/999999/refresh").status_code == 404
    assert client.post(f"/api/sources/{builtin_id}/refresh").status_code == 400
    assert client.post(f"/api/sources/{assoc_id}/refresh").status_code == 400
    assert client.post(f"/api/sources/{disabled_id}/refresh").status_code == 400

    refreshed = client.post(f"/api/sources/{source_id}/refresh")
    assert refreshed.status_code == 200
    job_id = refreshed.json()["job_id"]
    assert job_id
    assert row("SELECT kind FROM jobs WHERE id=?", (job_id,)) == {
        "kind": f"source:{source_id}"
    }
    assert row("SELECT last_scanned_at FROM sources WHERE id=?", (source_id,)) == {
        "last_scanned_at": None
    }
    assert row(
        "SELECT status,score FROM candidates WHERE id=?", (candidate_id,)
    ) == {"status": "recommended", "score": 92.4}

    token = client.post(
        "/api/settings/api-tokens",
        json={"name": "Source refresh v1", "scope": "read_write"},
    ).json()["token"]
    v1_refreshed = client.post(
        f"/api/v1/sources/{source_id}/refresh",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert v1_refreshed.status_code == 200
    assert v1_refreshed.json()["job_id"] == job_id

    async def failing_scan(_source):
        raise RuntimeError("temporary feed outage")

    monkeypatch.setattr(main, "scan_source", failing_scan)
    with pytest.raises(RuntimeError, match="temporary feed outage"):
        asyncio.run(handle_job(f"source:{source_id}"))

    assert row("SELECT status,score FROM candidates WHERE id=?", (candidate_id,)) == {
        "status": "recommended",
        "score": 92.4,
    }

    scanned_ids: list[int] = []

    async def succeeding_scan(source):
        scanned_ids.append(source["id"])
        with transaction() as con:
            con.execute(
                "UPDATE sources SET last_scanned_at=CURRENT_TIMESTAMP, last_status='ok:1' WHERE id=?",
                (source["id"],),
            )
        return 1

    monkeypatch.setattr(main, "scan_source", succeeding_scan)
    monkeypatch.setattr(main, "score_all", lambda *_args, **_kwargs: asyncio.sleep(0, result=1))
    result = asyncio.run(handle_job(f"source:{source_id}"))
    assert result["source_id"] == source_id
    assert result["collected"] == 1
    assert result["scored"] == 1
    assert scanned_ids == [source_id]
    assert row("SELECT status,score FROM candidates WHERE id=?", (candidate_id,)) == {
        "status": "recommended",
        "score": 92.4,
    }


def test_storygraph_csv_imports_completed_books_fractional_ratings_dates_and_isbns(database):
    payload = (
        "Title,Authors,Contributors,ISBN/UID,Format,Read Status,Date Added,Last Date Read,Dates Read,Star Rating\n"
        '"This Is How You Lose the Time War","Amal El-Mohtar, Max Gladstone",,9781534431003,hardcover,read,2024/01/01,2024/01/18,2024/01/05-2024/01/18,4.75\n'
        '"A Canticle for Leibowitz","Walter M. Miller, Jr.",,0553273817,paperback,read,2023/06/01,,2021/03/01-2021/03/10; 2023/06/02-2023/06/19,4.25\n'
        '"Indie Digital Book",Solo Writer,,B08FHBV4ZX,digital,read,2024/02/01,,2024/02/10-,3.5\n'
        '"UUID Edition",Another Writer,,a1b2c3d4-e5f6-4789-abcd-ef0123456789,audio,read,2024/03/01,2024-03-15,,\n'
    ).encode("utf-8")

    result = import_csv(payload)
    assert result == {"imported": 4, "source": "storygraph_csv"}

    imported_rows = rows(
        "SELECT title, author, rating, read_at, isbn, source "
        "FROM reads WHERE source='storygraph_csv' ORDER BY title"
    )
    assert imported_rows == [
        {
            "title": "A Canticle for Leibowitz",
            "author": "Walter M. Miller, Jr.",
            "rating": 4.25,
            "read_at": "2023/06/19",
            "isbn": "9780553273816",
            "source": "storygraph_csv",
        },
        {
            "title": "Indie Digital Book",
            "author": "Solo Writer",
            "rating": 3.5,
            "read_at": None,
            "isbn": None,
            "source": "storygraph_csv",
        },
        {
            "title": "This Is How You Lose the Time War",
            "author": "Amal El-Mohtar, Max Gladstone".split(",")[0],
            "rating": 4.75,
            "read_at": "2024/01/18",
            "isbn": "9781534431003",
            "source": "storygraph_csv",
        },
        {
            "title": "UUID Edition",
            "author": "Another Writer",
            "rating": None,
            "read_at": "2024-03-15",
            "isbn": None,
            "source": "storygraph_csv",
        },
    ]


def test_storygraph_csv_splits_coauthors_and_preserves_generational_and_roman_suffixes(
    database,
):
    from afterword_engine.identity import ReadIdentityIndex

    payload = (
        "Title,Authors,ISBN/UID,Read Status,Last Date Read,Star Rating\n"
        '"This Is How You Lose the Time War","Amal El-Mohtar, Max Gladstone",9781534431003,read,2024/01/18,4.75\n'
        '"A Canticle for Leibowitz","Walter M. Miller, Jr.",0553273817,read,2023/06/19,4.25\n'
        '"House of Sand and Fog","Andre Dubus, III",9780375727344,read,2023/07/01,4.0\n'
        '"Collaborative Anthology","Kurt Vonnegut, Jr., Harlan Ellison, Ursula K. Le Guin",,read,2024/05/10,4.5\n'
    ).encode("utf-8")

    assert import_csv(payload) == {"imported": 4, "source": "storygraph_csv"}
    imported = rows(
        "SELECT title, author, additional_authors FROM reads "
        "WHERE source='storygraph_csv' ORDER BY title"
    )
    assert imported == [
        {
            "title": "A Canticle for Leibowitz",
            "author": "Walter M. Miller, Jr.",
            "additional_authors": "",
        },
        {
            "title": "Collaborative Anthology",
            "author": "Kurt Vonnegut, Jr.",
            "additional_authors": "Harlan Ellison, Ursula K. Le Guin",
        },
        {
            "title": "House of Sand and Fog",
            "author": "Andre Dubus, III",
            "additional_authors": "",
        },
        {
            "title": "This Is How You Lose the Time War",
            "author": "Amal El-Mohtar",
            "additional_authors": "Max Gladstone",
        },
    ]

    index = ReadIdentityIndex.from_reads(imported)
    assert index.matches(
        {"title": "This Is How You Lose the Time War", "author": "Max Gladstone"}
    )
    assert index.matches(
        {"title": "Collaborative Anthology", "author": "Ursula K. Le Guin"}
    )
    assert index.matches(
        {"title": "House of Sand and Fog", "author": "Andre Dubus III"}
    )


def test_invalid_storygraph_rating_rolls_back_all_rows(database):
    payload = (
        "Title,Authors,Read Status,Star Rating\n"
        "First Book,Writer One,read,4.5\n"
        "Out Of Range,Writer Two,read,5.25\n"
    ).encode("utf-8")
    with pytest.raises(ValueError, match="CSV row 3.*Out Of Range.*No books were imported"):
        import_csv(payload)
    assert row("SELECT COUNT(*) count FROM reads WHERE source='storygraph_csv'")["count"] == 0


def test_unsupported_csv_headers_name_supported_formats(database):
    expected = (
        r"Goodreads.*StoryGraph.*BookWyrm.*Calibre.*Open Library.*OpenReads.*LibraryThing.*Title and Author"
    )
    payload = b"Heading,Writer,Rating\nSome Book,Someone,4\n"
    with pytest.raises(ValueError, match=expected):
        import_csv(payload)
    missing_author = b"Title,Publisher\nSome Book,Press\n"
    with pytest.raises(ValueError, match=expected):
        import_csv(missing_author)
    bad_tsv = b"Item\tCost\nNotebook\t12\n"
    with pytest.raises(ValueError, match=expected):
        import_csv(bad_tsv)


def test_open_tracker_csv_and_tsv_formats_normalize_fields_and_scale_calibre_ratings(
    database,
):
    bookwyrm_csv = (
        "remote_id,title,author_text,isbn_13,isbn_10,shelf_name,rating,finish_dates,stopped_dates\n"
        'https://bookwyrm.example/book/1,"The Dispossessed",Ursula K. Le Guin,9780061054884,,Read,4.5,"2023-01-10, 2025-02-14",\n'
        'https://bookwyrm.example/book/2,"Good Omens","Neil Gaiman, Terry Pratchett",,0060853980,to-read,,2024-01-01,\n'
        'https://bookwyrm.example/book/3,"Dropped Novel",Some Writer,,,,2.0,,2024-04-01\n'
    ).encode("utf-8")
    assert import_csv(bookwyrm_csv) == {"imported": 1, "source": "bookwyrm_csv"}
    assert row(
        "SELECT title, author, additional_authors, rating, read_at, isbn, source "
        "FROM reads WHERE title='The Dispossessed'"
    ) == {
        "title": "The Dispossessed",
        "author": "Ursula K. Le Guin",
        "additional_authors": "",
        "rating": 4.5,
        "read_at": "2025-02-14",
        "isbn": "9780061054884",
        "source": "bookwyrm_csv",
    }
    assert rows(
        "SELECT shelf, title, author, source FROM goodreads_shelf_items "
        "WHERE source='bookwyrm_csv' ORDER BY shelf"
    ) == [
        {
            "shelf": "did-not-finish",
            "title": "Dropped Novel",
            "author": "Some Writer",
            "source": "bookwyrm_csv",
        },
        {
            "shelf": "to-read",
            "title": "Good Omens",
            "author": "Neil Gaiman",
            "source": "bookwyrm_csv",
        },
    ]

    calibre_cli_csv = (
        "id,title,authors,author_sort,isbn,identifiers,rating,tags,timestamp,#date_read,uuid\n"
        '1,"Ancillary Justice",Ann Leckie,"Leckie, Ann",,isbn:031624662X,9,"Science Fiction, read",2025-01-01T00:00:00+00:00,2025-03-10,uuid-1\n'
        '2,"Two Star Book","Amal El-Mohtar & Max Gladstone","El-Mohtar, Amal & Gladstone, Max",9781534431003,,4,"Fiction, finished",2025-01-02T00:00:00+00:00,,uuid-2\n'
        '3,"Unread Queue",Queued Writer,"Writer, Queued",9780441172719,,8,"to-read",2025-01-03T00:00:00+00:00,,uuid-3\n'
        '4,"Abandoned Ebook",Skip Writer,"Writer, Skip",,,6,"dnf",2025-01-04T00:00:00+00:00,,uuid-4\n'
        '5,"Unmarked Calibre Ebook",Catalog Writer,"Writer, Catalog",9780062316097,,10,"Fiction",2025-01-05T00:00:00+00:00,,uuid-5\n'
    ).encode("utf-8")
    assert import_csv(calibre_cli_csv) == {"imported": 2, "source": "calibre_csv"}
    assert row("SELECT COUNT(*) count FROM reads WHERE title='Unmarked Calibre Ebook'")["count"] == 0
    assert row(
        "SELECT author, rating, read_at, isbn, source FROM reads WHERE title='Ancillary Justice'"
    ) == {
        "author": "Ann Leckie",
        "rating": 4.5,
        "read_at": "2025-03-10",
        "isbn": "9780316246620",
        "source": "calibre_csv",
    }
    assert row(
        "SELECT author, additional_authors, rating, read_at, isbn, source "
        "FROM reads WHERE title='Two Star Book'"
    ) == {
        "author": "Amal El-Mohtar",
        "additional_authors": "Max Gladstone",
        "rating": 2.0,
        "read_at": None,
        "isbn": "9781534431003",
        "source": "calibre_csv",
    }
    assert rows(
        "SELECT shelf, title, author, source FROM goodreads_shelf_items "
        "WHERE source='calibre_csv' ORDER BY shelf"
    ) == [
        {
            "shelf": "did-not-finish",
            "title": "Abandoned Ebook",
            "author": "Skip Writer",
            "source": "calibre_csv",
        },
        {
            "shelf": "to-read",
            "title": "Unread Queue",
            "author": "Queued Writer",
            "source": "calibre_csv",
        },
    ]

    calibre_gui_csv = (
        "Title,Authors,Author Sort,ISBN,Rating,Tags,Timestamp,UUID\n"
        '"Parable of the Sower","Octavia E. Butler","Butler, Octavia E.",9780446675505,10,"Read",2025-04-01,uuid-gui\n'
    ).encode("utf-8-sig")
    assert import_csv(calibre_gui_csv) == {"imported": 1, "source": "calibre_csv"}
    assert row(
        "SELECT rating, read_at, isbn, source FROM reads WHERE title='Parable of the Sower'"
    ) == {
        "rating": 5.0,
        "read_at": None,
        "isbn": "9780446675505",
        "source": "calibre_csv",
    }

    invalid_calibre = (
        "title,authors,rating,tags,isbn\n"
        "Valid Calibre Book,Writer One,8,read,\n"
        "Too High Rating,Writer Two,12,read,\n"
    ).encode("utf-8")
    with pytest.raises(ValueError, match="CSV row 3.*Too High Rating.*No books were imported"):
        import_csv(invalid_calibre)
    assert row("SELECT COUNT(*) count FROM reads WHERE title='Valid Calibre Book'")["count"] == 0

    openlibrary_csv = (
        "Work ID,Title,Authors,First Publish Year,Edition ID,ISBN,Bookshelf,My Ratings,RatingsDate\n"
        'OL45804W,"Left Hand of Darkness",Ursula K. Le Guin,1969,OL7353617M,0441478123,Already Read,5,2024-11-20\n'
        'OL99999W,"Queued OL Book",Another Author,2020,OL1111111M,,Want to Read,0,2025-01-05\n'
    ).encode("utf-8")
    assert import_csv(openlibrary_csv) == {"imported": 1, "source": "openlibrary_csv"}
    assert row(
        "SELECT author, rating, read_at, isbn, source FROM reads WHERE title='Left Hand of Darkness'"
    ) == {
        "author": "Ursula K. Le Guin",
        "rating": 5.0,
        "read_at": "2024-11-20",
        "isbn": "9780441478125",
        "source": "openlibrary_csv",
    }

    openreads_csv = (
        "title,subtitle,author,isbn,olid,tags,my_review,book_format,status,rating,readings\n"
        '"Station Eleven",,Emily St. John Mandel,9780385353304,OL16805660W,sci-fi|||||post-apocalyptic,,paperback,finished,4.5,2024-06-01|2024-06-14|0\n'
        '"Unfinished OpenReads",,Some Author,,,dnf,,ebook,unfinished,2.0,\n'
    ).encode("utf-8")
    assert import_csv(openreads_csv) == {"imported": 1, "source": "openreads_csv"}
    assert row(
        "SELECT author, rating, read_at, isbn, source FROM reads WHERE title='Station Eleven'"
    ) == {
        "author": "Emily St. John Mandel",
        "rating": 4.5,
        "read_at": "2024-06-14",
        "isbn": "9780385353304",
        "source": "openreads_csv",
    }
    assert rows(
        "SELECT shelf, title, author, source FROM goodreads_shelf_items "
        "WHERE source='openreads_csv' ORDER BY shelf"
    ) == [
        {
            "shelf": "did-not-finish",
            "title": "Unfinished OpenReads",
            "author": "Some Author",
            "source": "openreads_csv",
        },
    ]

    librarything_tsv = (
        "Book ID\tTitle\tAuthor (First, Last)\tAuthor (Last, First)\tOther Authors\tISBNs\tStars\tCollections\tDate Read\n"
        "101\tKindred\t\tButler, Octavia E.\t\t[0807083690]\t4.5\tYour library\tMay 12, 2024\n"
        "102\tCustom Shelf Only\t\tWriter, Custom\t\t\t\tReference\t\n"
    ).encode("utf-8")
    assert import_csv(librarything_tsv) == {"imported": 1, "source": "librarything_tsv"}
    assert row(
        "SELECT author, rating, read_at, isbn, source FROM reads WHERE title='Kindred'"
    ) == {
        "author": "Octavia E. Butler",
        "rating": 4.5,
        "read_at": "2024-05-12",
        "isbn": "9780807083697",
        "source": "librarything_tsv",
    }
    assert row("SELECT COUNT(*) count FROM reads WHERE title='Custom Shelf Only'")["count"] == 0

    librarything_role_tsv = (
        "Book ID\tTitle\tAuthor (First, Last)\tAuthor (Last, First)\tOther Authors\tISBNs\tStars\tCollections\tDate Read\n"
        "103\tThe Odyssey\t\tHomer\tWilson, Emily (Translator); Knox, Bernard (Introduction)\t[0393356256]\t5\tYour library\tJune 1, 2024\n"
    ).encode("utf-8")
    assert import_csv(librarything_role_tsv) == {"imported": 1, "source": "librarything_tsv"}
    assert row(
        "SELECT author, additional_authors, rating, read_at, source FROM reads WHERE title='The Odyssey'"
    ) == {
        "author": "Homer",
        "additional_authors": "Emily Wilson (Translator), Bernard Knox (Introduction)",
        "rating": 5.0,
        "read_at": "2024-06-01",
        "source": "librarything_tsv",
    }


def test_csv_upload_routes_handle_all_seven_trackers_and_clear_demo_reads(database):
    samples = [
        (
            "goodreads.csv",
            "text/csv",
            "goodreads_csv",
            (
                "Title,Author,My Rating,Date Read,Exclusive Shelf\n"
                "Dune,Frank Herbert,5,2025/07/01,read\n"
            ).encode("utf-8"),
        ),
        (
            "storygraph.csv",
            "text/csv",
            "storygraph_csv",
            (
                "Title,Authors,ISBN/UID,Read Status,Last Date Read,Star Rating\n"
                "Piranesi,Susanna Clarke,9781635575637,read,2025/08/12,4.75\n"
            ).encode("utf-8"),
        ),
        (
            "bookwyrm.csv",
            "text/csv",
            "bookwyrm_csv",
            (
                "remote_id,title,author_text,isbn_13,shelf_name,rating,finish_dates\n"
                "https://bw.example/1,Hyperion,Dan Simmons,9780553283686,Read,4.5,2025-03-01\n"
            ).encode("utf-8"),
        ),
        (
            "calibre-cli.csv",
            "text/csv",
            "calibre_csv",
            (
                "id,title,authors,author_sort,isbn,rating,tags,timestamp,uuid\n"
                '1, Solaris,Stanislaw Lem,"Lem, Stanislaw",9780156027601,8,read,2025-01-01,u1\n'
            ).encode("utf-8"),
        ),
        (
            "calibre-gui.csv",
            "text/csv",
            "calibre_csv",
            (
                "Title,Authors,Author Sort,ISBN,Rating,Tags,UUID\n"
                'Foundation,Isaac Asimov,"Asimov, Isaac",9780553293357,10,Read,u2\n'
            ).encode("utf-8"),
        ),
        (
            "openlibrary.csv",
            "text/csv",
            "openlibrary_csv",
            (
                "Work ID,Title,Authors,First Publish Year,Bookshelf,My Ratings,RatingsDate\n"
                "OL1W,Neuromancer,William Gibson,1984,Already Read,4,2025-02-10\n"
            ).encode("utf-8"),
        ),
        (
            "openreads.csv",
            "text/csv",
            "openreads_csv",
            (
                "title,author,isbn,olid,status,rating,finish_date\n"
                "Children of Time,Adrian Tchaikovsky,9780316452502,OL2W,finished,5,2025-04-12\n"
            ).encode("utf-8"),
        ),
        (
            "librarything.tsv",
            "text/tab-separated-values",
            "librarything_tsv",
            (
                "Book Id\tTitle\tPrimary Author\tISBNs\tRating\tCollections\tDate Read\n"
                "1\tBinti\tOkorafor, Nnedi\t[9780765385253]\t4.5\tYour library\t2025-05-09\n"
            ).encode("utf-8"),
        ),
    ]

    with TestClient(app, headers=authenticated_headers()) as client:
        bad_res = client.post(
            "/api/import/csv",
            files={"file": ("other.csv", b"Name,Price\nTea,5\n", "text/csv")},
        )
        assert bad_res.status_code == 400
        for tracker_name in (
            "Goodreads",
            "The StoryGraph",
            "BookWyrm",
            "Calibre",
            "Open Library",
            "OpenReads",
            "LibraryThing",
        ):
            assert tracker_name in bad_res.json()["detail"]
        assert row("SELECT COUNT(*) count FROM reads WHERE source='demo'")["count"] > 0

        for filename, media_type, expected_source, payload in samples:
            with transaction() as con:
                con.execute(
                    "INSERT INTO reads(title, author, rating, source) "
                    "VALUES('Seed Demo Read', 'Demo Author', 4, 'demo') "
                    "ON CONFLICT(title, author) DO NOTHING"
                )
            endpoint = (
                "/api/import/goodreads/csv"
                if filename == "goodreads.csv"
                else "/api/import/csv"
            )
            res = client.post(
                endpoint,
                files={"file": (filename, payload, media_type)},
            )
            assert res.status_code == 200, (filename, res.text)
            body = res.json()
            assert body["imported"] == 1
            assert body["source"] == expected_source
            assert body["job_id"]
            assert row("SELECT COUNT(*) count FROM reads WHERE source='demo'")["count"] == 0


@respx.mock
def test_single_heading_html_parses_across_arbitrary_hosts_without_feed_hijack(
    database, monkeypatch
):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )
    listicle_html = b"""<!doctype html>
    <html>
      <head>
        <link rel="alternate" type="application/rss+xml" title="Site Feed" href="/feed/" />
      </head>
      <body>
        <main>
          <h2><a href="https://bookshop.org/p/books/orbital">Orbital</a> by Samantha Harvey</h2>
          <p>Six astronauts orbit Earth over twenty-four hours.</p>
          <h3><a href="/books/dark-star">Dark Star Anthology</a>, edited by Ellen Datlow</h3>
          <p>Stories from deep space.</p>
          <h3><a href="/books/rings">The Rings of Saturn</a> by W. G. Sebald, translated by Michael Hulse (March 14th)</h3>
          <p>A walking tour through Suffolk.</p>
          <h2>Recent Posts</h2>
          <h2>Sort by Price</h2>
        </main>
      </body>
    </html>"""

    unallowlisted_url = "https://magazine.example.test/2026-best-books"
    allowlisted_url = "https://lithub.com/2026-best-books"

    unallowlisted_items = parse_book_items(listicle_html, "text/html", unallowlisted_url)
    allowlisted_items = parse_book_items(listicle_html, "text/html", allowlisted_url)

    assert [
        (item["title"], item["author"], item["description"], item["release_date"])
        for item in unallowlisted_items
    ] == [
        (
            "Orbital",
            "Samantha Harvey",
            "Six astronauts orbit Earth over twenty-four hours.",
            None,
        ),
        (
            "Dark Star Anthology",
            "Ellen Datlow",
            "Stories from deep space.",
            None,
        ),
        (
            "The Rings of Saturn",
            "W. G. Sebald",
            "A walking tour through Suffolk.",
            "2026-03-14",
        ),
    ]
    assert [
        (item["title"], item["author"], item["description"])
        for item in unallowlisted_items
    ] == [
        (item["title"], item["author"], item["description"])
        for item in allowlisted_items
    ]

    def pinned_router(request: httpx.Request) -> httpx.Response:
        host = request.headers.get("host", "")
        path = request.url.path
        if host == "magazine.example.test" and path == "/2026-best-books":
            return httpx.Response(
                200, headers={"content-type": "text/html; charset=utf-8"}, content=listicle_html
            )
        if host == "magazine.example.test" and path == "/feed/":
            raise AssertionError("Feed autodiscovery should not run when HTML already yielded books")
        if host == "landing.example.test" and path == "/":
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                text=(
                    "<html><head>"
                    "<link rel='alternate' type='application/rss+xml' href='/feed/general.xml'/>"
                    "<link rel='alternate' type='application/atom+xml' href='/feed/books.xml'/>"
                    "</head><body><h1>Welcome to Our Newsletter</h1></body></html>"
                ),
            )
        if host == "landing.example.test" and path == "/feed/general.xml":
            return httpx.Response(
                200,
                headers={"content-type": "application/rss+xml"},
                text=(
                    "<?xml version='1.0'?><rss version='2.0'><channel><title>General</title>"
                    "<item><title>Summer Store Hours Update</title>"
                    "<link>https://landing.example.test/hours</link></item>"
                    "</channel></rss>"
                ),
            )
        if host == "landing.example.test" and path == "/feed/books.xml":
            return httpx.Response(
                200,
                headers={"content-type": "application/rss+xml"},
                text=(
                    "<?xml version='1.0'?><rss version='2.0'><channel><title>Books</title>"
                    "<item><title>Piranesi by Susanna Clarke</title>"
                    "<link>https://landing.example.test/books/piranesi</link></item>"
                    "</channel></rss>"
                ),
            )
        return httpx.Response(404)

    respx.get(url__regex=r"^https://93\.184\.216\.34/.*").mock(side_effect=pinned_router)

    preview_listicle = asyncio.run(preview_source(unallowlisted_url, lifecycle="one_time"))
    assert preview_listicle["url"] == unallowlisted_url
    assert preview_listicle["count"] == 3

    preview_landing = asyncio.run(preview_source("https://landing.example.test/"))
    assert preview_landing["url"] == "https://landing.example.test/feed/books.xml"
    assert preview_landing["count"] == 1
    assert preview_landing["sample"][0]["title"] == "Piranesi"
    assert preview_landing["sample"][0]["author"] == "Susanna Clarke"


def test_xml_feed_parser_unescapes_double_encoded_entities_and_extracts_authors_tags_and_covers():
    rss_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"
         xmlns:dc="http://purl.org/dc/elements/1.1/"
         xmlns:content="http://purl.org/rss/1.0/modules/content/"
         xmlns:media="http://search.yahoo.com/mrss/">
      <channel>
        <title>Indie Shelf &amp; Reviews</title>
        <item>
          <title>The Left Hand of Darkness</title>
          <author_name>Ursula K. Le Guin</author_name>
          <book_description>&amp;lt;p&amp;gt;An envoy visits the winter planet Gethen.&amp;lt;/p&amp;gt;</book_description>
          <description>Rated it 5 stars</description>
          <book_large_image_url>https://feeds.bookseller.example/covers/gethen.jpg</book_large_image_url>
          <category>Science Fiction</category>
          <category>Uncategorized</category>
          <isbn>9780441478125</isbn>
          <link>https://feeds.bookseller.example/books/gethen</link>
        </item>
        <item>
          <title>Book Review: Piranesi by Susanna Clarke</title>
          <dc:creator>Staff Reviewer</dc:creator>
          <description>Book Review: Read the full review...</description>
          <content:encoded><![CDATA[<p>Piranesi lives in a boundless House of statues and tides.</p><img src="https://tracker.adnetwork.example/pixel.jpg" /><img src="https://feeds.bookseller.example/covers/piranesi.jpg" />]]></content:encoded>
          <category>Fantasy</category>
          <category>Book Reviews</category>
          <link>https://feeds.bookseller.example/reviews/piranesi</link>
        </item>
        <item>
          <title>Ancillary Justice by Ann Leckie</title>
          <enclosure url="https://covers.openlibrary.org/b/id/8231990-L.jpg" type="image/jpeg" length="24000" />
          <description>&lt;p&gt;A starship AI inhabits a single human body.&lt;/p&gt;</description>
          <category>Space Opera</category>
          <link>https://feeds.bookseller.example/books/ancillary-justice</link>
        </item>
        <item>
          <title>New Suns, edited by Nisi Shawl</title>
          <media:thumbnail url="https://feeds.bookseller.example/covers/new-suns.png" />
          <description>&amp;lt;p&amp;gt;Original speculative fiction by writers of color.&amp;lt;/p&amp;gt;</description>
          <link>https://feeds.bookseller.example/books/new-suns</link>
        </item>
      </channel>
    </rss>"""

    items = parse_book_items(
        rss_xml,
        "application/rss+xml",
        "https://feeds.bookseller.example/rss.xml",
    )
    assert len(items) == 4

    by_title = {item["title"]: item for item in items}
    gethen = by_title["The Left Hand of Darkness"]
    assert gethen["author"] == "Ursula K. Le Guin"
    assert gethen["description"] == "An envoy visits the winter planet Gethen."
    assert "<p>" not in gethen["description"]
    assert gethen["cover_url"] == "https://feeds.bookseller.example/covers/gethen.jpg"
    assert gethen["isbn13"] == "9780441478125"
    assert gethen["genres"] == ["Science Fiction"]

    piranesi = by_title["Piranesi"]
    assert piranesi["author"] == "Susanna Clarke"
    assert piranesi["description"] == "Piranesi lives in a boundless House of statues and tides."
    assert piranesi["cover_url"] == "https://feeds.bookseller.example/covers/piranesi.jpg"
    assert piranesi["genres"] == ["Fantasy"]

    ancillary = by_title["Ancillary Justice"]
    assert ancillary["author"] == "Ann Leckie"
    assert ancillary["description"] == "A starship AI inhabits a single human body."
    assert ancillary["cover_url"] == "https://covers.openlibrary.org/b/id/8231990-L.jpg"

    new_suns = by_title["New Suns"]
    assert new_suns["author"] == "Nisi Shawl"
    assert new_suns["description"] == "Original speculative fiction by writers of color."
    assert new_suns["cover_url"] == "https://feeds.bookseller.example/covers/new-suns.png"


@respx.mock
def test_preview_source_excludes_unresolvable_unknown_authors_and_defers_resolvable_untagged_items(
    database, monkeypatch
):
    sampled_titles = []

    async def unresolved_sample(items):
        sampled_titles.extend(item["title"] for item in items)
        return items

    monkeypatch.setattr(ingestion, "enrich_book_metadata", unresolved_sample)
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )

    untagged_jsonld = b"""<!doctype html><html><head>
      <script type="application/ld+json">
      {
        "@context": "https://schema.org",
        "@graph": [
          {"@type": "Book", "name": "Untagged Orbit", "author": "Clara Vance"},
          {"@type": "Book", "name": "ISBN Only Mystery", "isbn": "9780441172719"},
          {"@type": "Book", "name": "Unresolvable Blog Announcement"}
        ]
      }
      </script>
    </head><body></body></html>"""

    tagged_rss = b"""<?xml version="1.0"?>
    <rss version="2.0"><channel><title>Tagged</title>
      <item>
        <title>Harbor Hearts by Nora Bell</title>
        <category>Romance</category>
        <link>https://publisher.example.test/books/harbor-hearts</link>
      </item>
    </channel></rss>"""

    def pinned_router(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/untagged":
            return httpx.Response(200, headers={"content-type": "text/html"}, content=untagged_jsonld)
        return httpx.Response(200, headers={"content-type": "application/rss+xml"}, content=tagged_rss)

    respx.get(url__regex=r"^https://93\.184\.216\.34/.*").mock(side_effect=pinned_router)

    untagged_preview = asyncio.run(
        preview_source(
            "https://publisher.example.test/untagged",
            {"include_genres": ["Science Fiction"], "exclude_genres": []},
        )
    )
    assert untagged_preview["raw_count"] == 2
    assert untagged_preview["count"] == 0
    assert untagged_preview["untagged_count"] == 2
    assert [item["title"] for item in untagged_preview["sample"]] == [
        "Untagged Orbit",
        "ISBN Only Mystery",
    ]

    tagged_zero_preview = asyncio.run(
        preview_source(
            "https://publisher.example.test/tagged.xml",
            {"include_genres": ["Science Fiction"], "exclude_genres": []},
        )
    )
    assert tagged_zero_preview["raw_count"] == 1
    assert tagged_zero_preview["count"] == 0
    assert tagged_zero_preview["untagged_count"] == 0

    assert sampled_titles == ["Untagged Orbit", "ISBN Only Mystery"]


def test_open_library_and_nytimes_parsers_keep_clean_topical_subjects():
    ol_items = ingestion._parse_open_library(
        {
            "works": [
                {
                    "key": "/works/OL999W",
                    "title": "Archive Heavy Work",
                    "authors": [{"name": "Ada Writer"}],
                    "subject": [
                        "In library",
                        "Accessible book",
                        "Protected DAISY",
                        "Borrowable",
                        "Books to borrow",
                        "Lending library",
                        "Internet Archive",
                        "OverDrive",
                        "Printdisabled",
                        "Space opera",
                        "First contact",
                    ],
                }
            ]
        },
        "https://openlibrary.org/subjects/science_fiction.json",
    )
    assert len(ol_items) == 1
    assert ol_items[0]["genres"] == ["Space opera", "First contact"]

    nyt_items = ingestion._parse_nytimes(
        {
            "results": {
                "lists": [
                    {
                        "books": [
                            {
                                "title": "Chart Book",
                                "author": "Bestseller Author",
                                "description": "Publisher summary.",
                                "list_name": "Combined Print and E-Book Fiction",
                                "amazon_product_url": "https://books.example/chart-book",
                            }
                        ]
                    }
                ]
            }
        },
        "https://api.nytimes.com/svc/books/v3/lists/overview.json",
    )
    assert len(nyt_items) == 1
    assert nyt_items[0]["genres"] == []


def test_jsonld_entity_genres_deduplicate_with_catalog_and_suffixed_audiobooks_survive_genre_filter(
    database, monkeypatch
):
    html_doc = """
    <html><head>
      <script type="application/ld+json">
      {
        "@context": "https://schema.org",
        "@graph": [
          {
            "@type": "Book",
            "name": "Encoded Mystery",
            "author": {"@type": "Person", "name": "Clara Detective"},
            "genre": ["Mystery &amp; Detective", "FICTION / Mystery &amp; Detective / Cozy"]
          },
          {
            "@type": "Audiobook",
            "name": "Greenlights (Unabridged)",
            "author": {"@type": "Person", "name": "Matthew McConaughey"}
          }
        ]
      }
      </script>
    </head><body></body></html>
    """
    parsed = ingestion.parse_book_items(
        html_doc.encode("utf-8"),
        "text/html",
        "https://publisher.example/list",
    )
    by_title = {item["title"]: item for item in parsed}
    assert by_title["Encoded Mystery"]["genres"] == [
        "Mystery & Detective",
        "Fiction",
        "Cozy",
    ]
    assert by_title["Greenlights (Unabridged)"]["genres"] == []

    queried_titles: list[tuple[str, str]] = []

    async def fake_resolve(title, author, *_args, **_kwargs):
        queried_titles.append((title, author))
        if title.startswith("Encoded Mystery"):
            return {
                "cover_url": "https://covers.openlibrary.org/b/id/111-L.jpg",
                "description": "A cozy village detective novel.",
                "release_date": "2024-04-01",
                "date_kind": "day",
                "genres": ["Mystery & Detective", "Cozy"],
                "provider": "openlibrary",
                "provider_id": "/works/OLMYSTERY",
                "work_id": "/works/OLMYSTERY",
                "title_match": 1.0,
                "author_match": 1.0,
            }
        if title == "Greenlights (Unabridged)":
            return {
                "cover_url": "https://covers.openlibrary.org/b/id/222-L.jpg",
                "description": "Memoir by Matthew McConaughey.",
                "release_date": "2020-10-20",
                "date_kind": "day",
                "genres": ["Biography", "Memoir"],
                "provider": "openlibrary",
                "provider_id": "/works/OLGREEN",
                "work_id": "/works/OLGREEN",
                "title_match": 1.0,
                "author_match": 1.0,
            }
        return {}

    monkeypatch.setattr("afterword_engine.ingestion.resolve_book_metadata", fake_resolve)
    enriched = asyncio.run(ingestion.enrich_book_metadata(parsed))
    enriched_by_title = {item["title"]: item for item in enriched}

    assert enriched_by_title["Encoded Mystery"]["genres"] == [
        "Mystery & Detective",
        "Fiction",
        "Cozy",
    ]
    filtered_bio = ingestion.filter_source_items(enriched, {"include_genres": "Biography"})
    assert [item["title"] for item in filtered_bio] == ["Greenlights (Unabridged)"]


def test_lossless_arbitrary_imported_fractional_ratings_and_zero_conflict_preservation(database):
    from afterword_engine.main import reading_history_scores

    client = TestClient(app, headers=authenticated_headers())

    with transaction() as con:
        con.execute("DELETE FROM reads")
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM goodreads_shelf_items")
        con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source) VALUES(?, ?, ?, ?, ?)",
            ("Manual Rated Classic", "Walter M. Miller, Jr.", 5, "2024-01-10", "manual"),
        )
        con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source) VALUES(?, ?, ?, ?, ?)",
            ("Updated Rating Book", "Robert Jordan", 2, "2024-01-11", "manual"),
        )
        source_id = con.execute("SELECT id FROM sources WHERE is_default=1 LIMIT 1").fetchone()[0]
        existing_cid = con.execute(
            "INSERT INTO candidates(title,author,genres,description,score,status,source_id,normalized_key) "
            "VALUES('Arbitrary Decimal Import','Writer Two','[\"fiction\"]','Imported decimal work.',50,'saved',?,?)",
            (source_id, "arbitrary decimal import::writer two"),
        ).lastrowid
        new_cid = con.execute(
            "INSERT INTO candidates(title,author,genres,description,score,status,source_id,normalized_key) "
            "VALUES('Fresh Candidate','Writer Three','[\"fiction\"]','Unread candidate.',50,'saved',?,?)",
            (source_id, "fresh candidate::writer three"),
        ).lastrowid
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.95,metadata_confidence=1.0 "
            "WHERE candidate_id IN (?,?)",
            (existing_cid, new_cid),
        )

    # Arbitrary valid imported fractional values in (0, 5] (including <0.25 and non-quarter decimals)
    # are ingested losslessly, while 0 maps to None and preserves existing ratings on conflict.
    payload = (
        "Title,Authors,Read Status,Last Date Read,Star Rating\n"
        '"Manual Rated Classic","Walter M. Miller, Jr.",read,2024/02/05,0\n'
        '"Updated Rating Book","Robert Jordan",read,2024/02/06,3.75\n'
        '"Tiny Star","Writer One",read,2024/03/01,0.1\n'
        '"Arbitrary Decimal Import","Writer Two",read,2024/03/05,3.33\n'
        '"Goodreads Custom Decimal","Writer Four",read,2024/03/08,4.3\n'
    ).encode("utf-8")

    assert import_csv(payload) == {"imported": 5, "source": "storygraph_csv"}

    imported_rows = {
        item["title"]: item
        for item in rows("SELECT id, title, rating, read_at FROM reads ORDER BY id")
    }
    assert imported_rows["Manual Rated Classic"]["rating"] == 5.0
    assert imported_rows["Updated Rating Book"]["rating"] == 3.75
    assert imported_rows["Tiny Star"]["rating"] == pytest.approx(0.1)
    assert imported_rows["Arbitrary Decimal Import"]["rating"] == pytest.approx(3.33)
    assert imported_rows["Goodreads Custom Decimal"]["rating"] == pytest.approx(4.3)

    # GET /api/reading-history and date-only PUT preserve arbitrary imported fractional values losslessly.
    arb_id = int(imported_rows["Arbitrary Decimal Import"]["id"])
    history_items = {item["id"]: item for item in client.get("/api/reading-history").json()}
    assert history_items[arb_id]["rating"] == pytest.approx(3.33)

    date_only = client.put(
        f"/api/reading-history/{arb_id}",
        json={"read_at": "2024-04-01"},
    )
    assert date_only.status_code == 200
    assert date_only.json()["rating"] == pytest.approx(3.33)
    assert date_only.json()["read_at"] == "2024-04-01"

    # Unrated Mark Read on an already-present imported read preserves 3.33, while explicit rating=None clears it.
    preserved_mark = client.post(f"/api/recommendations/{existing_cid}/read", json={})
    assert preserved_mark.status_code == 200
    assert preserved_mark.json()["already_present"] is True
    assert preserved_mark.json()["rating"] == pytest.approx(3.33)

    # Interactive Mark Read and history PUT both accept 0.25 steps and reject non-quarter decimals.
    for invalid_step in (0.1, 3.33, 4.3, 0, 5.25):
        assert client.post(f"/api/recommendations/{new_cid}/read", json={"rating": invalid_step}).status_code == 422
        assert client.put(f"/api/reading-history/{arb_id}", json={"rating": invalid_step}).status_code == 422
    assert client.post(f"/api/recommendations/{new_cid}/read", json={"rating": ""}).status_code == 400

    quarter_mark = client.post(f"/api/recommendations/{new_cid}/read", json={"rating": 4.25})
    assert quarter_mark.status_code == 200
    assert quarter_mark.json()["rating"] == 4.25

    # Scoring and reading_history_scores include arbitrary imported fractional reads in (0, 5].
    asyncio.run(score_all())
    scored_history = asyncio.run(reading_history_scores(offset=0, limit=20))
    assert len(scored_history) == 6
    assert all(entry["algorithm_score"] is not None for entry in scored_history)

    # Out-of-bounds CSV ratings (<0 or >5) still fail closed and roll back.
    for bad_csv_rating in ("-0.25", "5.5"):
        bad_csv = (
            "Title,Authors,Read Status,Star Rating\n"
            f"Out Of Range,Writer Five,read,{bad_csv_rating}\n"
        ).encode("utf-8")
        with pytest.raises(ValueError, match="CSV row 2.*Out Of Range.*No books were imported"):
            import_csv(bad_csv)


def test_sub_one_star_storygraph_dislikes_enter_scoring_era_history_scores_and_replay_with_whole_star_parity(
    database,
):
    from pathlib import Path
    import sys
    from afterword_engine.embeddings import content_hash, get_embedder
    from afterword_engine.main import _rated_ranking_metadata, reading_history_scores
    from afterword_engine.publication_era_signal import _rating as era_rating
    from afterword_engine.ranking import rank_candidates
    from afterword_engine.scoring import document, score_all

    scripts_dir = str(Path(__file__).resolve().parents[1] / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import evaluate_ranking

    # 1. Whole-star parity check: rank_candidates produces identical scores and 1-2★ explanation.
    whole_reads = [
        {"id": 1, "title": "Loved Space Opera", "author": "Star Author", "rating": 5, "read_at": "2025-01-01"},
        {"id": 2, "title": "Disliked Noir", "author": "Noir Author", "rating": 1, "read_at": "2025-01-02"},
        {"id": 3, "title": "Neutral Mystery", "author": "Mid Author", "rating": 3, "read_at": "2025-01-03"},
    ]
    read_vecs = [
        [1.0, 0.0, 0.0],
        [0.0, 1.0, 0.0],
        [0.0, 0.0, 1.0],
    ]
    cand = [{"id": 10, "title": "Another Noir", "author": "Other Writer", "source_weight": 1.0}]
    cand_vecs = [[0.0, 0.98, 0.02]]
    whole_ranked = rank_candidates(whole_reads, read_vecs, cand, cand_vecs)[0]
    assert "Reduced: similar to a 1–2★ book — Disliked Noir" in whole_ranked["explanation"]

    # Grounded <1★ neighbor explanation for sub-1-star negative neighbors.
    sub_reads = [
        whole_reads[0],
        {**whole_reads[1], "rating": 0.5},
        whole_reads[2],
    ]
    sub_ranked = rank_candidates(sub_reads, read_vecs, cand, cand_vecs)[0]
    assert "Reduced: similar to a 0.5★ book — Disliked Noir" in sub_ranked["explanation"]
    assert all("1–2★" not in reason for reason in sub_ranked["explanation"])

    # Verify >30-point disliked-author score inflation is removed when 0.25, 0.5, 0.75 dislikes are retained.
    anchor_reads = [
        {"id": 1, "title": "Early Hit", "author": "Disliked Author", "rating": 4.5, "read_at": "2025-01-01"},
        *[
            {"id": i, "title": f"Loved Sci-Fi {i}", "author": f"Great Author {i}", "rating": 5.0, "read_at": f"2025-01-0{i}"}
            for i in range(2, 6)
        ],
    ]
    sub_one_dislikes = [
        {"id": 10 + i, "title": f"Bad Sci-Fi {i}", "author": "Disliked Author", "rating": r, "read_at": f"2025-02-0{i + 1}"}
        for i, r in enumerate([0.25, 0.5, 0.75])
    ]
    same_topic_vecs = [[0.6, 0.8, 0.0], *([[1.0, 0.0, 0.0]] * 4)]
    dislike_vecs = [[0.0, 1.0, 0.0]] * len(sub_one_dislikes)
    inflated_cand = [{"id": 77, "title": "Next Book", "author": "Disliked Author", "source_weight": 1.0}]
    inflated_without_sub_one = rank_candidates(anchor_reads, same_topic_vecs, inflated_cand, [[0.0, 1.0, 0.0]])[0]["score"]
    corrected_with_sub_one = rank_candidates(
        anchor_reads + sub_one_dislikes,
        same_topic_vecs + dislike_vecs,
        inflated_cand,
        [[0.0, 1.0, 0.0]],
    )[0]["score"]
    assert inflated_without_sub_one - corrected_with_sub_one > 30.0

    # 2. End-to-end StoryGraph import of 0.25, 0.5, 0.75 dislikes penalizes the disliked author in score_all.
    with transaction() as con:
        con.execute("DELETE FROM reads")
        con.execute("DELETE FROM candidates")
        source_id = con.execute("SELECT id FROM sources WHERE is_default=1 LIMIT 1").fetchone()[0]
        cid = con.execute(
            "INSERT INTO candidates(title,author,genres,description,score,status,source_id,normalized_key) "
            "VALUES('New Flop','Disliked Author','[\"fiction\"]','Another book by the disliked author.',50,'recommended',?,?)",
            (source_id, "new flop::disliked author"),
        ).lastrowid
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.95,metadata_confidence=1.0 "
            "WHERE candidate_id=?",
            (cid,),
        )

    baseline_csv = (
        "Title,Authors,Read Status,Last Date Read,Star Rating\n"
        "Loved Anchor 1,Beloved Writer A,read,2025/01/01,5.0\n"
        "Loved Anchor 2,Beloved Writer B,read,2025/01/02,5.0\n"
        "Loved Anchor 3,Beloved Writer C,read,2025/01/03,4.75\n"
        "Loved Anchor 4,Beloved Writer D,read,2025/01/04,5.0\n"
        "Loved Anchor 5,Beloved Writer E,read,2025/01/05,4.75\n"
    ).encode("utf-8")
    import_csv(baseline_csv)
    asyncio.run(score_all())
    unpenalized_score = row("SELECT score FROM candidates WHERE id=?", (cid,))["score"]

    dislikes_csv = (
        "Title,Authors,Read Status,Last Date Read,Star Rating\n"
        "New Flop Prequel,Disliked Author,read,2025/02/01,0.25\n"
        "Another Flop by Author,Disliked Author,read,2025/02/02,0.5\n"
        "Third Flop by Author,Disliked Author,read,2025/02/03,0.75\n"
    ).encode("utf-8")
    assert import_csv(dislikes_csv) == {"imported": 3, "source": "storygraph_csv"}

    # All 3 sub-1-star dislikes are included in era signal, _rated_ranking_metadata, score_all, and reading_history_scores.
    all_reads = rows("SELECT * FROM reads ORDER BY id")
    assert [era_rating(r) for r in all_reads] == [5.0, 5.0, 4.75, 5.0, 4.75, 0.25, 0.5, 0.75]
    assert len(_rated_ranking_metadata()) == 8

    asyncio.run(score_all())
    penalized = row("SELECT score, explanation FROM candidates WHERE id=?", (cid,))
    assert penalized["score"] < unpenalized_score - 12.0
    assert "Reduced: you rated books by this author poorly" in penalized["explanation"]

    history_scores = asyncio.run(reading_history_scores(offset=0, limit=20))
    assert len(history_scores) == 8
    assert all(entry["algorithm_score"] is not None for entry in history_scores)

    # Verify evaluate_ranking.prepare retains 0.25, 0.5, and 0.75 reads without dropping them as unrated.
    embedder = get_embedder("local", "local-hash-v1", "", "")
    synth_reads = []
    synth_embeddings = []
    vec_bytes = np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32).tobytes()
    for idx in range(1, 105):
        rating_val = [0.25, 0.5, 0.75, 4.5][idx % 4]
        item = {
            "id": idx,
            "title": f"Chrono Book {idx}",
            "author": f"Chrono Author {idx}",
            "rating": rating_val,
            "read_at": f"2024-{(idx % 12) + 1:02d}-{(idx % 28) + 1:02d}",
            "genres": "[]",
            "description": "",
        }
        synth_reads.append(item)
        synth_embeddings.append(
            {
                "entity_type": "read",
                "entity_id": idx,
                "backend": embedder.name,
                "model": embedder.model,
                "dimensions": 4,
                "content_hash": content_hash(document(item)),
                "vector": vec_bytes,
            }
        )
    prepared_records, _, excluded = evaluate_ranking.prepare(
        {"reads": synth_reads, "read_metadata": [], "embeddings": synth_embeddings},
        embedder.name,
        embedder.model,
    )
    assert excluded["unrated"] == 0
    assert len(prepared_records) == 104


@respx.mock
def test_fetch_bytes_tracks_final_and_consecutive_permanent_redirect_urls(monkeypatch):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))
        ],
    )
    xml_body = '<?xml version="1.0"?><rss version="2.0"><channel></channel></rss>'

    # 301 -> 308: both hops are permanent, so permanent_url reaches the final URL.
    respx.get("https://93.184.216.34/perm-start").mock(
        return_value=httpx.Response(
            301, headers={"location": "https://step1.example.test/perm-mid"}
        )
    )
    respx.get("https://93.184.216.34/perm-mid").mock(
        return_value=httpx.Response(
            308, headers={"location": "https://final.example.test/perm-end"}
        )
    )
    respx.get("https://93.184.216.34/perm-end").mock(
        return_value=httpx.Response(
            200, text=xml_body, headers={"content-type": "application/rss+xml"}
        )
    )

    two_tuple = asyncio.run(fetch_bytes("https://start.example.test/perm-start"))
    assert len(two_tuple) == 2

    three_tuple = asyncio.run(
        fetch_bytes("https://start.example.test/perm-start", return_url=True)
    )
    assert len(three_tuple) == 3
    assert three_tuple[2] == "https://final.example.test/perm-end"

    _, _, final_url, permanent_url = asyncio.run(
        fetch_bytes(
            "https://start.example.test/perm-start", return_permanent_url=True
        )
    )
    assert final_url == "https://final.example.test/perm-end"
    assert permanent_url == "https://final.example.test/perm-end"

    # 301 -> 302: permanent_url stops at the 301 target while final_url reaches the 302 target.
    respx.get("https://93.184.216.34/mixed-start").mock(
        return_value=httpx.Response(
            301, headers={"location": "https://canonical.example.test/mixed-mid"}
        )
    )
    respx.get("https://93.184.216.34/mixed-mid").mock(
        return_value=httpx.Response(
            302, headers={"location": "https://edge.example.test/mixed-end"}
        )
    )
    respx.get("https://93.184.216.34/mixed-end").mock(
        return_value=httpx.Response(
            200, text=xml_body, headers={"content-type": "application/rss+xml"}
        )
    )
    _, _, mixed_final, mixed_perm = asyncio.run(
        fetch_bytes(
            "https://start.example.test/mixed-start", return_permanent_url=True
        )
    )
    assert mixed_final == "https://edge.example.test/mixed-end"
    assert mixed_perm == "https://canonical.example.test/mixed-mid"

    # 307 -> 301: once a temporary hop occurs, later 301 hops do not advance permanent_url.
    respx.get("https://93.184.216.34/temp-first").mock(
        return_value=httpx.Response(
            307, headers={"location": "https://temp.example.test/after-307"}
        )
    )
    respx.get("https://93.184.216.34/after-307").mock(
        return_value=httpx.Response(
            301, headers={"location": "https://later-perm.example.test/final"}
        )
    )
    respx.get("https://93.184.216.34/final").mock(
        return_value=httpx.Response(
            200, text=xml_body, headers={"content-type": "application/rss+xml"}
        )
    )
    _, _, temp_final, temp_perm = asyncio.run(
        fetch_bytes(
            "https://start.example.test/temp-first", return_permanent_url=True
        )
    )
    assert temp_final == "https://later-perm.example.test/final"
    assert temp_perm == "https://start.example.test/temp-first"


@respx.mock
def test_cover_host_matching_supports_www_and_feed_urls_while_rejecting_trackers_and_cross_tenants():
    # Bare <-> www multi-label domain equivalence.
    assert (
        safe_cover_url(
            "https://www.bookseller.example/covers/dune.jpg#frag",
            "https://bookseller.example/books/dune",
        )
        == "https://www.bookseller.example/covers/dune.jpg"
    )
    assert (
        safe_cover_url(
            "https://bookseller.example/covers/dune.jpg",
            "https://www.bookseller.example/books/dune",
        )
        == "https://bookseller.example/covers/dune.jpg"
    )

    # External item link + feed-hosted cover succeeds when feed_url is provided.
    assert (
        safe_cover_url(
            "https://www.newsletter.example/assets/cover.jpg",
            "https://bookshop.org/p/books/some-book",
            "https://newsletter.example/feed.xml",
        )
        == "https://www.newsletter.example/assets/cover.jpg"
    )
    assert (
        fallback_cover_url(
            "Some Book",
            "Jane Writer",
            "https://www.newsletter.example/assets/cover.jpg",
            "https://bookshop.org/p/books/some-book",
            "https://newsletter.example/feed.xml",
        )
        == "https://www.newsletter.example/assets/cover.jpg"
    )

    # Trackers, cross-tenant subdomains, single-label hosts, and IP literals are rejected.
    assert (
        safe_cover_url(
            "https://tracker.adnetwork.example/pixel.jpg",
            "https://bookseller.example/books/dune",
            "https://newsletter.example/feed.xml",
        )
        == ""
    )
    assert (
        safe_cover_url(
            "https://other.substack.com/image/cover.jpg",
            "https://author.substack.com/p/review",
            "https://substack.com/feed",
        )
        == ""
    )
    assert (
        safe_cover_url(
            "https://www.localhost/cover.jpg",
            "https://localhost/books/1",
        )
        == ""
    )
    assert (
        safe_cover_url(
            "https://www.com/cover.jpg",
            "https://com/books/1",
        )
        == ""
    )
    assert (
        safe_cover_url(
            "https://www.93.184.216.34/cover.jpg",
            "https://93.184.216.34/books/1",
        )
        == ""
    )

    for host in ("localhost", "books.local", "127.0.0.1", "[::1]"):
        assert safe_cover_url(f"https://{host}/cover.jpg", f"https://{host}/books/1") == ""

    # resolve_book_metadata preserves a feed-hosted cover when catalog lookups return empty.
    respx.get(OPEN_LIBRARY_SEARCH).mock(
        return_value=httpx.Response(200, json={"docs": []})
    )
    respx.get(GOOGLE_BOOKS_SEARCH).mock(
        return_value=httpx.Response(200, json={"items": []})
    )
    resolved = asyncio.run(
        resolve_book_metadata(
            "The Dispossessed",
            "Ursula K. Le Guin",
            "https://www.newsletter.example/covers/dispossessed.jpg",
            "https://bookshop.org/p/books/the-dispossessed",
            feed_url="https://newsletter.example/feed.xml",
        )
    )
    assert (
        resolved["cover_url"]
        == "https://www.newsletter.example/covers/dispossessed.jpg"
    )

    # JSON Feed covers are scoped to the feed host, including its www alias.
    json_feed = json.dumps(
        {
            "version": "https://jsonfeed.org/version/1.1",
            "title": "Curated Reads",
            "home_page_url": "https://magazine.example/books/",
            "feed_url": "https://magazine.example/books.json",
            "items": [
                {
                    "id": "1",
                    "title": "Piranesi by Susanna Clarke",
                    "url": "https://bookshop.org/p/books/piranesi",
                    "image": "https://www.magazine.example/images/piranesi.jpg",
                },
                {
                    "id": "2",
                    "title": " Jonathan Strange & Mr Norrell by Susanna Clarke",
                    "url": "https://retailer.example/books/strange-norrell",
                    "banner_image": "https://www.retailer.example/covers/strange.jpg",
                },
            ],
        }
    ).encode("utf-8")
    parsed_items = parse_book_items(
        json_feed,
        "application/feed+json",
        "https://magazine.example/books.json",
    )
    assert [item["cover_url"] for item in parsed_items] == [
        "https://www.magazine.example/images/piranesi.jpg",
        "",
    ]
    parsed_without_source_url = parse_book_items(
        json_feed,
        "application/feed+json",
        "",
    )
    assert [item["cover_url"] for item in parsed_without_source_url] == [
        "https://www.magazine.example/images/piranesi.jpg",
        "",
    ]


@respx.mock
def test_redirected_feeds_propagate_canonical_urls_and_preserve_covers_across_preview_scan_and_serving(
    database, monkeypatch
):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))
        ],
    )

    def open_library_without_cover(request):
        query_text = " ".join(
            value
            for values in parse_qs(request.url.query.decode("utf-8")).values()
            for value in values
        ).lower()
        if "memory called empire" in query_text:
            return httpx.Response(
                200,
                json={
                    "docs": [
                        {
                            "key": "/works/OL20090884W",
                            "title": "A Memory Called Empire",
                            "author_name": ["Arkady Martine"],
                            "first_publish_year": 2019,
                            "subject": ["Science fiction"],
                        }
                    ]
                },
            )
        if "desolation called peace" in query_text:
            return httpx.Response(
                200,
                json={
                    "docs": [
                        {
                            "key": "/works/OL21636496W",
                            "title": "A Desolation Called Peace",
                            "author_name": ["Arkady Martine"],
                            "first_publish_year": 2021,
                            "subject": ["Science fiction"],
                        }
                    ]
                },
            )
        return httpx.Response(200, json={"docs": []})

    respx.get(OPEN_LIBRARY_SEARCH).mock(side_effect=open_library_without_cover)
    respx.get(GOOGLE_BOOKS_SEARCH).mock(
        return_value=httpx.Response(200, json={"items": []})
    )

    # 1. HTTP 301 permanent redirect with relative links, www covers, and an external retailer item link.
    respx.get("https://93.184.216.34/old-feed.xml").mock(
        return_value=httpx.Response(
            301, headers={"location": "https://publisher.example.test/feeds/books.xml#top"}
        )
    )
    respx.get("https://93.184.216.34/feeds/books.xml").mock(
        return_value=httpx.Response(
            200,
            text="""<?xml version="1.0" encoding="UTF-8"?>
            <rss version="2.0">
              <channel>
                <title>Publisher Dispatches</title>
                <item>
                  <title>A Memory Called Empire by Arkady Martine</title>
                  <link>/titles/memory-called-empire</link>
                  <description>An ambassador arrives at the heart of an interstellar empire in crisis.</description>
                  <enclosure url="https://www.publisher.example.test/covers/empire.jpg" type="image/jpeg" />
                </item>
                <item>
                  <title>A Desolation Called Peace by Arkady Martine</title>
                  <link>https://bookshop.org/p/books/desolation-called-peace</link>
                  <description>A first-contact sequel on the edge of Teixcalaanli space.</description>
                  <enclosure url="https://www.publisher.example.test/covers/peace.jpg" type="image/jpeg" />
                </item>
              </channel>
            </rss>""",
            headers={"content-type": "application/rss+xml"},
        )
    )

    preview_301 = asyncio.run(preview_source("https://legacy.example.test/old-feed.xml"))
    assert preview_301["url"] == "https://publisher.example.test/feeds/books.xml"
    assert preview_301["count"] == 2
    assert (
        preview_301["sample"][0]["source_url"]
        == "https://publisher.example.test/titles/memory-called-empire"
    )
    assert (
        preview_301["sample"][0]["cover_url"]
        == "https://www.publisher.example.test/covers/empire.jpg"
    )
    assert (
        preview_301["sample"][1]["source_url"]
        == "https://bookshop.org/p/books/desolation-called-peace"
    )
    assert (
        preview_301["sample"][1]["cover_url"]
        == "https://www.publisher.example.test/covers/peace.jpg"
    )

    with transaction() as con:
        con.execute("UPDATE sources SET enabled=0")
        con.execute("DELETE FROM candidates")
        source_301_id = con.execute(
            "INSERT INTO sources(name, url, kind, enabled, is_default) VALUES(?, ?, 'web', 1, 0)",
            ("Publisher 301", "https://legacy.example.test/old-feed.xml"),
        ).lastrowid

    job_res = asyncio.run(handle_job(f"source:{source_301_id}"))
    assert job_res["collected"] == 2
    stored_301 = row("SELECT * FROM sources WHERE id=?", (source_301_id,))
    assert stored_301["url"] == "https://publisher.example.test/feeds/books.xml"
    assert stored_301["last_status"] == "ok:2"
    assert stored_301["last_scanned_at"] is not None
    assert stored_301["last_attempted_at"] is not None
    assert (
        row(
            "SELECT COUNT(*) count FROM jobs WHERE kind=? AND status='queued'",
            (f"source:{source_301_id}",),
        )["count"]
        == 0
    )

    headers = authenticated_headers()
    with TestClient(app) as client:
        recs_resp = client.get("/api/recommendations?limit=10", headers=headers)
        assert recs_resp.status_code == 200
        recs_by_title = {item["title"]: item for item in recs_resp.json()}
        assert (
            recs_by_title["A Memory Called Empire"]["cover_url"]
            == "https://www.publisher.example.test/covers/empire.jpg"
        )
        assert (
            recs_by_title["A Desolation Called Peace"]["cover_url"]
            == "https://www.publisher.example.test/covers/peace.jpg"
        )
        digest_candidate_ids = [
            recs_by_title["A Memory Called Empire"]["id"],
            recs_by_title["A Desolation Called Peace"]["id"],
        ]
        with transaction() as con:
            con.execute(
                "INSERT INTO notification_deliveries ("
                "id, period_key, channel, status, recipient, candidate_ids, attempts, sent_at"
                ") VALUES ('deliv-redirect-w49', '2026-W49', 'discord', 'sent', 'webhook', ?, 1, CURRENT_TIMESTAMP)",
                (json.dumps(digest_candidate_ids),),
            )
        digest_resp = client.get(
            "/api/digest/review", params={"period": "2026-W49"}, headers=headers
        )
        assert digest_resp.status_code == 200
        digest_payload = digest_resp.json()
        assert digest_payload["found"] is True
        assert digest_payload["recommendation_run_id"]
        digest_by_title = {item["title"]: item for item in digest_payload["items"]}
        assert (
            digest_by_title["A Desolation Called Peace"]["cover_url"]
            == "https://www.publisher.example.test/covers/peace.jpg"
        )

    # 2. HTTP 308 permanent redirect promotes sources.url as well.
    respx.get("https://93.184.216.34/moved-308.xml").mock(
        return_value=httpx.Response(
            308, headers={"location": "https://permanent308.example.test/atom.xml"}
        )
    )
    respx.get("https://93.184.216.34/atom.xml").mock(
        return_value=httpx.Response(
            200,
            text="""<?xml version="1.0" encoding="UTF-8"?>
            <feed xmlns="http://www.w3.org/2005/Atom">
              <title>308 Books</title>
              <entry>
                <title>Ancillary Justice</title>
                <author><name>Ann Leckie</name></author>
                <link rel="alternate" href="/books/ancillary-justice" />
                <summary>A starship AI inhabiting a single human body seeks justice.</summary>
              </entry>
            </feed>""",
            headers={"content-type": "application/atom+xml"},
        )
    )
    with transaction() as con:
        source_308_id = con.execute(
            "INSERT INTO sources(name, url, kind, enabled, is_default) VALUES(?, ?, 'web', 1, 0)",
            ("Publisher 308", "https://old308.example.test/moved-308.xml"),
        ).lastrowid
    asyncio.run(handle_job(f"source:{source_308_id}"))
    assert (
        row("SELECT url FROM sources WHERE id=?", (source_308_id,))["url"]
        == "https://permanent308.example.test/atom.xml"
    )

    # 3. HTTP 302 and 307 temporary redirects parse against final_url but keep original url.
    for status_code, slug, title in (
        (302, "temp-302", "Children of Time"),
        (307, "temp-307", "Children of Ruin"),
    ):
        respx.get(f"https://93.184.216.34/{slug}.xml").mock(
            return_value=httpx.Response(
                status_code,
                headers={"location": f"https://cdn-{slug}.example.test/live/feed.xml"},
            )
        )
        respx.get("https://93.184.216.34/live/feed.xml").mock(
            return_value=httpx.Response(
                200,
                text=f"""<?xml version="1.0" encoding="UTF-8"?>
                <rss version="2.0"><channel><title>Temp Feed</title>
                  <item>
                    <title>{title} by Adrian Tchaikovsky</title>
                    <link>/books/{slug}</link>
                    <description>Far-future evolution aboard a terraformed world.</description>
                    <enclosure url="https://cdn-{slug}.example.test/covers/{slug}.jpg" type="image/jpeg" />
                  </item>
                </channel></rss>""",
                headers={"content-type": "application/rss+xml"},
            )
        )
        orig_temp_url = f"https://short.example.test/{slug}.xml"
        temp_preview = asyncio.run(preview_source(orig_temp_url))
        assert temp_preview["url"] == orig_temp_url
        assert (
            temp_preview["sample"][0]["source_url"]
            == f"https://cdn-{slug}.example.test/books/{slug}"
        )
        assert (
            temp_preview["sample"][0]["cover_url"]
            == f"https://cdn-{slug}.example.test/covers/{slug}.jpg"
        )
        with transaction() as con:
            temp_id = con.execute(
                "INSERT INTO sources(name, url, kind, enabled, is_default) VALUES(?, ?, 'web', 1, 0)",
                (f"Temp {status_code}", orig_temp_url),
            ).lastrowid
        asyncio.run(handle_job(f"source:{temp_id}"))
        assert row("SELECT url FROM sources WHERE id=?", (temp_id,))["url"] == orig_temp_url

    # 4. Mixed 301 -> 302 chain persists only the 301 canonical URL while parsing the 302 response.
    respx.get("https://93.184.216.34/chain-start.xml").mock(
        return_value=httpx.Response(
            301, headers={"location": "https://canonical-chain.example.test/rss.xml"}
        )
    )
    respx.get("https://93.184.216.34/rss.xml").mock(
        return_value=httpx.Response(
            302, headers={"location": "https://mirror-edge.example.test/current/rss.xml"}
        )
    )
    respx.get("https://93.184.216.34/current/rss.xml").mock(
        return_value=httpx.Response(
            200,
            text="""<?xml version="1.0" encoding="UTF-8"?>
            <rss version="2.0"><channel><title>Mixed Chain</title>
              <item>
                <title>Blindsight by Peter Watts</title>
                <link>/books/blindsight</link>
                <description>First contact with a radically non-conscious alien intelligence.</description>
                <enclosure url="https://mirror-edge.example.test/covers/blindsight.jpg" type="image/jpeg" />
              </item>
            </channel></rss>""",
            headers={"content-type": "application/rss+xml"},
        )
    )
    chain_preview = asyncio.run(preview_source("https://old-chain.example.test/chain-start.xml"))
    assert chain_preview["url"] == "https://canonical-chain.example.test/rss.xml"
    assert (
        chain_preview["sample"][0]["source_url"]
        == "https://mirror-edge.example.test/books/blindsight"
    )
    assert (
        chain_preview["sample"][0]["cover_url"]
        == "https://mirror-edge.example.test/covers/blindsight.jpg"
    )
    with transaction() as con:
        chain_id = con.execute(
            "INSERT INTO sources(name, url, kind, enabled, is_default) VALUES(?, ?, 'web', 1, 0)",
            ("Mixed Chain", "https://old-chain.example.test/chain-start.xml"),
        ).lastrowid
    asyncio.run(handle_job(f"source:{chain_id}"))
    assert (
        row("SELECT url FROM sources WHERE id=?", (chain_id,))["url"]
        == "https://canonical-chain.example.test/rss.xml"
    )

    # 5. HTML autodiscovery promotes the discovered feed URL (stopping before any 302 hop on the feed).
    respx.get("https://93.184.216.34/home").mock(
        return_value=httpx.Response(
            301, headers={"location": "https://www.indiepress.example.test/news/"}
        )
    )
    respx.get("https://93.184.216.34/news/").mock(
        return_value=httpx.Response(
            200,
            text="""<html><head>
              <link rel="alternate" type="application/rss+xml" href="/feeds/catalog.xml" />
            </head><body><p>Welcome to Indie Press.</p></body></html>""",
            headers={"content-type": "text/html; charset=utf-8"},
        )
    )
    respx.get("https://93.184.216.34/feeds/catalog.xml").mock(
        return_value=httpx.Response(
            302, headers={"location": "https://temp-cdn.example.test/indie/catalog.xml"}
        )
    )
    respx.get("https://93.184.216.34/indie/catalog.xml").mock(
        return_value=httpx.Response(
            200,
            text="""<?xml version="1.0" encoding="UTF-8"?>
            <rss version="2.0"><channel><title>Indie Catalog</title>
              <item>
                <title>The Spear Cuts Through Water by Simon Jimenez</title>
                <link>/books/spear-cuts</link>
                <description>A mythic fantasy told across nested frames of oral storytelling.</description>
              </item>
            </channel></rss>""",
            headers={"content-type": "application/rss+xml"},
        )
    )
    with transaction() as con:
        discover_id = con.execute(
            "INSERT INTO sources(name, url, kind, enabled, is_default) VALUES(?, ?, 'web', 1, 0)",
            ("Indie Press", "https://indiepress.example.test/home"),
        ).lastrowid
    asyncio.run(handle_job(f"source:{discover_id}"))
    assert (
        row("SELECT url FROM sources WHERE id=?", (discover_id,))["url"]
        == "https://www.indiepress.example.test/feeds/catalog.xml"
    )


@respx.mock
def test_scan_source_url_promotion_enforces_security_uniqueness_rewrite_and_concurrency_guardrails(
    database, monkeypatch
):
    dns_map: dict[str, str] = {}

    def dynamic_getaddrinfo(host, port, *args, **kwargs):
        normalized = host.lower().rstrip(".")
        ip = dns_map.get(normalized, "93.184.216.34")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]

    monkeypatch.setattr(socket, "getaddrinfo", dynamic_getaddrinfo)
    respx.get(OPEN_LIBRARY_SEARCH).mock(
        return_value=httpx.Response(200, json={"docs": []})
    )
    respx.get(GOOGLE_BOOKS_SEARCH).mock(
        return_value=httpx.Response(200, json={"items": []})
    )

    with transaction() as con:
        con.execute("UPDATE sources SET enabled=0")
        con.execute("DELETE FROM candidates")

    # 1. SSRF redirect hop to loopback is blocked at fetch time; post-fetch rebind fails validate_public_url
    # in _finalize_scanned_source_items while keeping the original URL and saving parsed books.
    dns_map["private-hop.example.test"] = "127.0.0.1"
    respx.get("https://93.184.216.34/ssrf-hop.xml").mock(
        return_value=httpx.Response(
            301, headers={"location": "https://private-hop.example.test/internal.xml"}
        )
    )
    with pytest.raises(ValueError, match="Private, loopback, and link-local"):
        asyncio.run(preview_source("https://public.example.test/ssrf-hop.xml"))

    respx.get("https://93.184.216.34/rebind-start.xml").mock(
        return_value=httpx.Response(
            301, headers={"location": "https://rebind-target.example.test/feed.xml"}
        )
    )

    def flip_rebind_after_fetch(_request):
        dns_map["rebind-target.example.test"] = "127.0.0.1"
        return httpx.Response(
            200,
            text="""<?xml version="1.0"?><rss version="2.0"><channel>
              <item><title>Neuromancer by William Gibson</title><link>/books/neuromancer</link></item>
            </channel></rss>""",
            headers={"content-type": "application/rss+xml"},
        )

    respx.get("https://93.184.216.34/feed.xml").mock(side_effect=flip_rebind_after_fetch)
    with transaction() as con:
        rebind_id = con.execute(
            "INSERT INTO sources(name, url, kind, enabled, is_default) VALUES(?, ?, 'web', 1, 0)",
            ("Rebind Source", "https://public.example.test/rebind-start.xml"),
        ).lastrowid
    rebind_source = dict(row("SELECT * FROM sources WHERE id=?", (rebind_id,)))
    assert asyncio.run(scan_source(rebind_source)) == 1
    assert (
        row("SELECT url FROM sources WHERE id=?", (rebind_id,))["url"]
        == "https://public.example.test/rebind-start.xml"
    )
    assert row("SELECT id FROM candidates WHERE title='Neuromancer'") is not None

    # 2. Inline NYT api-key redirect, internal NYT rewrite, Apple .rss -> .json rewrite, DEFAULT_SOURCE_URLS, and empty feeds.
    engine_database.upsert_setting("nyt_api_key", "secret-nyt-key")
    nyt_clean_url = "https://api.nytimes.com/svc/books/v3/lists/current/paperback-nonfiction.json"
    respx.get("https://93.184.216.34/svc/books/v3/lists/current/paperback-nonfiction.json").mock(
        return_value=httpx.Response(
            200,
            json={
                "results": {
                    "books": [
                        {
                            "title": "THE WAGER",
                            "author": "David Grann",
                            "description": "A tale of shipwreck, mutiny, and murder.",
                            "primary_isbn13": "9780385534260",
                        }
                    ]
                }
            },
            headers={"content-type": "application/json"},
        )
    )
    nyt_preview = asyncio.run(preview_source(nyt_clean_url))
    assert nyt_preview["url"] == nyt_clean_url
    assert "api-key" not in nyt_preview["url"]

    respx.get("https://93.184.216.34/leak-nyt.xml").mock(
        return_value=httpx.Response(
            301,
            headers={
                "location": "https://api.nytimes.com/svc/books/v3/lists/current/paperback-nonfiction.json?api-key=leaked"
            },
        )
    )
    with transaction() as con:
        leak_nyt_id = con.execute(
            "INSERT INTO sources(name, url, kind, enabled, is_default) VALUES(?, ?, 'web', 1, 0)",
            ("Leak NYT", "https://custom.example.test/leak-nyt.xml"),
        ).lastrowid
    assert asyncio.run(scan_source(dict(row("SELECT * FROM sources WHERE id=?", (leak_nyt_id,))))) == 1
    assert (
        row("SELECT url FROM sources WHERE id=?", (leak_nyt_id,))["url"]
        == "https://custom.example.test/leak-nyt.xml"
    )

    apple_rss_url = "https://rss.marketingtools.apple.com/api/v2/us/books/top-free/10/books.rss"
    respx.get("https://93.184.216.34/api/v2/us/books/top-free/10/books.json").mock(
        return_value=httpx.Response(
            200,
            json={
                "feed": {
                    "results": [
                        {
                            "name": "Project Hail Mary",
                            "artistName": "Andy Weir",
                            "url": "https://books.apple.com/us/book/project-hail-mary/id1",
                        }
                    ]
                }
            },
            headers={"content-type": "application/json"},
        )
    )
    apple_preview = asyncio.run(preview_source(apple_rss_url))
    assert apple_preview["url"] == apple_rss_url
    with transaction() as con:
        apple_id = con.execute(
            "INSERT INTO sources(name, url, kind, enabled, is_default) VALUES(?, ?, 'web', 1, 0)",
            ("Apple Top Free", apple_rss_url),
        ).lastrowid
    assert asyncio.run(scan_source(dict(row("SELECT * FROM sources WHERE id=?", (apple_id,))))) == 1
    assert row("SELECT url FROM sources WHERE id=?", (apple_id,))["url"] == apple_rss_url

    default_target_url = next(iter(engine_database.DEFAULT_SOURCE_URLS))
    default_path = urlparse(default_target_url).path
    respx.get("https://93.184.216.34/to-default.xml").mock(
        return_value=httpx.Response(301, headers={"location": default_target_url})
    )
    respx.get(f"https://93.184.216.34{default_path}").mock(
        return_value=httpx.Response(
            200,
            text="""<?xml version="1.0"?><rss version="2.0"><channel>
              <item><title>Station Eleven by Emily St. John Mandel</title><link>/books/station-eleven</link></item>
            </channel></rss>""",
            headers={"content-type": "application/rss+xml"},
        )
    )
    with transaction() as con:
        to_default_id = con.execute(
            "INSERT INTO sources(name, url, kind, enabled, is_default) VALUES(?, ?, 'web', 1, 0)",
            ("To Default", "https://custom.example.test/to-default.xml"),
        ).lastrowid
    assert asyncio.run(scan_source(dict(row("SELECT * FROM sources WHERE id=?", (to_default_id,))))) == 1
    assert (
        row("SELECT url FROM sources WHERE id=?", (to_default_id,))["url"]
        == "https://custom.example.test/to-default.xml"
    )

    respx.get("https://93.184.216.34/empty-301.xml").mock(
        return_value=httpx.Response(
            301, headers={"location": "https://canonical-empty.example.test/empty.xml"}
        )
    )
    respx.get("https://93.184.216.34/empty.xml").mock(
        return_value=httpx.Response(
            200,
            text='<?xml version="1.0"?><rss version="2.0"><channel></channel></rss>',
            headers={"content-type": "application/rss+xml"},
        )
    )
    with transaction() as con:
        empty_id = con.execute(
            "INSERT INTO sources(name, url, kind, enabled, is_default) VALUES(?, ?, 'web', 1, 0)",
            ("Empty 301", "https://custom.example.test/empty-301.xml"),
        ).lastrowid
    assert asyncio.run(scan_source(dict(row("SELECT * FROM sources WHERE id=?", (empty_id,))))) == 0
    assert (
        row("SELECT url FROM sources WHERE id=?", (empty_id,))["url"]
        == "https://custom.example.test/empty-301.xml"
    )

    # 3. UNIQUE(url) collision keeps the original URL and still saves parsed books.
    respx.get("https://93.184.216.34/dup-start.xml").mock(
        return_value=httpx.Response(
            301, headers={"location": "https://existing.example.test/shared.xml"}
        )
    )
    respx.get("https://93.184.216.34/shared.xml").mock(
        return_value=httpx.Response(
            200,
            text="""<?xml version="1.0"?><rss version="2.0"><channel>
              <item><title>Hyperion by Dan Simmons</title><link>/books/hyperion</link></item>
            </channel></rss>""",
            headers={"content-type": "application/rss+xml"},
        )
    )
    with transaction() as con:
        con.execute(
            "INSERT INTO sources(name, url, kind, enabled, is_default) VALUES(?, ?, 'web', 1, 0)",
            ("Existing Canonical", "https://existing.example.test/shared.xml"),
        )
        dup_id = con.execute(
            "INSERT INTO sources(name, url, kind, enabled, is_default) VALUES(?, ?, 'web', 1, 0)",
            ("Duplicate Redirect", "https://legacy.example.test/dup-start.xml"),
        ).lastrowid
    assert asyncio.run(scan_source(dict(row("SELECT * FROM sources WHERE id=?", (dup_id,))))) == 1
    assert (
        row("SELECT url FROM sources WHERE id=?", (dup_id,))["url"]
        == "https://legacy.example.test/dup-start.xml"
    )
    assert row("SELECT id FROM candidates WHERE title='Hyperion'") is not None

    # 4. Concurrent mid-scan edit is NOT overwritten by WHERE id=? AND url=? and still triggers rescan.
    with transaction() as con:
        concurrent_id = con.execute(
            "INSERT INTO sources(name, url, kind, enabled, is_default) VALUES(?, ?, 'web', 1, 0)",
            ("Concurrent Source", "https://concurrent.example.test/u1.xml"),
        ).lastrowid

    respx.get("https://93.184.216.34/u1.xml").mock(
        return_value=httpx.Response(
            301, headers={"location": "https://concurrent.example.test/u2.xml"}
        )
    )

    def simulate_mid_scan_user_edit(_request):
        with transaction() as con:
            con.execute(
                "UPDATE sources SET url=? WHERE id=?",
                ("https://user-edited.example.test/u3.xml", concurrent_id),
            )
        return httpx.Response(
            200,
            text="""<?xml version="1.0"?><rss version="2.0"><channel>
              <item><title>Solaris by Stanislaw Lem</title><link>/books/solaris</link></item>
            </channel></rss>""",
            headers={"content-type": "application/rss+xml"},
        )

    respx.get("https://93.184.216.34/u2.xml").mock(side_effect=simulate_mid_scan_user_edit)
    asyncio.run(handle_job(f"source:{concurrent_id}"))
    after_concurrent = row("SELECT * FROM sources WHERE id=?", (concurrent_id,))
    assert after_concurrent["url"] == "https://user-edited.example.test/u3.xml"
    assert after_concurrent["last_scanned_at"] is None
    assert (
        row(
            "SELECT COUNT(*) count FROM jobs WHERE kind=? AND status='queued'",
            (f"source:{concurrent_id}",),
        )["count"]
        == 1
    )


def test_calibre_and_librarything_coauthors_flip_names_preserve_suffixes_and_rank_secondary_authors(
    database,
):
    from afterword_engine.identity import book_row_author_identity_keys
    from afterword_engine.ingestion import _calibre_authors, _librarything_authors, import_csv
    from afterword_engine.read_profile import prepare_read_profile

    assert _calibre_authors(
        "El-Mohtar, Amal & Gladstone, Max",
        "El-Mohtar, Amal & Gladstone, Max",
    ) == ("Amal El-Mohtar", "Max Gladstone")
    assert _calibre_authors(
        "Strugatsky, Arkady; Strugatsky, Boris",
        "",
    ) == ("Arkady Strugatsky", "Boris Strugatsky")
    assert _calibre_authors(
        "Walter M. Miller, Jr.",
        "Miller, Walter M., Jr.",
    ) == ("Walter M. Miller, Jr.", "")
    assert _calibre_authors(
        "Miller, Walter M., Jr.",
        "Miller, Walter M., Jr.",
    ) == ("Walter M. Miller, Jr.", "")
    assert _calibre_authors(
        "Miller, Walter M., Jr. & Le Guin, Ursula K.",
        "",
    ) == ("Walter M. Miller, Jr.", "Ursula K. Le Guin")

    assert _librarything_authors(
        {
            "author (last, first)": "Gaiman, Neil",
            "other authors": "Pratchett, Terry",
        }
    ) == ("Neil Gaiman", "Terry Pratchett")
    assert _librarything_authors(
        {
            "primary author": "Corey, James S. A.",
            "other authors": "Abraham, Daniel (Author); Franck, Ty | Miller, Walter M., Jr.",
        }
    ) == ("James S. A. Corey", "Daniel Abraham, Ty Franck, Walter M. Miller, Jr.")

    with transaction() as con:
        con.execute("DELETE FROM reads")
        con.execute("UPDATE candidates SET status='rejected'")
        source_id = con.execute(
            "SELECT id FROM sources WHERE url='builtin://upcoming'"
        ).fetchone()[0]
        for cid, title, author in (
            (951, "Three Parts Dead", "Max Gladstone"),
            (952, "Small Gods", "Terry Pratchett"),
            (953, "Unrelated Baseline Novel", "Completely Unknown Writer"),
        ):
            con.execute(
                "INSERT INTO candidates(id, source_id, title, author, description, genres, status, score, normalized_key) "
                "VALUES(?, ?, ?, ?, 'Speculative fantasy novel', '[\"fantasy\"]', 'new', 0.0, ?)",
                (cid, source_id, title, author, f"coauthor-test-{cid}"),
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted', quality_score=0.95, "
                "metadata_confidence=1.0 WHERE candidate_id=?",
                (cid,),
            )

    calibre_coauthor_csv = (
        "Title,Authors,Author Sort,ISBN,Rating,Tags,UUID\n"
        '"This Is How You Lose the Time War","El-Mohtar, Amal & Gladstone, Max","El-Mohtar, Amal & Gladstone, Max",9781534431003,10,"read",u-timewar\n'
        '"A Canticle for Leibowitz","Walter M. Miller, Jr.","Miller, Walter M., Jr.",9780060892999,10,"read",u-leibowitz\n'
    ).encode("utf-8")
    assert import_csv(calibre_coauthor_csv) == {"imported": 2, "source": "calibre_csv"}

    librarything_coauthor_tsv = (
        "Book ID\tTitle\tAuthor (First, Last)\tAuthor (Last, First)\tOther Authors\tISBNs\tStars\tCollections\tDate Read\n"
        "1\tGood Omens\t\tGaiman, Neil\tPratchett, Terry\t[9780060853983]\t5\tYour library\t2025-04-01\n"
        "2\tLow Baseline Book\t\tWriter, Harsh\t\t\t1\tYour library\t2025-04-02\n"
    ).encode("utf-8")
    assert import_csv(librarything_coauthor_tsv) == {
        "imported": 2,
        "source": "librarything_tsv",
    }

    time_war_row = row(
        "SELECT title, author, additional_authors, rating FROM reads "
        "WHERE title='This Is How You Lose the Time War'"
    )
    assert time_war_row == {
        "title": "This Is How You Lose the Time War",
        "author": "Amal El-Mohtar",
        "additional_authors": "Max Gladstone",
        "rating": 5.0,
    }
    assert book_row_author_identity_keys(time_war_row) == {
        "amal el mohtar",
        "max gladstone",
    }

    leibowitz_row = row(
        "SELECT title, author, additional_authors FROM reads "
        "WHERE title='A Canticle for Leibowitz'"
    )
    assert leibowitz_row == {
        "title": "A Canticle for Leibowitz",
        "author": "Walter M. Miller, Jr.",
        "additional_authors": "",
    }
    assert book_row_author_identity_keys(leibowitz_row) == {"walter m miller"}

    good_omens_row = row(
        "SELECT title, author, additional_authors, rating FROM reads WHERE title='Good Omens'"
    )
    assert good_omens_row == {
        "title": "Good Omens",
        "author": "Neil Gaiman",
        "additional_authors": "Terry Pratchett",
        "rating": 5.0,
    }
    assert book_row_author_identity_keys(good_omens_row) == {
        "neil gaiman",
        "terry pratchett",
    }

    all_reads = rows("SELECT * FROM reads ORDER BY id")
    profile = prepare_read_profile(all_reads, [[1.0, 0.0] for _ in all_reads])
    assert "max gladstone" in profile.author_history_indices
    assert "terry pratchett" in profile.author_history_indices
    assert "walter m miller" in profile.author_history_indices

    asyncio.run(score_all("local", "hashing-768"))
    gladstone_score = row("SELECT score FROM candidates WHERE id=951")["score"]
    pratchett_score = row("SELECT score FROM candidates WHERE id=952")["score"]
    baseline_score = row("SELECT score FROM candidates WHERE id=953")["score"]
    assert gladstone_score > baseline_score
    assert pratchett_score > baseline_score

@respx.mock
def test_permanent_source_promotes_rss_feed_over_html_book_cards_while_one_time_keeps_html(
    database, monkeypatch
):
    def fake_getaddrinfo(host, port, *args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port or 443))]

    async def fake_enrich(items, **kwargs):
        return items

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    monkeypatch.setattr(ingestion, "enrich_book_metadata", fake_enrich)

    html_page = respx.get("https://93.184.216.34/").mock(
        return_value=httpx.Response(
            200,
            text="""
            <html>
              <head>
                <title>Critic&#39;s Website</title>
                <link rel="alternate" type="application/rss+xml" href="/feed.xml" />
              </head>
              <body>
                <article>
                  <h3>The Tombs of Atuan by Ursula K. Le Guin</h3>
                  <p>Featured essay on Earthsea.</p>
                </article>
              </body>
            </html>
            """,
            headers={"content-type": "text/html; charset=utf-8"},
        )
    )
    rss_feed = respx.get("https://93.184.216.34/feed.xml").mock(
        return_value=httpx.Response(
            200,
            text="""<?xml version="1.0" encoding="utf-8"?>
            <rss version="2.0">
              <channel>
                <title>Critic&#39;s Book Dispatch</title>
                <item>
                  <title>The Dispossessed by Ursula K. Le Guin</title>
                  <link>https://critic.example.test/posts/dispossessed</link>
                </item>
                <item>
                  <title>Always Coming Home by Ursula K. Le Guin</title>
                  <link>https://critic.example.test/posts/always-coming-home</link>
                </item>
              </channel>
            </rss>
            """,
            headers={"content-type": "application/rss+xml"},
        )
    )

    one_time_preview = asyncio.run(
        preview_source("https://critic.example.test/", lifecycle="one_time")
    )
    assert one_time_preview["url"] == "https://critic.example.test/"
    assert one_time_preview["title"] == "Critic's Website"
    assert one_time_preview["count"] == 1
    assert one_time_preview["sample"][0]["title"] == "The Tombs of Atuan"
    assert html_page.called and not rss_feed.called

    permanent_preview = asyncio.run(
        preview_source("https://critic.example.test/", lifecycle="permanent")
    )
    assert permanent_preview["url"] == "https://critic.example.test/feed.xml"
    assert permanent_preview["title"] == "Critic's Book Dispatch"
    assert permanent_preview["count"] == 2
    assert rss_feed.called

    with transaction() as con:
        source_id = con.execute(
            "INSERT INTO sources(name, url, kind, enabled, is_default, lifecycle) "
            "VALUES(?, ?, 'web', 1, 0, 'permanent')",
            ("Critic's Book Dispatch", "https://critic.example.test/"),
        ).lastrowid

    ingested = asyncio.run(scan_source(dict(row("SELECT * FROM sources WHERE id=?", (source_id,)))))
    assert ingested == 2
    promoted = row("SELECT * FROM sources WHERE id=?", (source_id,))
    assert promoted["url"] == "https://critic.example.test/feed.xml"
    assert row("SELECT id FROM candidates WHERE title='The Dispossessed'") is not None


@respx.mock
def test_unresolvable_html_book_stubs_fall_back_to_alternate_feed_across_lifecycles(
    database, monkeypatch
):
    def fake_getaddrinfo(host, port, *args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port or 443))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)

    stub_html = """
    <html>
      <head>
        <title>Stubby Reading Page</title>
        <link rel="alternate" type="application/atom+xml" href="/books.atom" />
        <script type="application/ld+json">
          {"@type": "Book", "name": "12345", "author": "Unknown author"}
        </script>
      </head>
      <body>
        <h2>12345</h2>
      </body>
    </html>
    """
    raw_stubs = parse_book_items(stub_html.encode("utf-8"), "text/html", "https://stubs.example.test/")
    assert len(raw_stubs) >= 1
    assert ingestion._filter_resolvable_preview_items(raw_stubs) == []

    respx.get("https://93.184.216.34/").mock(
        return_value=httpx.Response(
            200, text=stub_html, headers={"content-type": "text/html; charset=utf-8"}
        )
    )
    respx.get("https://93.184.216.34/books.atom").mock(
        return_value=httpx.Response(
            200,
            text="""<?xml version="1.0" encoding="utf-8"?>
            <feed xmlns="http://www.w3.org/2005/Atom">
              <title>Recovered Atom Shelf</title>
              <entry>
                <title>Jonathan Strange &amp; Mr Norrell</title>
                <author><name>Susanna Clarke</name></author>
                <link href="https://stubs.example.test/books/strange-norrell" />
              </entry>
            </feed>
            """,
            headers={"content-type": "application/atom+xml"},
        )
    )

    headers = authenticated_headers()
    with TestClient(app) as client:
        for mode in ("permanent", "one_time"):
            resp = client.post(
                "/api/sources/preview",
                headers=headers,
                json={"url": "https://stubs.example.test/", "lifecycle": mode},
            )
            assert resp.status_code == 200, resp.text
            payload = resp.json()
            assert payload["url"] == "https://stubs.example.test/books.atom"
            assert payload["title"] == "Recovered Atom Shelf"
            assert payload["count"] == 1
            assert payload["sample"][0]["title"] == "Jonathan Strange & Mr Norrell"
            assert payload["sample"][0]["author"] == "Susanna Clarke"


@respx.mock
def test_multifeed_discovery_prefers_book_hints_and_highest_yield_with_security_guards(
    monkeypatch,
):
    def fake_getaddrinfo(host, port, *args, **kwargs):
        if host in {"127.0.0.1", "localhost", "internal.local"}:
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port or 80))]
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port or 443))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)

    respx.get("https://93.184.216.34/hub").mock(
        return_value=httpx.Response(
            200,
            text="""
            <html>
              <head>
                <title>Multi-Feed Magazine</title>
                <link rel="alternate" type="application/json" href="https://api.nytimes.com/svc/books/v3/lists/current/hardcover-fiction.json?api-key=inline123" />
                <link rel="alternate" type="application/rss+xml" href="http://127.0.0.1/private.xml" />
                <link rel="alternate" type="application/rss+xml" title="Comments" href="/comments/feed.xml" />
                <link rel="alternate" type="application/rss+xml" title="Main Site Dispatch" href="/general.xml" />
                <link rel="alternate" type="application/rss+xml" title="Book Reviews" href="/reviews-rss.xml" />
                <link rel="alternate" type="application/feed+json" title="Reading Notes" href="/reading-feed.json" />
                <link rel="alternate" type="application/rss+xml" title="Extra Feed" href="/fourth.xml" />
              </head>
              <body><h1>Magazine Home</h1></body>
            </html>
            """,
            headers={"content-type": "text/html; charset=utf-8"},
        )
    )
    nyt_route = respx.get(url__regex=r".*nytimes\.com.*").mock(
        return_value=httpx.Response(200, json={"results": {}})
    )
    private_route = respx.get("http://127.0.0.1/private.xml").mock(
        return_value=httpx.Response(200, text="<rss/>")
    )
    general_feed = respx.get("https://93.184.216.34/general.xml").mock(
        return_value=httpx.Response(
            200,
            text="""<?xml version="1.0"?><rss version="2.0"><channel><title>Main Site Dispatch</title>
              <item><title>Dune by Frank Herbert</title><link>https://mag.example.test/dune</link></item>
            </channel></rss>""",
            headers={"content-type": "application/rss+xml"},
        )
    )
    reviews_feed = respx.get("https://93.184.216.34/reviews-rss.xml").mock(
        return_value=httpx.Response(
            200,
            text="""<?xml version="1.0"?><rss version="2.0"><channel><title>Magazine Book Reviews</title>
              <item><title>Kindred by Octavia E. Butler</title><link>https://mag.example.test/kindred</link></item>
              <item><title>Parable of the Sower by Octavia E. Butler</title><link>https://mag.example.test/sower</link></item>
            </channel></rss>""",
            headers={"content-type": "application/rss+xml"},
        )
    )
    reading_json = respx.get("https://93.184.216.34/reading-feed.json").mock(
        return_value=httpx.Response(
            200,
            json={
                "version": "https://jsonfeed.org/version/1.1",
                "title": "Seasonal Reading Notes",
                "items": [
                    {"id": "1", "title": "Ancillary Justice by Ann Leckie", "url": "https://mag.example.test/1"},
                    {"id": "2", "title": "Ancillary Sword by Ann Leckie", "url": "https://mag.example.test/2"},
                    {"id": "3", "title": "Ancillary Mercy by Ann Leckie", "url": "https://mag.example.test/3"},
                ],
            },
            headers={"content-type": "application/feed+json"},
        )
    )
    fourth_feed = respx.get("https://93.184.216.34/fourth.xml").mock(
        return_value=httpx.Response(200, text="<rss/>", headers={"content-type": "application/rss+xml"})
    )
    comments_feed = respx.get("https://93.184.216.34/comments/feed.xml").mock(
        return_value=httpx.Response(200, text="<rss/>", headers={"content-type": "application/rss+xml"})
    )

    preview = asyncio.run(preview_source("https://mag.example.test/hub"))
    assert preview["url"] == "https://mag.example.test/reading-feed.json"
    assert preview["title"] == "Seasonal Reading Notes"
    assert preview["count"] == 3
    assert reviews_feed.called and reading_json.called and general_feed.called
    assert not fourth_feed.called
    assert not comments_feed.called
    assert not nyt_route.called
    assert not private_route.called


def test_parse_source_title_formats_bounds_and_surfaces_in_recommendation_explanations(database):
    rss_title = parse_source_title(
        b"""<?xml version="1.0"?><rss version="2.0"><channel>
        <title>  Speculative &amp; Weird\x07   Weekly  </title>
        </channel></rss>""",
        "application/rss+xml",
        "https://feeds.example.test/rss",
    )
    assert rss_title == "Speculative & Weird Weekly"

    atom_title = parse_source_title(
        b"""<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">
        <title>Translated Fiction Dispatch</title></feed>""",
        "application/atom+xml",
        "https://feeds.example.test/atom",
    )
    assert atom_title == "Translated Fiction Dispatch"

    json_feed_title = parse_source_title(
        json.dumps(
            {
                "version": "https://jsonfeed.org/version/1.1",
                "title": "Small Press Radar",
                "items": [],
            }
        ).encode("utf-8"),
        "application/feed+json",
        "https://feeds.example.test/feed.json",
    )
    assert json_feed_title == "Small Press Radar"

    html_og_title = parse_source_title(
        b"""<html><head><meta property="og:title" content="Notable Translated Books" /></head>
        <body><h1>Fallback Heading</h1></body></html>""",
        "text/html",
        "https://books.example.test/list",
    )
    assert html_og_title == "Notable Translated Books"

    short_title = parse_source_title(
        b"""<?xml version="1.0"?><rss version="2.0"><channel><title>X</title></channel></rss>""",
        "application/rss+xml",
        "https://feeds.example.test/short",
    )
    assert short_title == ""

    long_raw = "A" * 140
    capped_title = parse_source_title(
        f"""<?xml version="1.0"?><rss version="2.0"><channel><title>{long_raw}</title></channel></rss>""".encode(
            "utf-8"
        ),
        "application/rss+xml",
        "https://feeds.example.test/long",
    )
    assert len(capped_title) == 100

    with transaction() as con:
        src_id = con.execute(
            "INSERT INTO sources(name, url, kind, enabled, is_default, lifecycle) "
            "VALUES(?, ?, 'web', 1, 0, 'permanent')",
            (atom_title, "https://feeds.example.test/atom"),
        ).lastrowid
        cand_id = con.execute(
            "INSERT INTO candidates("
            "title, author, description, cover_url, source_url, source_id, genres, normalized_key"
            ") VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "Invisible Cities",
                "Italo Calvino",
                "Imagined conversations between Marco Polo and Kublai Khan.",
                "https://covers.openlibrary.org/b/id/12345-L.jpg",
                "https://feeds.example.test/posts/invisible-cities",
                src_id,
                json.dumps(["Literary Fiction", "Translated Fiction"]),
                normalize_key("Invisible Cities", "Italo Calvino"),
            ),
        ).lastrowid
        con.execute(
            """INSERT OR REPLACE INTO candidate_quality(
                candidate_id, quality_status, quality_score, audit_version, metadata_version, work_id, provider
            ) VALUES(?, 'accepted', 1.0, 'builtin-curated-v1', 'catalog-metadata-v1', '/works/OL1W', 'openlibrary')""",
            (cand_id,),
        )

    asyncio.run(score_all())
    rec = next(item for item in recommendation_list() if item["id"] == cand_id)
    assert rec["source_name"] == "Translated Fiction Dispatch"
    assert any("From Translated Fiction Dispatch" in line for line in rec["explanation"])

def test_api_v1_read_only_and_read_write_scopes_enforce_least_privilege_across_all_39_endpoints(
    database,
):
    from fastapi.routing import APIRoute
    from afterword_engine.main import api_v1

    get_routes: list[tuple[str, str]] = []
    mutating_routes: list[tuple[str, str]] = []
    for route in api_v1.routes:
        if not isinstance(route, APIRoute):
            continue
        for method in sorted(route.methods):
            if method in {"HEAD", "OPTIONS"}:
                continue
            if method == "GET":
                get_routes.append((method, route.path))
            else:
                mutating_routes.append((method, route.path))

    assert len(get_routes) == 18
    assert len(mutating_routes) == 34

    # Seed a candidate, a reading-history entry, a custom source, a book award, and a completed job so real IDs exist.
    with transaction() as con:
        source_id = con.execute(
            "INSERT INTO sources(name, url, kind, enabled, is_default) VALUES(?, ?, 'web', 1, 0)",
            ("Scope Test Feed", "https://scope.example.test/feed.xml"),
        ).lastrowid
        candidate_id = con.execute(
            "INSERT INTO candidates(title, author, source_url, source_id, normalized_key, status) "
            "VALUES(?, ?, ?, ?, ?, 'recommended')",
            (
                "Scope Candidate",
                "Test Author",
                "https://scope.example.test/book",
                source_id,
                "scope candidate::test author",
            ),
        ).lastrowid
        read_id = con.execute(
            "INSERT INTO reads(title, author, rating, source) VALUES(?, ?, 4.0, 'manual')",
            ("Scope Read Entry", "Test Author"),
        ).lastrowid
        award_id = con.execute(
            "INSERT INTO book_awards(candidate_id, read_id, award_name, award_year, honor_level, category) "
            "VALUES(?, NULL, 'Hugo Award', 2024, 'winner', 'Best Novel')",
            (candidate_id,),
        ).lastrowid
        con.execute(
            "INSERT INTO jobs(id, kind, status, created_at) VALUES('scope-job-1', 'score', 'complete', CURRENT_TIMESTAMP)"
        )

    session_headers = authenticated_headers()
    with TestClient(app) as client:
        read_created = client.post(
            "/api/settings/api-tokens",
            json={"name": "Read automation"},
            headers=session_headers,
        )
        assert read_created.status_code == 200
        assert read_created.json()["scope"] == "read"
        assert read_created.json()["expires_at"] is not None
        read_headers = {"Authorization": f"Bearer {read_created.json()['token']}"}

        write_created = client.post(
            "/api/settings/api-tokens",
            json={"name": "Write automation", "scope": "read_write", "expiration": "never"},
            headers=session_headers,
        )
        assert write_created.status_code == 200
        assert write_created.json()["scope"] == "read_write"
        assert write_created.json()["expires_at"] is None
        write_headers = {"Authorization": f"Bearer {write_created.json()['token']}"}

        def materialize_path(template: str) -> str:
            resolved = (
                template.replace("{candidate_id}", str(candidate_id))
                .replace("{read_id}", str(read_id))
                .replace("{award_id}", str(award_id))
                .replace("{source_id}", str(source_id))
                .replace("{job_id}", "scope-job-1")
                .replace("{provider}", "nytimes")
            )
            if resolved in {"/api/v1/librarr/search", "/api/v1/librarr/search/stream"}:
                return f"{resolved}?q=Scope"
            return resolved

        # 1) All 15 GET /api/v1 endpoints pass read-scope authorization (and core read endpoints return 200).
        for _method, route_path in get_routes:
            url = materialize_path(route_path)
            res = client.get(url, headers=read_headers)
            assert res.status_code not in {401, 403}, f"GET {url} unexpectedly returned {res.status_code}"
            if not route_path.startswith("/api/v1/librarr/"):
                assert res.status_code == 200, f"GET {url} expected 200, got {res.status_code}"

        # 2) All 24 mutating (POST, PUT, DELETE) /api/v1 endpoints return 403 Forbidden for a read token.
        for method, route_path in mutating_routes:
            url = materialize_path(route_path)
            res = client.request(method, url, json={}, headers=read_headers)
            assert res.status_code == 403, f"{method} {url} expected 403, got {res.status_code}"
            assert res.json()["detail"] == "This API token has read-only access"

        # Reading history entry is still untouched after blocked DELETE/PUT.
        assert row("SELECT rating FROM reads WHERE id=?", (read_id,))["rating"] == 4.0

        # 3) Read-write token succeeds on mutating /api/v1 endpoints (sync, rating update, delete).
        assert client.post("/api/v1/sync", headers=write_headers).status_code == 200
        assert (
            client.put(
                f"/api/v1/reading-history/{read_id}",
                json={"rating": 4.5},
                headers=write_headers,
            ).status_code
            == 200
        )
        assert (
            client.delete(
                f"/api/v1/reading-history/{read_id}",
                headers=write_headers,
            ).status_code
            == 200
        )
        assert row("SELECT id FROM reads WHERE id=?", (read_id,)) is None


def test_reconcile_post_audit_sources_handles_association_states(database):
    from afterword_engine.main import _reconcile_post_audit_sources

    with transaction() as con:
        assoc_id = con.execute(
            "INSERT INTO sources(name,url,kind,enabled,is_default,lifecycle,last_status,last_scanned_at,last_attempted_at) "
            "VALUES('Association · demo','association://demo','association',1,0,'permanent','ok:1',CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)"
        ).lastrowid
        cand_id = con.execute(
            "INSERT INTO candidates(title,author,source_id,status,genres,normalized_key) "
            "VALUES('Assoc Book','Assoc Author',?,'new','[\"Fantasy\"]','assoc book assoc author')",
            (assoc_id,),
        ).lastrowid
        con.execute(
            "UPDATE candidate_quality SET quality_status='quarantine', "
            "flags_json='[\"catalog_provider_unavailable\"]' WHERE candidate_id=?",
            (cand_id,),
        )

    changed = _reconcile_post_audit_sources()
    assert any(item["id"] == assoc_id and item["last_status"] == "deferred:1" for item in changed)
    assert row("SELECT last_status FROM sources WHERE id=?", (assoc_id,)) == {
        "last_status": "deferred:1"
    }

    with transaction() as con:
        con.execute(
            "UPDATE candidate_quality SET quality_status='quarantine', flags_json='[\"unverified_book\"]' "
            "WHERE candidate_id=?",
            (cand_id,),
        )
    changed = _reconcile_post_audit_sources()
    assert any(item["id"] == assoc_id and item["last_status"] == "unverified:0" for item in changed)

    with transaction() as con:
        con.execute(
            "UPDATE sources SET filters=? WHERE id=?",
            ('{"include_genres":["Science Fiction"],"exclude_genres":[]}', assoc_id),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted', flags_json='[]', "
            "metadata_version=1, metadata_checked_at=CURRENT_TIMESTAMP WHERE candidate_id=?",
            (cand_id,),
        )
    changed = _reconcile_post_audit_sources()
    assert any(item["id"] == assoc_id and item["last_status"] == "filtered:0" for item in changed)

    with transaction() as con:
        con.execute(
            "UPDATE sources SET filters='' WHERE id=?",
            (assoc_id,),
        )
    changed = _reconcile_post_audit_sources()
    assert any(item["id"] == assoc_id and item["last_status"] == "ok:1" for item in changed)


def test_association_job_returns_serialized_sources_with_health(database, monkeypatch):
    from afterword_engine.associations import Association
    from afterword_engine.main import handle_job, upsert_setting

    class FakeOpenLibraryProvider:
        provider = "openlibrary_lists"

        async def collect(self, _reads):
            return [
                Association(
                    provider=self.provider,
                    seed_read_id=1,
                    external_id="/works/OLJOB1",
                    title="Job Association Book",
                    author="Job Author",
                    source_url="https://openlibrary.org/works/OLJOB1",
                )
            ]

    async def fake_audit_candidates(*, only_pending=True, limit=None):
        with transaction() as con:
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted', flags_json='[]', "
                "metadata_version=1, metadata_checked_at=CURRENT_TIMESTAMP"
            )
        return {"audited": 1, "accepted": 1, "quarantined": 0, "remaining": 0}

    upsert_setting("association_openlibrary_enabled", "1")
    monkeypatch.setattr("afterword_engine.main.OpenLibraryListProvider", FakeOpenLibraryProvider)
    monkeypatch.setattr("afterword_engine.main.audit_candidates", fake_audit_candidates)

    result = asyncio.run(handle_job("association:openlibrary"))
    assert result["persisted"] == 1
    assert isinstance(result["sources"], list)
    assoc_entries = [
        item for item in result["sources"] if item.get("url") == "association://openlibrary_lists"
    ]
    assert len(assoc_entries) == 1
    assert assoc_entries[0]["kind"] == "association"
    assert assoc_entries[0]["last_status"] == "ok:1"
    assert assoc_entries[0]["last_scanned_at"] is not None
    assert assoc_entries[0]["last_attempted_at"] is not None


def test_toggle_association_source_enqueues_score_job_and_promotes_candidates(database):
    from afterword_engine.main import handle_job

    with transaction() as con:
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM reads")
        con.execute("DELETE FROM jobs")
        con.execute(
            "INSERT INTO reads(title,author,rating,source) "
            "VALUES('Loved Fantasy','Seed Author',5,'manual')"
        )
        assoc_id = con.execute(
            "INSERT INTO sources(name,url,kind,enabled,is_default,lifecycle,last_status,last_scanned_at,last_attempted_at) "
            "VALUES('Association · openlibrary_lists','association://openlibrary_lists','association',0,0,'permanent','ok:1',CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)"
        ).lastrowid
        cand_id = con.execute(
            "INSERT INTO candidates(title,author,source_id,status,genres,normalized_key) "
            "VALUES('Assoc Fantasy Discovery','New Author',?,'new','[\"Fantasy\"]','assoc fantasy discovery new author')",
            (assoc_id,),
        ).lastrowid
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted', flags_json='[]', "
            "metadata_version=1, metadata_checked_at=CURRENT_TIMESTAMP WHERE candidate_id=?",
            (cand_id,),
        )

    with TestClient(app, headers=authenticated_headers()) as client:
        # Clear any demo rows seeded during lifespan while preserving our test records.
        with transaction() as con:
            con.execute("DELETE FROM candidates WHERE id!=?", (cand_id,))
            con.execute("DELETE FROM jobs")

        enable_resp = client.put(f"/api/sources/{assoc_id}/toggle")
        assert enable_resp.status_code == 200
        enable_data = enable_resp.json()
        assert enable_data["enabled"] == 1
        assert enable_data["job_id"] is not None
        assert row("SELECT kind FROM jobs WHERE id=?", (enable_data["job_id"],)) == {
            "kind": "score"
        }

        score_result = asyncio.run(handle_job("score"))
        assert score_result["scored"] >= 1
        assert row("SELECT status FROM candidates WHERE id=?", (cand_id,)) == {
            "status": "recommended"
        }

        disable_resp = client.put(f"/api/sources/{assoc_id}/toggle")
        assert disable_resp.status_code == 200
        disable_data = disable_resp.json()
        assert disable_data["enabled"] == 0
        assert disable_data["job_id"] is None


def test_goodreads_rss_daily_lookup_does_not_scan_job_history(database, monkeypatch):
    statements = []
    real_transaction = main.transaction

    @contextmanager
    def tracing_transaction():
        with real_transaction() as con:
            con.set_trace_callback(statements.append)
            yield con

    with transaction() as con:
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES('goodreads_rss_url',?,1)",
            ("https://www.goodreads.com/review/list_rss/test",),
        )
    now = datetime.now(UTC).replace(hour=3, minute=0, second=0, microsecond=0)
    job_id = queue_goodreads_rss_if_due(now)
    with transaction() as con:
        con.execute("UPDATE jobs SET status='complete' WHERE id=?", (job_id,))

    monkeypatch.setattr(main, "transaction", tracing_transaction)
    assert queue_goodreads_rss_if_due(now) is None
    lookup = next(s for s in statements if "created_at>=" in s)
    with engine_database.connect() as con:
        plan = [step[3] for step in con.execute(f"EXPLAIN QUERY PLAN {lookup}")]
    assert any("idx_jobs_queue" in step and "created_at" in step for step in plan)
