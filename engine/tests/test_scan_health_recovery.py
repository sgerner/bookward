import asyncio
from datetime import UTC, datetime, timedelta
import json
import socket
import sqlite3
from pathlib import Path

from fastapi.testclient import TestClient
import httpx
import pytest
import respx

from auth_helpers import authenticated_headers

from afterword_engine import profiles
from afterword_engine.association_sources.common import fetch_pinned_association_json
from afterword_engine.config import settings
from afterword_engine.covers import (
    GOOGLE_BOOKS_SEARCH,
    METADATA_NORMALIZATION_VERSION,
    OPEN_LIBRARY_SEARCH,
)
from afterword_engine.database import (
    DEFAULT_SOURCES,
    MIGRATIONS,
    _execute_migration_script,
    initialize,
    row,
    rows,
    transaction,
)
from afterword_engine.ingestion import (
    candidate_metadata_refresh_remaining,
    fetch_bytes,
    read_metadata_refresh_remaining,
    refresh_missing_candidate_metadata,
    refresh_read_metadata,
    scan_source,
)
from afterword_engine.main import (
    SOURCE_SYNC_ERROR_RETRY_SECONDS,
    app,
    handle_job,
    source_sync_due_sources,
)
from afterword_engine.secrets import seal
from afterword_engine.security import sanitize_pinned_error_message
from afterword_engine.tenancy import profile_scope


@pytest.fixture()
def database(tmp_path: Path):
    settings.db = str(tmp_path / "test.db")
    initialize()
    profiles.initialize_auth()
    return settings.db


def _auth_headers() -> dict[str, str]:
    return authenticated_headers()


def test_additive_migration_applies_across_all_profile_databases(database, tmp_path):
    profile_ids = [
        "legacy",
        "0123456789abcdef0123456789abcdef",
        "fedcba9876543210fedcba9876543210",
    ]
    for profile_id in profile_ids:
        with profile_scope(profile_id):
            initialize(seed_demo=False)
            source_columns = {
                col["name"] for col in rows("PRAGMA table_info(sources)")
            }
            quality_columns = {
                col["name"] for col in rows("PRAGMA table_info(candidate_quality)")
            }
            assert "last_attempted_at" in source_columns
            assert "metadata_retry_status" in quality_columns

    v26_db = tmp_path / "upgrade_v26.db"
    settings.db = str(v26_db)
    with sqlite3.connect(v26_db) as con:
        con.execute(
            "CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
        )
        for version, script in MIGRATIONS:
            if version > 26:
                break
            con.executescript(script)
            con.execute("INSERT INTO schema_migrations(version) VALUES(?)", (version,))
        con.execute(
            "INSERT INTO sources(name, url, last_scanned_at) VALUES(?, ?, ?)",
            ("Existing Feed", "https://example.test/feed.xml", "2026-04-01T12:00:00Z"),
        )
        existing_candidate_id = con.execute(
            "INSERT INTO candidates(title, author, normalized_key) VALUES(?, ?, ?)",
            ("Pre-existing Candidate", "Author Zero", "pre existing candidate author zero"),
        ).lastrowid

    initialize(seed_demo=False)
    assert row("SELECT 1 FROM schema_migrations WHERE version=27") is not None
    upgraded = row(
        "SELECT last_scanned_at, last_attempted_at FROM sources WHERE url=?",
        ("https://example.test/feed.xml",),
    )
    assert upgraded == {
        "last_scanned_at": "2026-04-01T12:00:00Z",
        "last_attempted_at": "2026-04-01T12:00:00Z",
    }
    upgraded_quality = row(
        "SELECT metadata_retry_status FROM candidate_quality WHERE candidate_id=?",
        (existing_candidate_id,),
    )
    assert upgraded_quality == {"metadata_retry_status": ""}

    with transaction() as con:
        new_candidate_id = con.execute(
            "INSERT INTO candidates(title, author, normalized_key) VALUES(?, ?, ?)",
            ("Post-migration Candidate", "Author One", "post migration candidate author one"),
        ).lastrowid
    assert row(
        "SELECT metadata_retry_status FROM candidate_quality WHERE candidate_id=?",
        (new_candidate_id,),
    ) == {"metadata_retry_status": ""}

    # Re-running initialize() is idempotent and preserves migrated columns.
    initialize(seed_demo=False)
    assert row(
        "SELECT last_scanned_at, last_attempted_at FROM sources WHERE url=?",
        ("https://example.test/feed.xml",),
    ) == upgraded
    assert row(
        "SELECT metadata_retry_status FROM candidate_quality WHERE candidate_id=?",
        (existing_candidate_id,),
    ) == {"metadata_retry_status": ""}


def test_default_sources_seed_even_when_custom_source_shares_default_name(tmp_path):
    custom_db = tmp_path / "custom_named_source.db"
    settings.db = str(custom_db)
    default_name, default_url, _ = DEFAULT_SOURCES[0]
    custom_url = "https://custom.example.test/my-science-fiction-feed"

    with sqlite3.connect(custom_db) as con:
        con.execute(
            "CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
        )
        for version, script in MIGRATIONS:
            _execute_migration_script(con, script)
            con.execute("INSERT INTO schema_migrations(version) VALUES(?)", (version,))
        con.execute(
            "INSERT INTO sources(name, url, kind, enabled, is_default) VALUES(?, ?, 'web', 1, 0)",
            (default_name, custom_url),
        )

    initialize(seed_demo=False)
    same_name_urls = {
        item["url"]
        for item in rows("SELECT url FROM sources WHERE name=? AND kind='web'", (default_name,))
    }
    assert {custom_url, default_url} <= same_name_urls

    # Once seeded, editing that starter URL does not re-insert the default URL on restart.
    edited_url = "https://custom.example.test/edited-default-feed"
    with transaction() as con:
        con.execute("UPDATE sources SET url=? WHERE url=?", (edited_url, default_url))

    initialize(seed_demo=False)
    urls_after_restart = {
        item["url"]
        for item in rows("SELECT url FROM sources WHERE name=? AND kind='web'", (default_name,))
    }
    assert urls_after_restart == {custom_url, edited_url}


@respx.mock
def test_pinned_request_errors_report_hostname_and_preserve_last_scanned_at(database, monkeypatch):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )
    pinned_route = respx.get("https://93.184.216.34/feed.xml").mock(
        return_value=httpx.Response(404, text="Moved")
    )
    good_scan = "2026-04-05T08:00:00+00:00"
    with transaction() as con:
        con.execute("UPDATE sources SET enabled=0")
        source_id = con.execute(
            "INSERT INTO sources(name,url,enabled,lifecycle,last_status,last_scanned_at,last_attempted_at) "
            "VALUES(?,?,1,'permanent','ok:5',?,?)",
            (
                "Moved Publisher Feed",
                "https://books.example.test/feed.xml?api_key=super-secret-token",
                good_scan,
                good_scan,
            ),
        ).lastrowid

    with pytest.raises(httpx.HTTPStatusError) as exc_info:
        asyncio.run(handle_job(f"source:{source_id}"))

    assert pinned_route.called
    assert pinned_route.calls[0].request.headers["host"] == "books.example.test"
    assert "books.example.test/feed.xml?[redacted]" in str(exc_info.value)
    assert "93.184.216.34" not in str(exc_info.value)
    assert "super-secret-token" not in str(exc_info.value)

    stored = row("SELECT * FROM sources WHERE id=?", (source_id,))
    assert stored["last_scanned_at"] == good_scan
    assert stored["last_attempted_at"] != good_scan
    assert "books.example.test/feed.xml?[redacted]" in stored["last_status"]
    assert "93.184.216.34" not in stored["last_status"]
    assert "super-secret-token" not in stored["last_status"]

    # Association pinned JSON fetches also redact query secrets directly on HTTPStatusError.
    respx.get("https://93.184.216.34/svc/books/v3/lists/overview.json").mock(
        return_value=httpx.Response(401, json={"fault": {"faultstring": "Invalid ApiKey"}})
    )
    with pytest.raises(httpx.HTTPStatusError) as nyt_exc:
        asyncio.run(
            fetch_pinned_association_json(
                "https://api.nytimes.com/svc/books/v3/lists/overview.json",
                params={"api-key": "nyt-inline-secret"},
                provider="nyt",
                request_key="overview",
                source_label="NYT Overview",
                timeout_seconds=5.0,
                max_bytes=65536,
            )
        )
    assert "api.nytimes.com/svc/books/v3/lists/overview.json?[redacted]" in str(nyt_exc.value)
    assert "93.184.216.34" not in str(nyt_exc.value)
    assert "nyt-inline-secret" not in str(nyt_exc.value)

    # Despite last_scanned_at being days old, scheduling uses last_attempted_at.
    now = datetime.now(UTC)
    assert [s["id"] for s in source_sync_due_sources(now)] == []
    after_retry_floor = now + timedelta(seconds=SOURCE_SYNC_ERROR_RETRY_SECONDS + 5)
    assert [s["id"] for s in source_sync_due_sources(after_retry_floor)] == [source_id]


@respx.mock
def test_pinned_transport_errors_also_hide_resolved_ip(monkeypatch):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )
    respx.get("https://93.184.216.34/timeout").mock(
        side_effect=httpx.ConnectTimeout(
            "Timed out connecting to 93.184.216.34:443 (ref 93.184.216.340)"
        )
    )
    with pytest.raises(httpx.ConnectTimeout) as exc_info:
        asyncio.run(fetch_bytes("https://books.example.test/timeout?token=secret-query"))

    assert "books.example.test:443" in str(exc_info.value)
    assert "93.184.216.34:" not in str(exc_info.value)
    assert "93.184.216.340" in str(exc_info.value)
    assert "secret-query" not in str(exc_info.value)
    assert exc_info.value.request.url.host == "books.example.test"

    assert (
        sanitize_pinned_error_message(
            "connect [2001:db8::1]:443 vs 2001:db8::10",
            address="2001:db8::1",
            hostname="books.example.test",
        )
        == "connect books.example.test:443 vs 2001:db8::10"
    )


def test_empty_and_zero_match_filter_scans_retain_candidates_and_guard_one_time_sources(
    database, monkeypatch
):
    good_scan = "2026-04-08T09:15:00+00:00"
    with transaction() as con:
        con.execute("UPDATE sources SET enabled=0")
        source_id = con.execute(
            "INSERT INTO sources(name,url,enabled,lifecycle,filters,last_status,last_scanned_at,last_attempted_at) "
            "VALUES(?,?,1,'permanent',?,?,?,?)",
            (
                "Strict Genre Feed",
                "https://example.com/strict",
                json.dumps({"include_genres": ["hard sci-fi"]}),
                "ok:2",
                good_scan,
                good_scan,
            ),
        ).lastrowid
        con.execute(
            "INSERT INTO candidates(title,author,source_id,status,normalized_key) VALUES(?,?,?,?,?)",
            ("Existing New", "Author One", source_id, "new", "existing new author one"),
        )
        con.execute(
            "INSERT INTO candidates(title,author,source_id,status,normalized_key) VALUES(?,?,?,?,?)",
            (
                "Existing Recommended",
                "Author Two",
                source_id,
                "recommended",
                "existing recommended author two",
            ),
        )
        one_time_filtered_id = con.execute(
            "INSERT INTO sources(name,url,enabled,lifecycle,filters) VALUES(?,?,1,'one_time',?)",
            (
                "One-Time Filtered",
                "https://example.com/one-time-filtered",
                json.dumps({"include_genres": ["hard sci-fi"]}),
            ),
        ).lastrowid
        one_time_empty_id = con.execute(
            "INSERT INTO sources(name,url,enabled,lifecycle) VALUES(?,?,1,'one_time')",
            ("One-Time Empty", "https://example.com/one-time-empty"),
        ).lastrowid

    async def non_empty_romance_feed(_url):
        return "application/json", [
            {"title": "Unmatched Book", "author": "Author Three", "genres": ["Romance"]}
        ]

    async def no_enrichment(items):
        return items

    async def no_audit(*_args, **_kwargs):
        return {"checked": 0, "accepted": 0, "quarantined": 0, "rejected": 0}

    monkeypatch.setattr("afterword_engine.ingestion._fetch_and_parse_source", non_empty_romance_feed)
    monkeypatch.setattr("afterword_engine.ingestion.enrich_book_metadata", no_enrichment)
    monkeypatch.setattr("afterword_engine.main.audit_candidates", no_audit)

    source = row("SELECT * FROM sources WHERE id=?", (source_id,))
    assert asyncio.run(scan_source(source)) == 0
    after_filtered = row("SELECT * FROM sources WHERE id=?", (source_id,))
    assert after_filtered["last_status"] == "filtered:0"
    assert after_filtered["last_scanned_at"] == good_scan
    assert after_filtered["last_attempted_at"] != good_scan
    retained_statuses = {
        c["title"]: c["status"]
        for c in rows("SELECT title,status FROM candidates WHERE source_id=?", (source_id,))
    }
    assert retained_statuses == {
        "Existing New": "new",
        "Existing Recommended": "recommended",
    }

    # One-time source with 0 filter matches keeps last_scanned_at None, records
    # last_attempted_at + filtered:0, and trips already_scanned on subsequent runs.
    first_filtered_job = asyncio.run(handle_job(f"source:{one_time_filtered_id}"))
    assert first_filtered_job["collected"] == 0
    one_time_filtered = row("SELECT * FROM sources WHERE id=?", (one_time_filtered_id,))
    assert one_time_filtered["last_scanned_at"] is None
    assert one_time_filtered["last_attempted_at"] is not None
    assert one_time_filtered["last_status"] == "filtered:0"
    assert asyncio.run(handle_job(f"source:{one_time_filtered_id}")) == {
        "source_id": one_time_filtered_id,
        "skipped": "already_scanned",
    }

    async def empty_upstream_feed(_url):
        return "application/json", []

    with transaction() as con:
        con.execute(
            "UPDATE candidates SET status='recommended' WHERE source_id=? AND title='Existing Recommended'",
            (source_id,),
        )
    monkeypatch.setattr("afterword_engine.ingestion._fetch_and_parse_source", empty_upstream_feed)
    assert asyncio.run(scan_source(after_filtered)) == 0
    after_empty = row("SELECT * FROM sources WHERE id=?", (source_id,))
    assert after_empty["last_status"] == "empty:0"
    assert after_empty["last_scanned_at"] == good_scan
    retained_after_empty = {
        c["title"]: c["status"]
        for c in rows("SELECT title,status FROM candidates WHERE source_id=?", (source_id,))
    }
    assert retained_after_empty == {
        "Existing New": "new",
        "Existing Recommended": "recommended",
    }

    # One-time source with empty upstream also trips already_scanned until explicitly re-enabled or edited.
    first_empty_job = asyncio.run(handle_job(f"source:{one_time_empty_id}"))
    assert first_empty_job["collected"] == 0
    one_time_empty = row("SELECT * FROM sources WHERE id=?", (one_time_empty_id,))
    assert one_time_empty["last_scanned_at"] is None
    assert one_time_empty["last_attempted_at"] is not None
    assert one_time_empty["last_status"] == "empty:0"
    assert asyncio.run(handle_job(f"source:{one_time_empty_id}")) == {
        "source_id": one_time_empty_id,
        "skipped": "already_scanned",
    }

    with TestClient(app, headers=_auth_headers()) as client:
        assert client.put(f"/api/sources/{one_time_empty_id}/toggle").status_code == 200
        re_enabled = client.put(f"/api/sources/{one_time_empty_id}/toggle")
        assert re_enabled.status_code == 200
        reset_row = row("SELECT last_scanned_at, last_attempted_at FROM sources WHERE id=?", (one_time_empty_id,))
        assert reset_row == {
            "last_scanned_at": None,
            "last_attempted_at": one_time_empty["last_attempted_at"],
        }


@respx.mock
def test_update_source_edits_url_toggles_lifecycles_both_ways_and_rescans_one_time(database, monkeypatch):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )
    with transaction() as con:
        source_id = con.execute(
            "INSERT INTO sources(name,url,enabled,lifecycle,last_status,last_scanned_at) "
            "VALUES(?,?,1,'one_time','ok:1','2026-04-01T00:00:00Z')",
            ("Editable One-Time", "https://books.example.test/v1"),
        ).lastrowid
        disabled_id = con.execute(
            "INSERT INTO sources(name,url,enabled,lifecycle) VALUES(?,?,0,'permanent')",
            ("Disabled Feed", "https://books.example.test/disabled-v1"),
        ).lastrowid

    respx.get("https://93.184.216.34/v2").mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": "application/rss+xml"},
            text=(
                "<?xml version='1.0' encoding='UTF-8'?>"
                "<rss version='2.0'><channel><title>Books</title>"
                "<item><title>Reloaded One-Time Book</title><author>Jane Doe</author>"
                "<link>https://books.example.test/book-1</link></item>"
                "</channel></rss>"
            ),
        )
    )
    respx.get(OPEN_LIBRARY_SEARCH).mock(return_value=httpx.Response(200, json={"docs": []}))
    respx.get(GOOGLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"items": []}))

    with TestClient(app, headers=_auth_headers()) as client:
        # Reject inline NYT credentials on URL update
        nyt_attempt = client.put(
            f"/api/sources/{source_id}",
            json={
                "url": "https://api.nytimes.com/svc/books/v3/lists/overview.json?api-key=leak-me"
            },
        )
        assert nyt_attempt.status_code == 400
        assert "leak-me" not in nyt_attempt.text

        # Disabled sources save URL/filter edits without queuing a background scan job
        disabled_edit = client.put(
            f"/api/sources/{disabled_id}",
            json={"url": "https://books.example.test/disabled-v2"},
        )
        assert disabled_edit.status_code == 200
        assert disabled_edit.json()["job_id"] is None

        # Edit URL on one_time source -> clears last_scanned_at and queues rescan
        edited = client.put(
            f"/api/sources/{source_id}",
            json={"url": "https://books.example.test/v2"},
        )
        assert edited.status_code == 200
        assert edited.json()["url"] == "https://books.example.test/v2"
        assert edited.json()["lifecycle"] == "one_time"
        assert edited.json()["job_id"] is not None

        cleared = row("SELECT url,last_scanned_at FROM sources WHERE id=?", (source_id,))
        assert cleared["url"] == "https://books.example.test/v2"
        assert cleared["last_scanned_at"] is None

        # Running the queued source job rescans the edited one_time source
        job_result = asyncio.run(handle_job(f"source:{source_id}"))
        assert job_result["collected"] == 1
        assert row("SELECT last_scanned_at FROM sources WHERE id=?", (source_id,))["last_scanned_at"] is not None
        assert row("SELECT 1 FROM candidates WHERE title='Reloaded One-Time Book'") is not None

        # Toggle one_time -> permanent -> one_time
        to_permanent = client.put(
            f"/api/sources/{source_id}",
            json={"lifecycle": "permanent"},
        )
        assert to_permanent.status_code == 200
        assert to_permanent.json()["lifecycle"] == "permanent"
        assert to_permanent.json()["job_id"] is not None

        to_one_time = client.put(
            f"/api/sources/{source_id}",
            json={"lifecycle": "one_time"},
        )
        assert to_one_time.status_code == 200
        assert to_one_time.json()["lifecycle"] == "one_time"


@pytest.mark.parametrize(
    ("status_code", "payload"),
    [
        (429, {"error": {"code": 429, "message": "Rate limit exceeded"}}),
        (
            403,
            {
                "error": {
                    "code": 403,
                    "message": "Quota exceeded for quota metric",
                    "errors": [{"reason": "rateLimitExceeded"}],
                }
            },
        ),
        (503, {"error": {"code": 503, "message": "Service temporarily unavailable"}}),
    ],
)
@respx.mock
def test_sparse_candidates_and_reads_hitting_transient_catalog_errors_retry_after_24_hours(
    database, status_code, payload
):
    t0 = datetime(2026, 4, 15, 12, 0, 0, tzinfo=UTC)
    with transaction() as con:
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM reads")
        source_id = con.execute(
            "INSERT INTO sources(name,url,enabled) VALUES('Catalog Test','https://example.com/catalog',1)"
        ).lastrowid
        candidate_id = con.execute(
            """INSERT INTO candidates(
                title,author,description,cover_url,source_url,source_id,
                release_date,date_kind,genres,isbn13,status,normalized_key
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                "Sparse Book",
                "Test Author",
                "",
                "https://covers.openlibrary.org/b/id/12345-L.jpg",
                "https://example.com/book",
                source_id,
                "2026-05-01",
                "day",
                '["Science fiction"]',
                "9780441172719",
                "recommended",
                "sparse book test author",
            ),
        ).lastrowid
        con.execute(
            """UPDATE candidate_quality
            SET quality_status='accepted',
                metadata_version=?,
                metadata_checked_at=NULL
            WHERE candidate_id=?""",
            (METADATA_NORMALIZATION_VERSION, candidate_id),
        )
        read_id = con.execute(
            "INSERT INTO reads(title,author,isbn,rating,source) VALUES(?,?,?,?,?)",
            ("Sparse Book", "Test Author", "9780441172719", 5, "manual"),
        ).lastrowid

    respx.get(OPEN_LIBRARY_SEARCH).mock(return_value=httpx.Response(200, json={"docs": []}))
    google_route = respx.get(GOOGLE_BOOKS_SEARCH).mock(
        return_value=httpx.Response(status_code, json=payload)
    )

    asyncio.run(refresh_missing_candidate_metadata(now=t0))
    quality = row("SELECT * FROM candidate_quality WHERE candidate_id=?", (candidate_id,))
    assert quality["metadata_retry_status"] == "google_books_transient"
    assert quality["metadata_checked_at"] is not None

    # Candidate is not due after 23 hours, due after 25 hours (instead of 30 days)
    assert candidate_metadata_refresh_remaining(now=t0 + timedelta(hours=23)) == 0
    assert candidate_metadata_refresh_remaining(now=t0 + timedelta(hours=25)) == 1

    # Read metadata also treats 429 / quota-403 / 503 as transient (retries after 24h)
    asyncio.run(refresh_read_metadata())
    now_utc = datetime.now(UTC)
    with transaction() as con:
        con.execute(
            "UPDATE read_metadata SET metadata_checked_at=? WHERE read_id=?",
            ((now_utc - timedelta(hours=23)).isoformat(), read_id),
        )
    assert read_metadata_refresh_remaining() == 0
    with transaction() as con:
        con.execute(
            "UPDATE read_metadata SET metadata_checked_at=? WHERE read_id=?",
            ((now_utc - timedelta(hours=25)).isoformat(), read_id),
        )
    assert read_metadata_refresh_remaining() == 1

    google_route.mock(
        return_value=httpx.Response(
            200,
            json={
                "items": [
                    {
                        "id": "gb-sparse-1",
                        "volumeInfo": {
                            "title": "Sparse Book",
                            "authors": ["Test Author"],
                            "description": "Recovered synopsis after 24-hour retry.",
                            "industryIdentifiers": [
                                {"type": "ISBN_13", "identifier": "9780441172719"}
                            ],
                        },
                    }
                ]
            },
        )
    )
    updated_count = asyncio.run(
        refresh_missing_candidate_metadata(now=t0 + timedelta(hours=25))
    )
    assert updated_count >= 1
    refreshed_candidate = row("SELECT description FROM candidates WHERE id=?", (candidate_id,))
    refreshed_quality = row(
        "SELECT metadata_retry_status FROM candidate_quality WHERE candidate_id=?",
        (candidate_id,),
    )
    assert refreshed_candidate["description"] == "Recovered synopsis after 24-hour retry."
    assert refreshed_quality["metadata_retry_status"] == ""


@pytest.mark.parametrize(
    ("status_code", "payload", "expected_retry_status"),
    [
        (400, {"error": {"code": 400, "message": "API key not valid"}}, "google_books_error"),
        (401, {"error": {"code": 401, "message": "Invalid Credentials"}}, "google_books_error"),
        (
            403,
            {
                "error": {
                    "code": 403,
                    "message": "The caller does not have permission",
                    "errors": [{"reason": "forbidden"}],
                }
            },
            "google_books_error",
        ),
        (404, {"error": {"code": 404, "message": "Volume not found"}}, ""),
    ],
)
@respx.mock
def test_permanent_and_credential_catalog_errors_do_not_retry_every_24_hours(
    database, status_code, payload, expected_retry_status
):
    t0 = datetime(2026, 4, 15, 12, 0, 0, tzinfo=UTC)
    with transaction() as con:
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM reads")
        source_id = con.execute(
            "INSERT INTO sources(name,url,enabled) VALUES('Catalog Test','https://example.com/catalog',1)"
        ).lastrowid
        candidate_id = con.execute(
            """INSERT INTO candidates(
                title,author,description,cover_url,source_url,source_id,
                release_date,date_kind,genres,isbn13,status,normalized_key
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                "Permanent Miss Book",
                "Test Author",
                "",
                "https://covers.openlibrary.org/b/id/12345-L.jpg",
                "https://example.com/book",
                source_id,
                "2026-05-01",
                "day",
                '["Science fiction"]',
                "9780441172719",
                "recommended",
                "permanent miss book test author",
            ),
        ).lastrowid
        con.execute(
            """UPDATE candidate_quality
            SET quality_status='accepted',
                metadata_version=?,
                metadata_checked_at=NULL
            WHERE candidate_id=?""",
            (METADATA_NORMALIZATION_VERSION, candidate_id),
        )
        read_id = con.execute(
            "INSERT INTO reads(title,author,isbn,rating,source) VALUES(?,?,?,?,?)",
            ("Permanent Miss Book", "Test Author", "9780441172719", 5, "manual"),
        ).lastrowid

    respx.get(OPEN_LIBRARY_SEARCH).mock(return_value=httpx.Response(200, json={"docs": []}))
    respx.get(GOOGLE_BOOKS_SEARCH).mock(return_value=httpx.Response(status_code, json=payload))

    asyncio.run(refresh_missing_candidate_metadata(now=t0))
    quality = row("SELECT * FROM candidate_quality WHERE candidate_id=?", (candidate_id,))
    assert quality["metadata_retry_status"] == expected_retry_status
    assert quality["metadata_checked_at"] is not None

    # Permanent 404s and 400/401/403 credential errors must NOT spin every 24h;
    # they wait the full 30-day cooldown unless unlocked by saving a new Google key.
    assert candidate_metadata_refresh_remaining(now=t0 + timedelta(hours=25)) == 0
    assert candidate_metadata_refresh_remaining(now=t0 + timedelta(days=31)) == 1

    asyncio.run(refresh_read_metadata())
    now_utc = datetime.now(UTC)
    with transaction() as con:
        con.execute(
            "UPDATE read_metadata SET metadata_checked_at=? WHERE read_id=?",
            ((now_utc - timedelta(hours=25)).isoformat(), read_id),
        )
    assert read_metadata_refresh_remaining() == 0
    with transaction() as con:
        con.execute(
            "UPDATE read_metadata SET metadata_checked_at=? WHERE read_id=?",
            ((now_utc - timedelta(days=31)).isoformat(), read_id),
        )
    assert read_metadata_refresh_remaining() == 1


@respx.mock
def test_google_books_key_validation_scopes_lockout_clearing_and_defers_transient_failures(database):
    locked_at = datetime.now(UTC).isoformat(timespec="microseconds")
    with transaction() as con:
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES('association_google_books_api_key',?,1) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value,secret=1",
            (seal("existing-good-key"),),
        )
        google_candidate_id = con.execute(
            """INSERT INTO candidates(
                title,author,description,cover_url,source_url,status,normalized_key
            ) VALUES(?,?,?,?,?,?,?)""",
            (
                "Google Locked Candidate",
                "Author Name",
                "",
                "https://placehold.co/640x960",
                "https://example.com/google-locked",
                "recommended",
                "google locked candidate author name",
            ),
        ).lastrowid
        con.execute(
            """UPDATE candidate_quality
            SET quality_status='accepted',
                metadata_version=?,
                metadata_checked_at=?,
                metadata_retry_status='google_books_error'
            WHERE candidate_id=?""",
            (METADATA_NORMALIZATION_VERSION, locked_at, google_candidate_id),
        )
        openlibrary_candidate_id = con.execute(
            """INSERT INTO candidates(
                title,author,description,cover_url,source_url,status,normalized_key
            ) VALUES(?,?,?,?,?,?,?)""",
            (
                "OpenLibrary Transient Candidate",
                "Author OL",
                "",
                "https://placehold.co/640x960",
                "https://example.com/ol-locked",
                "recommended",
                "openlibrary transient candidate author ol",
            ),
        ).lastrowid
        con.execute(
            """UPDATE candidate_quality
            SET quality_status='accepted',
                metadata_version=?,
                metadata_checked_at=?,
                metadata_retry_status='transient'
            WHERE candidate_id=?""",
            (METADATA_NORMALIZATION_VERSION, locked_at, openlibrary_candidate_id),
        )
        rejected_google_id = con.execute(
            """INSERT INTO candidates(
                title,author,description,cover_url,source_url,status,normalized_key
            ) VALUES(?,?,?,?,?,?,?)""",
            (
                "Rejected Candidate",
                "Author Rejected",
                "",
                "",
                "https://example.com/rejected",
                "rejected",
                "rejected candidate author rejected",
            ),
        ).lastrowid
        con.execute(
            """UPDATE candidate_quality
            SET quality_status='quarantine',
                metadata_checked_at=?,
                metadata_retry_status='google_books_transient',
                flags_json='["catalog_provider_unavailable"]'
            WHERE candidate_id=?""",
            (locked_at, rejected_google_id),
        )
        google_quarantined_id = con.execute(
            """INSERT INTO candidates(
                title,author,description,cover_url,source_url,status,normalized_key
            ) VALUES(?,?,?,?,?,?,?)""",
            (
                "Google Throttled Candidate",
                "Author Two",
                "",
                "",
                "https://example.com/google-throttled",
                "new",
                "google throttled candidate author two",
            ),
        ).lastrowid
        con.execute(
            """UPDATE candidate_quality
            SET quality_status='quarantine',
                metadata_retry_status='google_books_transient',
                flags_json='["catalog_provider_unavailable","catalog_provider_rate_limited"]'
            WHERE candidate_id=?""",
            (google_quarantined_id,),
        )
        other_quarantined_id = con.execute(
            """INSERT INTO candidates(
                title,author,description,cover_url,source_url,status,normalized_key
            ) VALUES(?,?,?,?,?,?,?)""",
            (
                "OpenLibrary Throttled Candidate",
                "Author Other",
                "",
                "",
                "https://example.com/other-throttled",
                "new",
                "openlibrary throttled candidate author other",
            ),
        ).lastrowid
        con.execute(
            """UPDATE candidate_quality
            SET quality_status='quarantine',
                metadata_retry_status='',
                flags_json='["catalog_provider_unavailable"]'
            WHERE candidate_id=?""",
            (other_quarantined_id,),
        )
        google_read_id = con.execute(
            "INSERT INTO reads(title,author,isbn,rating,source) VALUES(?,?,?,?,?)",
            ("Google Read Book", "Author Three", "9780441172719", 5, "manual"),
        ).lastrowid
        con.execute(
            """INSERT INTO read_metadata(
                read_id,verified_work_id,identity_hash,description,genres,cover_url,metadata_provenance,metadata_checked_at
            ) VALUES(?,?,?,?,?,?,?,?)""",
            (
                google_read_id,
                "",
                "hash-google",
                "",
                "[]",
                "",
                json.dumps(
                    {
                        "last_attempt": {
                            "attempt_status": "no_verified_match",
                            "fetch_trace": [
                                {"provider": "openlibrary", "status": "empty"},
                                {"provider": "google_books", "status": "credential_error", "http_status": 400},
                            ],
                        }
                    }
                ),
                locked_at,
            ),
        )
        other_read_id = con.execute(
            "INSERT INTO reads(title,author,isbn,rating,source) VALUES(?,?,?,?,?)",
            ("OpenLibrary Read Book", "Author Four", "9780261103573", 4, "manual"),
        ).lastrowid
        con.execute(
            """INSERT INTO read_metadata(
                read_id,verified_work_id,identity_hash,description,genres,cover_url,metadata_provenance,metadata_checked_at
            ) VALUES(?,?,?,?,?,?,?,?)""",
            (
                other_read_id,
                "",
                "hash-ol",
                "",
                "[]",
                "",
                json.dumps(
                    {
                        "last_attempt": {
                            "attempt_status": "provider_unavailable",
                            "fetch_trace": [
                                {"provider": "openlibrary", "status": "server_error", "http_status": 503}
                            ],
                        }
                    }
                ),
                locked_at,
            ),
        )

    probe_route = respx.get(GOOGLE_BOOKS_SEARCH).mock(
        return_value=httpx.Response(
            401,
            json={
                "error": {
                    "code": 401,
                    "message": "Invalid Credentials for invalid-secret-key",
                }
            },
        )
    )

    with TestClient(app, headers=_auth_headers()) as client:
        rejected = client.put(
            "/api/settings/google-books",
            json={"api_key": "invalid-secret-key", "clear": False},
        )
        assert rejected.status_code == 400
        assert "Google Books rejected the API key" in rejected.json()["detail"]
        assert "invalid-secret-key" not in rejected.text
        assert (
            row(
                "SELECT metadata_checked_at FROM candidate_quality WHERE candidate_id=?",
                (google_candidate_id,),
            )["metadata_checked_at"]
            == locked_at
        )

        # Transient upstream network or 5xx failure during key save does NOT block saving the key.
        probe_route.mock(
            side_effect=httpx.ConnectTimeout("Timed out reaching Google Books with transient-valid-key")
        )
        deferred = client.put(
            "/api/settings/google-books",
            json={"api_key": "transient-valid-key", "clear": False},
        )
        assert deferred.status_code == 200
        deferred_body = deferred.json()
        assert deferred_body["saved"] is True
        assert deferred_body["google_books_api_key_set"] is True
        assert deferred_body["validation_status"] == "deferred"
        assert "Could not reach Google Books right now" in deferred_body["validation_warning"]
        assert "transient-valid-key" not in deferred.text

        probe_route.mock(
            return_value=httpx.Response(
                503,
                json={"error": {"code": 503, "message": "Backend unavailable for transient-503-key"}},
            )
        )
        deferred_503 = client.put(
            "/api/settings/google-books",
            json={"api_key": "transient-503-key", "clear": False},
        )
        assert deferred_503.status_code == 200
        assert deferred_503.json()["validation_status"] == "deferred"
        assert "HTTP 503 during live verification" in deferred_503.json()["validation_warning"]
        assert "transient-503-key" not in deferred_503.text

        # Verified save succeeds with verified status.
        probe_route.mock(
            return_value=httpx.Response(
                200,
                json={"kind": "books#volumes", "totalItems": 1, "items": [{"id": "dune"}]},
            )
        )
        accepted = client.put(
            "/api/settings/google-books",
            json={"api_key": "verified-google-key", "clear": False},
        )
        assert accepted.status_code == 200
        body = accepted.json()
        assert body["saved"] is True
        assert body["google_books_api_key_set"] is True
        assert body["validation_status"] == "verified"
        assert "validation_warning" not in body
        assert body["job_ids"]["metadata"] is not None
        assert body["job_ids"]["read_metadata"] is not None

    # Google-locked rows were cleared/requeued:
    cleared_quality = row(
        "SELECT metadata_checked_at,metadata_retry_status FROM candidate_quality WHERE candidate_id=?",
        (google_candidate_id,),
    )
    assert cleared_quality == {"metadata_checked_at": None, "metadata_retry_status": ""}
    assert (
        row("SELECT quality_status FROM candidate_quality WHERE candidate_id=?", (google_quarantined_id,))[
            "quality_status"
        ]
        == "pending"
    )
    assert (
        row("SELECT metadata_checked_at FROM read_metadata WHERE read_id=?", (google_read_id,))[
            "metadata_checked_at"
        ]
        is None
    )

    # Non-Google rows and rejected candidates were NOT touched:
    assert row(
        "SELECT metadata_checked_at,metadata_retry_status FROM candidate_quality WHERE candidate_id=?",
        (openlibrary_candidate_id,),
    ) == {"metadata_checked_at": locked_at, "metadata_retry_status": "transient"}
    assert row(
        "SELECT quality_status,metadata_checked_at FROM candidate_quality WHERE candidate_id=?",
        (rejected_google_id,),
    ) == {"quality_status": "quarantine", "metadata_checked_at": locked_at}
    assert (
        row("SELECT quality_status FROM candidate_quality WHERE candidate_id=?", (other_quarantined_id,))[
            "quality_status"
        ]
        == "quarantine"
    )
    assert (
        row("SELECT metadata_checked_at FROM read_metadata WHERE read_id=?", (other_read_id,))[
            "metadata_checked_at"
        ]
        == locked_at
    )

    queued_kinds = {
        job["kind"]
        for job in rows("SELECT kind FROM jobs WHERE status='queued'")
    }
    assert {"metadata", "read_metadata"} <= queued_kinds


@respx.mock
def test_post_audit_marks_all_unverified_sources_and_prevents_one_time_rescan_loops(
    database, monkeypatch
):
    from afterword_engine.quality import APPLE_BOOKS_SEARCH, QUALITY_VERSION, audit_candidates

    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )
    with transaction() as con:
        con.execute("UPDATE sources SET enabled=0")
        con.execute("DELETE FROM candidates")
        perm_id = con.execute(
            "INSERT INTO sources(name,url,enabled,kind,lifecycle) VALUES(?,?,1,'web','permanent')",
            ("Blog Bylines RSS", "https://blog.example.test/rss.xml"),
        ).lastrowid
        one_time_id = con.execute(
            "INSERT INTO sources(name,url,enabled,kind,lifecycle) VALUES(?,?,1,'web','one_time')",
            ("One-Time Unverified", "https://blog.example.test/one-time.xml"),
        ).lastrowid
        kept_source_id = con.execute(
            "INSERT INTO sources(name,url,enabled,kind,lifecycle,last_status,last_scanned_at) "
            "VALUES(?,?,1,'web','permanent','ok:1','2026-04-10T00:00:00+00:00')",
            ("Partially Verified Feed", "https://blog.example.test/partial.xml"),
        ).lastrowid
        kept_cand_id = con.execute(
            "INSERT INTO candidates(title,author,source_id,status,normalized_key) VALUES(?,?,?,?,?)",
            ("Verified Classic", "Ursula K. Le Guin", kept_source_id, "recommended", "verified classic ursula k le guin"),
        ).lastrowid
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',audit_version=?,audited_at=CURRENT_TIMESTAMP "
            "WHERE candidate_id=?",
            (QUALITY_VERSION, kept_cand_id),
        )

    unverifiable_rss = """<?xml version="1.0"?>
    <rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/">
      <channel><title>General Blog</title>
        <item>
          <title>Why We Rearranged Our Front Table</title>
          <dc:creator>Store Columnist</dc:creator>
          <link>https://blog.example.test/posts/front-table</link>
        </item>
        <item>
          <title>Monthly Reading Challenge Signup</title>
          <link>https://blog.example.test/posts/signup</link>
        </item>
      </channel>
    </rss>"""

    partial_rss = """<?xml version="1.0"?>
    <rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/">
      <channel><title>Mixed Blog</title>
        <item>
          <title>Verified Classic by Ursula K. Le Guin</title>
          <link>https://blog.example.test/books/verified-classic</link>
        </item>
        <item>
          <title>Why We Rearranged Our Front Table</title>
          <dc:creator>Store Columnist</dc:creator>
          <link>https://blog.example.test/posts/front-table</link>
        </item>
      </channel>
    </rss>"""

    def feed_router(request: httpx.Request) -> httpx.Response:
        body = partial_rss if request.url.path == "/partial.xml" else unverifiable_rss
        return httpx.Response(
            200, headers={"content-type": "application/rss+xml"}, text=body
        )

    respx.get(url__regex=r"^https://93\.184\.216\.34/.*").mock(side_effect=feed_router)
    respx.get(OPEN_LIBRARY_SEARCH).mock(return_value=httpx.Response(200, json={"docs": []}))
    respx.get(GOOGLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"items": []}))
    respx.get(APPLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"results": []}))

    perm_scan = asyncio.run(handle_job(f"source:{perm_id}"))
    assert perm_scan["collected"] == 2
    perm_scanned_at = row("SELECT last_scanned_at FROM sources WHERE id=?", (perm_id,))[
        "last_scanned_at"
    ]
    assert perm_scanned_at is not None

    one_time_scan = asyncio.run(handle_job(f"source:{one_time_id}"))
    assert one_time_scan["collected"] == 2
    one_time_scanned_at = row("SELECT last_scanned_at FROM sources WHERE id=?", (one_time_id,))[
        "last_scanned_at"
    ]
    assert one_time_scanned_at is not None

    partial_scan = asyncio.run(handle_job(f"source:{kept_source_id}"))
    assert partial_scan["collected"] == 2

    perm_after = row("SELECT last_status,last_scanned_at FROM sources WHERE id=?", (perm_id,))
    assert perm_after["last_status"] == "unverified:0"
    assert perm_after["last_scanned_at"] == perm_scanned_at

    one_time_after = row(
        "SELECT last_status,last_scanned_at FROM sources WHERE id=?", (one_time_id,)
    )
    assert one_time_after["last_status"] == "unverified:0"
    assert one_time_after["last_scanned_at"] == one_time_scanned_at

    # Source that still has a previously accepted candidate stays healthy and keeps its book.
    partial_after = row("SELECT last_status FROM sources WHERE id=?", (kept_source_id,))
    assert partial_after["last_status"].startswith("ok:")
    assert (
        row("SELECT status FROM candidates WHERE id=?", (kept_cand_id,))["status"]
        == "recommended"
    )

    # Completed one_time source with unverified:0 does not re-enter scan loops.
    assert asyncio.run(handle_job(f"source:{one_time_id}")) == {
        "source_id": one_time_id,
        "skipped": "already_scanned",
    }

    # If catalog recovery later accepts a quarantined candidate, status recovers from unverified:0 to ok:1.
    respx.get(OPEN_LIBRARY_SEARCH).mock(
        return_value=httpx.Response(
            200,
            json={
                "docs": [
                    {
                        "key": "/works/OL999999W",
                        "title": "Why We Rearranged Our Front Table",
                        "author_name": ["Store Columnist"],
                    }
                ]
            },
        )
    )
    with transaction() as con:
        con.execute(
            "UPDATE candidate_quality SET quality_status='pending' "
            "WHERE candidate_id IN (SELECT id FROM candidates WHERE source_id=?)",
            (perm_id,),
        )
    recovery_job = row("SELECT id FROM jobs LIMIT 1")
    asyncio.run(audit_candidates(only_pending=True))
    from afterword_engine.main import _reconcile_post_audit_sources

    _reconcile_post_audit_sources()
    assert row("SELECT last_status FROM sources WHERE id=?", (perm_id,))["last_status"] == "ok:1"
    _ = recovery_job


@respx.mock
def test_outage_scan_records_deferred_status_and_source_refresh_resets_only_outage_quarantines(
    database, monkeypatch
):
    from afterword_engine.quality import (
        APPLE_BOOKS_SEARCH,
        QUALITY_VERSION,
    )

    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )

    with transaction() as con:
        con.execute("UPDATE sources SET enabled=0")
        con.execute("DELETE FROM candidates")
        perm_id = con.execute(
            "INSERT INTO sources(name,url,enabled,kind,lifecycle) VALUES(?,?,1,'web','permanent')",
            ("Outage Feed", "https://feed.example.test/outage.xml"),
        ).lastrowid
        one_time_id = con.execute(
            "INSERT INTO sources(name,url,enabled,kind,lifecycle) VALUES(?,?,1,'web','one_time')",
            ("One-Time Outage", "https://feed.example.test/one-time-outage.xml"),
        ).lastrowid

    outage_rss = """<?xml version="1.0"?>
    <rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/">
      <channel><title>Outage Books</title>
        <item>
          <title>Children of Time</title>
          <dc:creator>Adrian Tchaikovsky</dc:creator>
          <link>https://feed.example.test/books/children-of-time</link>
        </item>
        <item>
          <title>Project Hail Mary</title>
          <dc:creator>Andy Weir</dc:creator>
          <link>https://feed.example.test/books/project-hail-mary</link>
        </item>
      </channel>
    </rss>"""

    respx.get(url__regex=r"^https://93\.184\.216\.34/.*").mock(
        return_value=httpx.Response(
            200, headers={"content-type": "application/rss+xml"}, text=outage_rss
        )
    )
    ol_route = respx.get(OPEN_LIBRARY_SEARCH).mock(
        return_value=httpx.Response(503, json={"error": "Service Unavailable"})
    )
    gb_route = respx.get(GOOGLE_BOOKS_SEARCH).mock(
        return_value=httpx.Response(503, json={"error": {"code": 503, "message": "Unavailable"}})
    )
    ab_route = respx.get(APPLE_BOOKS_SEARCH).mock(
        return_value=httpx.Response(503, json={"error": "Unavailable"})
    )

    perm_result = asyncio.run(handle_job(f"source:{perm_id}"))
    assert perm_result["collected"] == 2
    assert row("SELECT last_status FROM sources WHERE id=?", (perm_id,))["last_status"] == "deferred:2"

    one_time_result = asyncio.run(handle_job(f"source:{one_time_id}"))
    assert one_time_result["collected"] == 2
    assert (
        row("SELECT last_status FROM sources WHERE id=?", (one_time_id,))["last_status"]
        == "deferred:2"
    )
    # Deferred one_time sources are not considered completed and remain retryable.
    one_time_retry = asyncio.run(handle_job(f"source:{one_time_id}"))
    assert "skipped" not in one_time_retry
    assert (
        row("SELECT last_status FROM sources WHERE id=?", (one_time_id,))["last_status"]
        == "deferred:2"
    )

    # Add non-outage quarantined books on perm_id to verify refresh keeps them on 14-day schedule.
    with transaction() as con:
        # Mark non-outage quarantined books as shortlisted/saved so RSS pruning keeps them,
        # verifying source refresh leaves non-outage quarantines on the 14-day schedule.
        unmatched_id = con.execute(
            "INSERT INTO candidates(title,author,source_id,status,normalized_key) VALUES(?,?,?,?,?)",
            ("Unmatched Post", "Columnist A", perm_id, "saved", "unmatched post columnist a"),
        ).lastrowid
        con.execute(
            "UPDATE candidate_quality SET quality_status='quarantine',audit_version=?,audited_at=CURRENT_TIMESTAMP,"
            "flags_json='[\"catalog_unmatched\"]' WHERE candidate_id=?",
            (QUALITY_VERSION, unmatched_id),
        )
        ambiguous_id = con.execute(
            "INSERT INTO candidates(title,author,source_id,status,normalized_key) VALUES(?,?,?,?,?)",
            ("Ambiguous Post", "Columnist B", perm_id, "saved", "ambiguous post columnist b"),
        ).lastrowid
        con.execute(
            "UPDATE candidate_quality SET quality_status='quarantine',audit_version=?,audited_at=CURRENT_TIMESTAMP,"
            "flags_json='[\"catalog_match_ambiguous\"]' WHERE candidate_id=?",
            (QUALITY_VERSION, ambiguous_id),
        )

    with TestClient(app, headers=_auth_headers()) as client:
        refreshed = client.post(f"/api/sources/{perm_id}/refresh")
        assert refreshed.status_code == 200

    # Outage rows reset to pending; unmatched and ambiguous stay in quarantine.
    statuses_after_refresh_request = {
        item["title"]: item["quality_status"]
        for item in rows(
            """SELECT c.title, q.quality_status
            FROM candidates c
            JOIN candidate_quality q ON q.candidate_id = c.id
            WHERE c.source_id = ?""",
            (perm_id,),
        )
    }
    assert statuses_after_refresh_request == {
        "Children of Time": "pending",
        "Project Hail Mary": "pending",
        "Unmatched Post": "quarantine",
        "Ambiguous Post": "quarantine",
    }

    # Also verify handle_job("source:...") resets any remaining outage row directly and restores ok:N.
    with transaction() as con:
        con.execute(
            "UPDATE candidate_quality SET quality_status='quarantine',audited_at=CURRENT_TIMESTAMP,"
            "flags_json='[\"catalog_provider_unavailable\"]' "
            "WHERE candidate_id IN (SELECT id FROM candidates WHERE source_id=? AND title='Children of Time')",
            (perm_id,),
        )

    healthy_rss = """<?xml version="1.0"?>
    <rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/">
      <channel><title>Outage Books</title>
        <item>
          <title>Children of Time</title>
          <dc:creator>Adrian Tchaikovsky</dc:creator>
          <link>https://feed.example.test/books/children-of-time</link>
        </item>
        <item>
          <title>Project Hail Mary</title>
          <dc:creator>Andy Weir</dc:creator>
          <link>https://feed.example.test/books/project-hail-mary</link>
        </item>
        <item>
          <title>Unmatched Post</title>
          <dc:creator>Columnist A</dc:creator>
          <link>https://feed.example.test/posts/unmatched-post</link>
        </item>
        <item>
          <title>Ambiguous Post</title>
          <dc:creator>Columnist B</dc:creator>
          <link>https://feed.example.test/posts/ambiguous-post</link>
        </item>
      </channel>
    </rss>"""
    respx.get(url__regex=r"^https://93\.184\.216\.34/.*").mock(
        return_value=httpx.Response(
            200, headers={"content-type": "application/rss+xml"}, text=healthy_rss
        )
    )

    def healthy_ol(request: httpx.Request) -> httpx.Response:
        q = str(request.url)
        if "Children" in q:
            return httpx.Response(
                200,
                json={
                    "docs": [
                        {
                            "key": "/works/OL17352669W",
                            "title": "Children of Time",
                            "author_name": ["Adrian Tchaikovsky"],
                            "isbn": ["9780316452502"],
                        }
                    ]
                },
            )
        if "Hail+Mary" in q or "Hail%20Mary" in q:
            return httpx.Response(
                200,
                json={
                    "docs": [
                        {
                            "key": "/works/OL20877610W",
                            "title": "Project Hail Mary",
                            "author_name": ["Andy Weir"],
                            "isbn": ["9780593135204"],
                        }
                    ]
                },
            )
        return httpx.Response(200, json={"docs": []})

    ol_route.mock(side_effect=healthy_ol)
    gb_route.mock(return_value=httpx.Response(200, json={"items": []}))
    ab_route.mock(return_value=httpx.Response(200, json={"results": []}))

    asyncio.run(handle_job(f"source:{perm_id}"))
    assert row("SELECT last_status FROM sources WHERE id=?", (perm_id,))["last_status"] == "ok:4"
    final_statuses = {
        item["title"]: item["quality_status"]
        for item in rows(
            """SELECT c.title, q.quality_status
            FROM candidates c
            JOIN candidate_quality q ON q.candidate_id = c.id
            WHERE c.source_id = ?""",
            (perm_id,),
        )
    }
    assert final_statuses == {
        "Children of Time": "accepted",
        "Project Hail Mary": "accepted",
        "Unmatched Post": "quarantine",
        "Ambiguous Post": "quarantine",
    }

    # Deferred one_time source also recovers via handle_job("source:{id}"), and once ok:N it is completed.
    asyncio.run(handle_job(f"source:{one_time_id}"))
    assert row("SELECT last_status FROM sources WHERE id=?", (one_time_id,))["last_status"] == "ok:2"
    assert asyncio.run(handle_job(f"source:{one_time_id}")) == {
        "source_id": one_time_id,
        "skipped": "already_scanned",
    }


@respx.mock
def test_retry_quarantined_endpoint_queues_recovery_and_preserves_paused_manual_sweep(database):
    from afterword_engine.quality import (
        APPLE_BOOKS_SEARCH,
        QUALITY_SWEEP_ACTIVE_KEY,
        QUALITY_SWEEP_COMPLETED_AT_KEY,
        QUALITY_SWEEP_MODE_KEY,
        QUALITY_SWEEP_STARTED_AT_KEY,
        QUALITY_VERSION,
    )

    earlier_iso = (datetime.now(UTC) - timedelta(hours=1)).isoformat(timespec="microseconds")
    now_iso = datetime.now(UTC).isoformat(timespec="microseconds")

    with transaction() as con:
        con.execute("DELETE FROM candidates")
        source_id = con.execute(
            "INSERT INTO sources(name,url,enabled,kind,lifecycle,last_status,last_scanned_at) "
            "VALUES('Quarantined Feed','https://example.com/quarantined',1,'web','permanent','deferred:1',?)",
            (now_iso,),
        ).lastrowid
        accepted_id = con.execute(
            "INSERT INTO candidates(title,author,source_id,status,normalized_key) VALUES(?,?,?,?,?)",
            ("Station Eleven", "Emily St. John Mandel", source_id, "recommended", "station eleven emily st john mandel"),
        ).lastrowid
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',audit_version=?,audited_at=?,"
            "provider='openlibrary',work_id='/works/OL1W',openlibrary_work_id='/works/OL1W' "
            "WHERE candidate_id=?",
            (QUALITY_VERSION, earlier_iso, accepted_id),
        )
        outage_id = con.execute(
            "INSERT INTO candidates(title,author,source_id,status,normalized_key) VALUES(?,?,?,?,?)",
            ("Piranesi", "Susanna Clarke", source_id, "new", "piranesi susanna clarke"),
        ).lastrowid
        con.execute(
            "UPDATE candidate_quality SET quality_status='quarantine',audit_version=?,audited_at=?,"
            "flags_json='[\"catalog_provider_unavailable\"]' WHERE candidate_id=?",
            (QUALITY_VERSION, now_iso, outage_id),
        )
        unmatched_id = con.execute(
            "INSERT INTO candidates(title,author,source_id,status,normalized_key) VALUES(?,?,?,?,?)",
            ("A Memory Called Empire", "Arkady Martine", source_id, "new", "a memory called empire arkady martine"),
        ).lastrowid
        con.execute(
            "UPDATE candidate_quality SET quality_status='quarantine',audit_version=?,audited_at=?,"
            "flags_json='[\"catalog_unmatched\"]' WHERE candidate_id=?",
            (QUALITY_VERSION, now_iso, unmatched_id),
        )
        con.execute(
            "INSERT INTO jobs(id,kind,status,error,created_at,started_at,finished_at,attempts) "
            "VALUES('failed-manual-sweep-1','candidate_quality','failed','Sweep paused earlier',?,?,?,1)",
            (now_iso, now_iso, now_iso),
        )
        for key, val in (
            (QUALITY_SWEEP_MODE_KEY, "full"),
            (QUALITY_SWEEP_STARTED_AT_KEY, now_iso),
            (QUALITY_SWEEP_ACTIVE_KEY, "1"),
            (QUALITY_SWEEP_COMPLETED_AT_KEY, ""),
        ):
            con.execute(
                "INSERT INTO settings(key,value,secret) VALUES(?,?,1) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value,secret=1",
                (key, val),
            )

    with TestClient(app, headers=_auth_headers()) as client:
        before_quality = client.get("/api/candidates/quality").json()
        assert before_quality["quarantine_outage_count"] == 1
        assert before_quality["audit"]["status"] == "failed"
        assert before_quality["audit"]["mode"] == "full"
        assert before_quality["audit"]["can_retry"] is True

        queued = client.post(
            "/api/candidates/audit",
            json={"retry_quarantined": True},
        )
        assert queued.status_code == 200
        queued_body = queued.json()
        assert queued_body["mode"] == "incremental"
        assert queued_body["retry_quarantined"] is True
        assert queued_body["remaining"] == 2
        assert queued_body["job_id"]

        # Resumable manual sweep state remains intact and separate from quarantine recovery:
        assert row(
            "SELECT value FROM settings WHERE key=?", (QUALITY_SWEEP_MODE_KEY,)
        )["value"] == "full"
        assert row(
            "SELECT value FROM settings WHERE key=?", (QUALITY_SWEEP_ACTIVE_KEY,)
        )["value"] == "1"

    job_row = row("SELECT kind, status FROM jobs WHERE id=?", (queued_body["job_id"],))
    assert job_row["kind"] == "candidate_quality_recovery"

    respx.get(OPEN_LIBRARY_SEARCH).mock(
        return_value=httpx.Response(
            200,
            json={
                "docs": [
                    {
                        "key": "/works/OL20776471W",
                        "title": "Piranesi",
                        "author_name": ["Susanna Clarke"],
                        "isbn": ["9781635575637"],
                    },
                    {
                        "key": "/works/OL20092652W",
                        "title": "A Memory Called Empire",
                        "author_name": ["Arkady Martine"],
                        "isbn": ["9781250186430"],
                    },
                ]
            },
        )
    )
    respx.get(GOOGLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"items": []}))
    respx.get(APPLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"results": []}))

    recovery_result = asyncio.run(handle_job("candidate_quality_recovery"))
    assert recovery_result["accepted"] == 2
    assert row("SELECT last_status FROM sources WHERE id=?", (source_id,))["last_status"] == "ok:3"
    # Manual full sweep remains resumable after quarantine recovery finishes:
    with TestClient(app, headers=_auth_headers()) as client:
        after_recovery_quality = client.get("/api/candidates/quality").json()
        assert after_recovery_quality["audit"]["status"] == "failed"
        assert after_recovery_quality["audit"]["mode"] == "full"
        assert after_recovery_quality["audit"]["can_retry"] is True


@respx.mock
def test_ten_book_batch_rate_limit_circuit_breaker_sends_single_probe_per_provider(
    database, monkeypatch
):
    from afterword_engine import quality as quality_module
    from afterword_engine.quality import (
        APPLE_BOOKS_SEARCH,
        audit_candidates,
    )

    secret_key = "gb-super-secret-quota-key-999"
    captured_traces: list[list[dict[str, object]]] = []
    orig_audit_one = quality_module._audit_one

    async def spy_audit_one(*args, **kwargs):
        res = await orig_audit_one(*args, **kwargs)
        prov = res.get("metadata_provenance") if isinstance(res, dict) else None
        if isinstance(prov, dict) and isinstance(prov.get("fetch_trace"), list):
            captured_traces.append(prov["fetch_trace"])
        return res

    monkeypatch.setattr(quality_module, "_audit_one", spy_audit_one)

    with transaction() as con:
        con.execute("DELETE FROM candidates")
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES('association_google_books_api_key',?,1) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value,secret=1",
            (seal(secret_key),),
        )
        source_id = con.execute(
            "INSERT INTO sources(name,url,enabled) VALUES('Batch Source','https://example.com/batch',1)"
        ).lastrowid
        candidate_ids = [
            con.execute(
                "INSERT INTO candidates(title,author,source_id,status,normalized_key) VALUES(?,?,?,?,?)",
                (
                    f"Quota Batch Book {idx}",
                    f"Batch Author {idx}",
                    source_id,
                    "new",
                    f"quota batch book {idx} batch author {idx}",
                ),
            ).lastrowid
            for idx in range(10)
        ]

    ol_route = respx.get(OPEN_LIBRARY_SEARCH).mock(
        return_value=httpx.Response(429, json={"error": "Too Many Requests"})
    )
    gb_route = respx.get(GOOGLE_BOOKS_SEARCH).mock(
        return_value=httpx.Response(
            403,
            json={
                "error": {
                    "code": 403,
                    "message": f"Quota exceeded for key {secret_key}",
                    "errors": [{"reason": "rateLimitExceeded"}],
                }
            },
        )
    )
    respx.get(APPLE_BOOKS_SEARCH).mock(
        return_value=httpx.Response(200, json={"results": []})
    )

    result = asyncio.run(audit_candidates(only_pending=True, limit=10))
    assert result["audited"] == 10
    assert result["quarantine"] == 10

    # Circuit breaker sends exactly 1 probe to Open Library and 1 probe to Google Books across 10 books.
    assert len(ol_route.calls) == 1
    assert len(gb_route.calls) == 1

    stored_rows = rows(
        "SELECT candidate_id, quality_status, flags_json, metadata_retry_status "
        "FROM candidate_quality "
        "WHERE candidate_id IN ({}) ORDER BY candidate_id".format(
            ",".join("?" for _ in candidate_ids)
        ),
        tuple(candidate_ids),
    )
    provenance_rows = rows("SELECT * FROM metadata_field_provenance")
    assert len(stored_rows) == 10
    assert len(captured_traces) == 10
    for item in stored_rows:
        assert item["quality_status"] == "quarantine"
        assert item["metadata_retry_status"] == "google_books_transient"
        flags = set(json.loads(item["flags_json"]))
        assert {"catalog_provider_unavailable", "catalog_provider_rate_limited"} <= flags
        assert secret_key not in item["flags_json"]
    for prov in provenance_rows:
        assert secret_key not in json.dumps(prov)
    saw_initial_ol_probe = False
    saw_initial_gb_probe = False
    for trace in captured_traces:
        assert secret_key not in json.dumps(trace)
        statuses = {entry["provider"]: entry["status"] for entry in trace}
        assert statuses["openlibrary"] in {"rate_limited", "rate_limited_cached"}
        assert statuses["google_books"] in {"rate_limited", "rate_limited_cached"}
        if statuses["openlibrary"] == "rate_limited":
            saw_initial_ol_probe = True
        if statuses["google_books"] == "rate_limited":
            saw_initial_gb_probe = True
    assert saw_initial_ol_probe is True
    assert saw_initial_gb_probe is True


@respx.mock
def test_apple_books_outage_fallback_preserves_retry_status_and_upgrades_on_google_key_save(
    database,
):
    from afterword_engine.quality import (
        APPLE_BOOKS_SEARCH,
        audit_candidates,
        candidate_quality_audit_remaining,
    )

    with transaction() as con:
        con.execute("DELETE FROM candidates")
        source_id = con.execute(
            "INSERT INTO sources(name,url,enabled) VALUES('Fallback Source','https://example.com/fallback',1)"
        ).lastrowid
        candidate_id = con.execute(
            "INSERT INTO candidates(title,author,source_id,status,normalized_key) VALUES(?,?,?,?,?)",
            ("Dune", "Frank Herbert", source_id, "new", "dune frank herbert"),
        ).lastrowid

    ol_route = respx.get(OPEN_LIBRARY_SEARCH).mock(
        return_value=httpx.Response(503, json={"error": "Service Unavailable"})
    )
    gb_route = respx.get(GOOGLE_BOOKS_SEARCH).mock(
        return_value=httpx.Response(
            403,
            json={
                "error": {
                    "code": 403,
                    "message": "Quota exceeded",
                    "errors": [{"reason": "rateLimitExceeded"}],
                }
            },
        )
    )
    respx.get(APPLE_BOOKS_SEARCH).mock(
        return_value=httpx.Response(
            200,
            json={
                "resultCount": 1,
                "results": [
                    {
                        "trackId": 597978487,
                        "trackName": "Dune",
                        "artistName": "Frank Herbert",
                        "kind": "ebook",
                    }
                ],
            },
        )
    )

    first_audit = asyncio.run(audit_candidates(only_pending=True))
    assert first_audit["accepted"] == 1

    fallback_quality = row(
        "SELECT quality_status, provider, flags_json, metadata_retry_status, audited_at "
        "FROM candidate_quality WHERE candidate_id=?",
        (candidate_id,),
    )
    assert fallback_quality["quality_status"] == "accepted"
    assert fallback_quality["provider"] == "apple_books"
    assert "catalog_primary_unavailable" in json.loads(fallback_quality["flags_json"])
    assert fallback_quality["metadata_retry_status"] == "google_books_transient"
    assert fallback_quality["audited_at"] is not None
    assert candidate_quality_audit_remaining() == 0

    ol_route.mock(return_value=httpx.Response(200, json={"docs": []}))
    gb_route.mock(
        return_value=httpx.Response(
            200,
            json={
                "kind": "books#volumes",
                "totalItems": 1,
                "items": [
                    {
                        "id": "gb-dune-verified",
                        "volumeInfo": {
                            "title": "Dune",
                            "authors": ["Frank Herbert"],
                            "industryIdentifiers": [
                                {"type": "ISBN_13", "identifier": "9780441172719"}
                            ],
                        },
                    }
                ],
            },
        )
    )

    with TestClient(app, headers=_auth_headers()) as client:
        saved = client.put(
            "/api/settings/google-books",
            json={"api_key": "fresh-verified-google-key", "clear": False},
        )
        assert saved.status_code == 200
        saved_body = saved.json()
        assert saved_body["job_ids"]["candidate_quality_recovery"] is not None

    assert candidate_quality_audit_remaining() == 1

    upgrade_result = asyncio.run(handle_job("candidate_quality_recovery"))
    assert upgrade_result["accepted"] == 1
    upgraded_quality = row(
        "SELECT quality_status, provider, flags_json, metadata_retry_status, isbn13 "
        "FROM candidate_quality WHERE candidate_id=?",
        (candidate_id,),
    )
    assert upgraded_quality["quality_status"] == "accepted"
    assert upgraded_quality["provider"] == "google_books"
    assert "catalog_primary_unavailable" not in json.loads(upgraded_quality["flags_json"])
    assert upgraded_quality["metadata_retry_status"] == ""
    assert upgraded_quality["isbn13"] == "9780441172719"


def test_quality_recovery_cooldown_is_isolated_per_profile_and_cleans_up_deleted_profiles(
    tmp_path, monkeypatch
):
    import threading
    import time
    from afterword_engine import jobs as jobs_module
    from afterword_engine.tenancy import ProfileDeletedError, current_profile_id

    monkeypatch.setattr(settings, "db", str(tmp_path / "per-profile-cooldown.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    monkeypatch.setattr(jobs_module, "QUALITY_RECOVERY_COOLDOWN_SECONDS", 60)
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)

    profiles.initialize_auth()
    profiles.create_first_admin("owner", "owner-password-with-enough-length")
    alice = profiles.create_account("alice", "alice-password-with-enough-length")
    bob = profiles.create_account("bob", "bob-password-with-enough-length")

    for pid in ("legacy", alice["profile_id"], bob["profile_id"]):
        with profile_scope(pid):
            initialize(seed_demo=False)
            jobs_module.enqueue_job("candidate_quality_recovery")

    # Direct _claim_profile_job check: legacy cooldown does not block alice.
    now_mono = time.monotonic()
    cooldown_map: dict[str, float] = {"legacy": now_mono}
    ready_profiles: set[str] = set()
    ready_epochs: dict[str, int] = {}
    seen_gens: dict[str, int] = {}
    last_reaped: dict[str, float] = {}
    retry_after: dict[str, float] = {}
    fenced: set[str] = set()

    legacy_status, legacy_job, _, _ = jobs_module._claim_profile_job(
        "legacy",
        now_mono,
        ready_profiles,
        ready_epochs,
        seen_gens,
        last_reaped,
        retry_after,
        fenced,
        last_quality_recovery_at=cooldown_map,
    )
    assert legacy_status == "idle"
    assert legacy_job is None

    alice_status, alice_claimed, _, _ = jobs_module._claim_profile_job(
        alice["profile_id"],
        now_mono,
        ready_profiles,
        ready_epochs,
        seen_gens,
        last_reaped,
        retry_after,
        fenced,
        last_quality_recovery_at=cooldown_map,
    )
    assert alice_status == "claimed"
    assert alice_claimed is not None
    assert alice_claimed["kind"] == "candidate_quality_recovery"

    # Full worker_loop check: legacy completes recovery, bob runs recovery immediately without waiting 60s
    # (failing so no status='complete' row exists in DB, leaving only in-memory last_quality_recovery_at[bob]),
    # then a ProfileDeletedError evicts bob's in-memory cooldown entry so re-queued recovery runs immediately.
    with profile_scope(alice["profile_id"]):
        with transaction() as con:
            con.execute("DELETE FROM jobs")

    executed: list[tuple[str, str]] = []
    stage = "initial_recovery"

    async def run_worker() -> None:
        nonlocal stage
        stop = asyncio.Event()

        async def fake_handler(kind: str):
            nonlocal stage
            pid = current_profile_id()
            executed.append((pid, kind))
            if (
                pid == bob["profile_id"]
                and kind == "candidate_quality_recovery"
                and stage == "initial_recovery"
            ):
                raise RuntimeError("Transient recovery failure sets in-memory cooldown")
            if pid == bob["profile_id"] and kind == "sync":
                raise ProfileDeletedError(f"Profile {pid} deleted")
            if (
                pid == bob["profile_id"]
                and kind == "candidate_quality_recovery"
                and stage == "requeued_after_delete"
            ):
                stop.set()
            return {"ok": True}

        orig_profile_ids = profiles.profile_ids

        def patched_profile_ids(*, active_only: bool = True):
            nonlocal stage
            pids = orig_profile_ids(active_only=active_only)
            if (
                stage == "initial_recovery"
                and ("legacy", "candidate_quality_recovery") in executed
                and (bob["profile_id"], "candidate_quality_recovery") in executed
            ):
                stage = "trigger_delete"
                with profile_scope(bob["profile_id"]):
                    jobs_module.enqueue_job("sync")
            elif stage == "trigger_delete" and (bob["profile_id"], "sync") in executed:
                stage = "requeued_after_delete"
                with profile_scope(bob["profile_id"]):
                    jobs_module.enqueue_job("candidate_quality_recovery")
            return pids

        monkeypatch.setattr(profiles, "profile_ids", patched_profile_ids)
        await asyncio.wait_for(jobs_module.worker_loop(fake_handler, stop), timeout=5.0)

    t_start = time.monotonic()
    asyncio.run(run_worker())

    assert time.monotonic() - t_start < 5.0
    assert ("legacy", "candidate_quality_recovery") in executed
    assert executed.count((bob["profile_id"], "candidate_quality_recovery")) == 2
    assert (bob["profile_id"], "sync") in executed


@respx.mock
def test_post_audit_source_health_reconciles_deferred_genre_filters_and_job_deltas(
    database, monkeypatch
):
    from afterword_engine.ingestion import METADATA_NORMALIZATION_VERSION
    from afterword_engine.main import (
        QUALITY_AUDIT_BATCH_SIZE,
        _reconcile_post_audit_sources,
    )
    from afterword_engine.quality import APPLE_BOOKS_SEARCH, QUALITY_VERSION

    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )
    with transaction() as con:
        con.execute("UPDATE sources SET enabled=0")
        con.execute("DELETE FROM candidates")
        perm_include_id = con.execute(
            "INSERT INTO sources(name,url,enabled,kind,lifecycle,filters) "
            "VALUES(?,?,1,'web','permanent',?)",
            (
                "Sci-Fi Include Feed",
                "https://books.example.test/scifi-include.xml",
                '{"include_genres":["Science Fiction"],"exclude_genres":[]}',
            ),
        ).lastrowid
        one_time_exclude_id = con.execute(
            "INSERT INTO sources(name,url,enabled,kind,lifecycle,filters) "
            "VALUES(?,?,1,'web','one_time',?)",
            (
                "No Romance One-Time",
                "https://books.example.test/no-romance.xml",
                '{"include_genres":[],"exclude_genres":["Romance"]}',
            ),
        ).lastrowid
        retained_zero_match_id = con.execute(
            "INSERT INTO sources(name,url,enabled,kind,lifecycle,filters,last_status,last_scanned_at,last_attempted_at) "
            "VALUES(?,?,1,'web','permanent',?,'filtered:0','2026-04-01T00:00:00+00:00','2026-04-02T00:00:00+00:00')",
            (
                "Zero Match Rescan",
                "https://books.example.test/zero-match.xml",
                '{"include_genres":["Fantasy"],"exclude_genres":[]}',
            ),
        ).lastrowid
        retained_cand_id = con.execute(
            "INSERT INTO candidates(title,author,genres,source_id,status,normalized_key) "
            "VALUES(?,?,?,?,?,?)",
            (
                "Older Fantasy Keeper",
                "Robin Hobb",
                "Fantasy",
                retained_zero_match_id,
                "recommended",
                "older fantasy keeper robin hobb",
            ),
        ).lastrowid
        con.execute(
            "INSERT OR IGNORE INTO candidate_sources(candidate_id,source_id) VALUES(?,?)",
            (retained_cand_id, retained_zero_match_id),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',audit_version=?,audited_at=CURRENT_TIMESTAMP,"
            "metadata_version=?,metadata_checked_at=CURRENT_TIMESTAMP WHERE candidate_id=?",
            (QUALITY_VERSION, METADATA_NORMALIZATION_VERSION, retained_cand_id),
        )

    def untagged_feed_router(request: httpx.Request) -> httpx.Response:
        title = (
            "Sense and Sensibility"
            if request.url.path == "/no-romance.xml"
            else "Pride and Prejudice"
        )
        body = f"""<?xml version="1.0"?>
        <rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/">
          <channel><title>Untagged Feed</title>
            <item>
              <title>{title}</title>
              <dc:creator>Jane Austen</dc:creator>
              <link>https://books.example.test/books/{request.url.path.lstrip('/')}</link>
            </item>
          </channel>
        </rss>"""
        return httpx.Response(
            200, headers={"content-type": "application/rss+xml"}, text=body
        )

    respx.get(url__regex=r"^https://93\.184\.216\.34/.*").mock(
        side_effect=untagged_feed_router
    )
    respx.get(OPEN_LIBRARY_SEARCH).mock(
        side_effect=lambda req: httpx.Response(
            200,
            json={
                "docs": [
                    {
                        "key": "/works/OL1W",
                        "title": req.url.params.get("title", "Pride and Prejudice"),
                        "author_name": ["Jane Austen"],
                        "subject": ["Romance", "Classics"],
                    }
                ]
            },
        )
    )
    respx.get(GOOGLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"items": []}))
    respx.get(APPLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"results": []}))

    async def no_inline_scan_enrichment(items):
        return [dict(item) for item in items]

    monkeypatch.setattr(
        "afterword_engine.ingestion.enrich_book_metadata",
        no_inline_scan_enrichment,
    )

    # 1. Scanning untagged permanent & one_time feeds whose enriched catalog subjects fail
    #    include_genres / exclude_genres reconciles both to filtered:0 and emits serialized sources.
    perm_result = asyncio.run(handle_job(f"source:{perm_include_id}"))
    assert perm_result["collected"] == 1
    assert perm_result["source"]["id"] == perm_include_id
    assert perm_result["source"]["last_status"] == "filtered:0"
    assert any(
        s["id"] == perm_include_id and s["last_status"] == "filtered:0"
        for s in perm_result["sources"]
    )
    assert row("SELECT last_status FROM sources WHERE id=?", (perm_include_id,))["last_status"] == "filtered:0"

    one_time_result = asyncio.run(handle_job(f"source:{one_time_exclude_id}"))
    assert one_time_result["collected"] == 1
    assert one_time_result["source"]["id"] == one_time_exclude_id
    assert one_time_result["source"]["last_status"] == "filtered:0"
    assert any(
        s["id"] == one_time_exclude_id and s["last_status"] == "filtered:0"
        for s in one_time_result["sources"]
    )
    assert (
        row("SELECT last_status FROM sources WHERE id=?", (one_time_exclude_id,))["last_status"]
        == "filtered:0"
    )
    assert asyncio.run(handle_job(f"source:{one_time_exclude_id}")) == {
        "source_id": one_time_exclude_id,
        "skipped": "already_scanned",
    }

    # Retained candidates from an older scan must NOT clobber a newer zero-match scan's filtered:0.
    assert (
        row("SELECT last_status FROM sources WHERE id=?", (retained_zero_match_id,))["last_status"]
        == "filtered:0"
    )

    # 2. Wait while untagged accepted rows still await refresh_missing_candidate_metadata,
    #    then transition to filtered:0 via handle_job("metadata") with serialized sources delta.
    with transaction() as con:
        awaiting_meta_source_id = con.execute(
            "INSERT INTO sources(name,url,enabled,kind,lifecycle,filters,last_status,last_scanned_at,last_attempted_at) "
            "VALUES(?,?,1,'web','permanent',?,'ok:1','2026-04-05T00:00:00+00:00','2026-04-05T00:00:00+00:00')",
            (
                "Awaiting Metadata Feed",
                "https://books.example.test/awaiting-metadata.xml",
                '{"include_genres":["Mystery"],"exclude_genres":[]}',
            ),
        ).lastrowid
        awaiting_cand_id = con.execute(
            "INSERT INTO candidates(title,author,genres,source_id,status,normalized_key) "
            "VALUES(?,?,?,?,?,?)",
            (
                "Untagged Pending Genre Lookup",
                "Jane Austen",
                "",
                awaiting_meta_source_id,
                "new",
                "untagged pending genre lookup jane austen",
            ),
        ).lastrowid
        con.execute(
            "INSERT OR IGNORE INTO candidate_sources(candidate_id,source_id) VALUES(?,?)",
            (awaiting_cand_id, awaiting_meta_source_id),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',audit_version=?,audited_at=CURRENT_TIMESTAMP,"
            "metadata_checked_at=NULL,metadata_version='' WHERE candidate_id=?",
            (QUALITY_VERSION, awaiting_cand_id),
        )

    assert _reconcile_post_audit_sources() == []
    assert (
        row("SELECT last_status FROM sources WHERE id=?", (awaiting_meta_source_id,))["last_status"]
        == "ok:1"
    )

    respx.get(OPEN_LIBRARY_SEARCH).mock(
        return_value=httpx.Response(
            200,
            json={
                "docs": [
                    {
                        "key": "/works/OL2W",
                        "title": "Untagged Pending Genre Lookup",
                        "author_name": ["Jane Austen"],
                        "subject": ["Romance"],
                    }
                ]
            },
        )
    )
    meta_job_result = asyncio.run(handle_job("metadata"))
    assert any(
        s["id"] == awaiting_meta_source_id and s["last_status"] == "filtered:0"
        for s in meta_job_result["sources"]
    )
    assert (
        row("SELECT last_status FROM sources WHERE id=?", (awaiting_meta_source_id,))["last_status"]
        == "filtered:0"
    )

    # 3. Multi-batch (>QUALITY_AUDIT_BATCH_SIZE) feed: source:{id} queues quality_job_id,
    #    and handle_job("candidate_quality") / ("candidate_quality_recovery") emit changed sources
    #    both when filtered:0 is reached and when matching accepted books restore ok:{eligible_count}.
    with transaction() as con:
        large_source_id = con.execute(
            "INSERT INTO sources(name,url,enabled,kind,lifecycle,filters,last_status,last_scanned_at,last_attempted_at) "
            "VALUES(?,?,1,'web','permanent',?,'ok:55','2026-04-06T00:00:00+00:00','2026-04-06T00:00:00+00:00')",
            (
                "Large Filtered Batch Feed",
                "https://books.example.test/large-batch.xml",
                '{"include_genres":["Science Fiction"],"exclude_genres":[]}',
            ),
        ).lastrowid
        batch_cand_ids = []
        for idx in range(QUALITY_AUDIT_BATCH_SIZE + 5):
            cid = con.execute(
                "INSERT INTO candidates(title,author,genres,source_id,status,normalized_key) "
                "VALUES(?,?,?,?,?,?)",
                (
                    f"Batch Romance Book {idx}",
                    "Jane Austen",
                    "Romance",
                    large_source_id,
                    "new",
                    f"batch romance book {idx} jane austen",
                ),
            ).lastrowid
            batch_cand_ids.append(cid)
            con.execute(
                "INSERT OR IGNORE INTO candidate_sources(candidate_id,source_id) VALUES(?,?)",
                (cid, large_source_id),
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='pending',metadata_version=?,metadata_checked_at=CURRENT_TIMESTAMP "
                "WHERE candidate_id=?",
                (METADATA_NORMALIZATION_VERSION, cid),
            )

    respx.get(OPEN_LIBRARY_SEARCH).mock(
        side_effect=lambda req: httpx.Response(
            200,
            json={
                "docs": [
                    {
                        "key": "/works/OL3W",
                        "title": req.url.params.get("title", "Batch Romance Book 0"),
                        "author_name": ["Jane Austen"],
                        "subject": ["Romance"],
                    }
                ]
            },
        )
    )
    batch_1 = asyncio.run(handle_job("candidate_quality"))
    assert batch_1["remaining"] == 5
    assert batch_1["followup_job_id"] is not None
    # Still 5 pending rows -> not yet filtered:0
    assert row("SELECT last_status FROM sources WHERE id=?", (large_source_id,))["last_status"] == "ok:55"

    batch_2 = asyncio.run(handle_job("candidate_quality"))
    assert batch_2["remaining"] == 0
    assert any(
        s["id"] == large_source_id and s["last_status"] == "filtered:0"
        for s in batch_2["sources"]
    )
    assert (
        row("SELECT last_status FROM sources WHERE id=?", (large_source_id,))["last_status"]
        == "filtered:0"
    )

    # Now add 2 matching Science Fiction books in pending audit state to large_source_id (filtered:0)
    # and run candidate_quality_recovery -> restores last_status to ok:2 and emits serialized source!
    with transaction() as con:
        for idx in range(2):
            match_cid = con.execute(
                "INSERT INTO candidates(title,author,genres,source_id,status,normalized_key) "
                "VALUES(?,?,?,?,?,?)",
                (
                    f"Dune Chronicles {idx}",
                    "Frank Herbert",
                    "Science Fiction",
                    large_source_id,
                    "new",
                    f"dune chronicles {idx} frank herbert",
                ),
            ).lastrowid
            con.execute(
                "INSERT OR IGNORE INTO candidate_sources(candidate_id,source_id) VALUES(?,?)",
                (match_cid, large_source_id),
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='pending',metadata_version=?,metadata_checked_at=CURRENT_TIMESTAMP "
                "WHERE candidate_id=?",
                (METADATA_NORMALIZATION_VERSION, match_cid),
            )

    respx.get(OPEN_LIBRARY_SEARCH).mock(
        side_effect=lambda req: httpx.Response(
            200,
            json={
                "docs": [
                    {
                        "key": "/works/OL4W",
                        "title": req.url.params.get("title", "Dune Chronicles 0"),
                        "author_name": ["Frank Herbert"],
                        "subject": ["Science Fiction"],
                    }
                ]
            },
        )
    )
    recovery_res = asyncio.run(handle_job("candidate_quality_recovery"))
    assert any(
        s["id"] == large_source_id and s["last_status"] == "ok:2"
        for s in recovery_res["sources"]
    )
    assert (
        row("SELECT last_status FROM sources WHERE id=?", (large_source_id,))["last_status"]
        == "ok:2"
    )


def test_one_time_error_retry_and_completed_snapshot_lifecycle_toggle_contracts(database):
    from datetime import UTC, datetime, timedelta

    from afterword_engine.main import (
        SOURCE_SYNC_ERROR_RETRY_SECONDS,
        source_sync_due_sources,
    )

    base_now = datetime(2026, 6, 1, 12, 0, 0, tzinfo=UTC)
    recent_attempt = (base_now - timedelta(seconds=SOURCE_SYNC_ERROR_RETRY_SECONDS - 60)).isoformat()
    due_attempt = (base_now - timedelta(seconds=SOURCE_SYNC_ERROR_RETRY_SECONDS + 60)).isoformat()
    old_attempt = (base_now - timedelta(days=3)).isoformat()

    with transaction() as con:
        con.execute("UPDATE sources SET enabled=0")
        recent_err_id = con.execute(
            "INSERT INTO sources(name,url,enabled,kind,lifecycle,last_scanned_at,last_attempted_at,last_status) "
            "VALUES(?,?,1,'web','one_time',NULL,?,?)",
            ("Recent Error One-Time", "https://books.example.test/recent-err.xml", recent_attempt, "error:timeout"),
        ).lastrowid
        due_err_id = con.execute(
            "INSERT INTO sources(name,url,enabled,kind,lifecycle,last_scanned_at,last_attempted_at,last_status) "
            "VALUES(?,?,1,'web','one_time',NULL,?,?)",
            ("OPML Imported Retryable One-Time", "https://books.example.test/due-err.xml", due_attempt, "error:HTTP 503"),
        ).lastrowid
        completed_ok_id = con.execute(
            "INSERT INTO sources(name,url,enabled,kind,lifecycle,last_scanned_at,last_attempted_at,last_status) "
            "VALUES(?,?,1,'web','one_time',?,?,?)",
            ("Completed OK One-Time", "https://books.example.test/ok-one-time.xml", old_attempt, due_attempt, "error:HTTP 503"),
        ).lastrowid
        completed_empty_id = con.execute(
            "INSERT INTO sources(name,url,enabled,kind,lifecycle,last_scanned_at,last_attempted_at,last_status) "
            "VALUES(?,?,1,'web','one_time',NULL,?,?)",
            ("Completed Empty One-Time", "https://books.example.test/empty-one-time.xml", old_attempt, "empty:0"),
        ).lastrowid
        completed_filtered_id = con.execute(
            "INSERT INTO sources(name,url,enabled,kind,lifecycle,last_scanned_at,last_attempted_at,last_status) "
            "VALUES(?,?,1,'web','one_time',NULL,?,?)",
            ("Completed Filtered One-Time", "https://books.example.test/filtered-one-time.xml", old_attempt, "filtered:0"),
        ).lastrowid
        completed_unverified_id = con.execute(
            "INSERT INTO sources(name,url,enabled,kind,lifecycle,last_scanned_at,last_attempted_at,last_status) "
            "VALUES(?,?,1,'web','one_time',NULL,?,?)",
            ("Completed Unverified One-Time", "https://books.example.test/unverified-one-time.xml", old_attempt, "unverified:0"),
        ).lastrowid
        pasted_err_id = con.execute(
            "INSERT INTO sources(name,url,enabled,kind,lifecycle,last_scanned_at,last_attempted_at,last_status) "
            "VALUES(?,?,1,'pasted','one_time',NULL,?,?)",
            ("Pasted List", "pasted://12345", due_attempt, "error:parse"),
        ).lastrowid

    # AC 3: source_sync_due_sources retries failed one_time web sources with last_scanned_at IS NULL
    # only after SOURCE_SYNC_ERROR_RETRY_SECONDS and never schedules completed or pasted one_time sources.
    due_ids = [s["id"] for s in source_sync_due_sources(now=base_now)]
    assert due_ids == [due_err_id]
    assert recent_err_id not in due_ids
    assert completed_ok_id not in due_ids
    assert completed_empty_id not in due_ids
    assert completed_filtered_id not in due_ids
    assert completed_unverified_id not in due_ids
    assert pasted_err_id not in due_ids

    # AC 4: Switching completed permanent sources (ok:N, empty:0, filtered:0, unverified:0) to one_time
    # preserves last_scanned_at, last_attempted_at, and last_status and queues zero source:{id} jobs.
    with transaction() as con:
        perm_snapshots = [
            con.execute(
                "INSERT INTO sources(name,url,enabled,kind,lifecycle,last_scanned_at,last_attempted_at,last_status) "
                "VALUES(?,?,1,'web','permanent',?,?,?)",
                (f"Completed Perm {idx}", f"https://books.example.test/perm-{idx}.xml", scanned, attempted, status),
            ).lastrowid
            for idx, (scanned, attempted, status) in enumerate(
                [
                    ("2026-05-01T00:00:00+00:00", "2026-05-01T00:00:00+00:00", "ok:4"),
                    (None, "2026-05-02T00:00:00+00:00", "empty:0"),
                    (None, "2026-05-03T00:00:00+00:00", "filtered:0"),
                    ("2026-05-04T00:00:00+00:00", "2026-05-04T00:00:00+00:00", "unverified:0"),
                ]
            )
        ]

    with TestClient(app, headers=_auth_headers()) as client:
        for sid in perm_snapshots:
            before = row(
                "SELECT last_scanned_at,last_attempted_at,last_status FROM sources WHERE id=?",
                (sid,),
            )
            resp = client.put(f"/api/sources/{sid}", json={"lifecycle": "one_time"})
            assert resp.status_code == 200
            body = resp.json()
            assert body["lifecycle"] == "one_time"
            assert body["job_id"] is None
            assert body["source"]["last_scanned_at"] == before["last_scanned_at"]
            assert body["source"]["last_attempted_at"] == before["last_attempted_at"]
            assert body["source"]["last_status"] == before["last_status"]
            after = row(
                "SELECT last_scanned_at,last_attempted_at,last_status FROM sources WHERE id=?",
                (sid,),
            )
            assert after == before
            assert row("SELECT id FROM jobs WHERE kind=?", (f"source:{sid}",)) is None

        # AC 5: Re-enabling disabled one_time sources with last_attempted_at and empty:0, filtered:0,
        # or unverified:0 preserves last_attempted_at and queues score only; error: clears last_attempted_at
        # and queues source:{id}.
        for completed_sid in (
            completed_empty_id,
            completed_filtered_id,
            completed_unverified_id,
        ):
            assert client.put(f"/api/sources/{completed_sid}/toggle").status_code == 200
            re_on = client.put(f"/api/sources/{completed_sid}/toggle")
            assert re_on.status_code == 200
            queued_id = re_on.json()["job_id"]
            assert queued_id is not None
            assert row("SELECT kind FROM jobs WHERE id=?", (queued_id,))["kind"] == "score"
            assert (
                row("SELECT last_attempted_at FROM sources WHERE id=?", (completed_sid,))[
                    "last_attempted_at"
                ]
                == old_attempt
            )

        assert client.put(f"/api/sources/{due_err_id}/toggle").status_code == 200
        err_re_on = client.put(f"/api/sources/{due_err_id}/toggle")
        assert err_re_on.status_code == 200
        err_job_id = err_re_on.json()["job_id"]
        assert err_job_id is not None
        assert row("SELECT kind FROM jobs WHERE id=?", (err_job_id,))["kind"] == f"source:{due_err_id}"
        assert (
            row("SELECT last_attempted_at FROM sources WHERE id=?", (due_err_id,))[
                "last_attempted_at"
            ]
            is None
        )


@respx.mock
def test_global_sync_recovers_deferred_permanent_and_one_time_sources_and_skips_failed_resets(
    database, monkeypatch
):
    from afterword_engine.main import _one_time_source_completed
    from afterword_engine.quality import APPLE_BOOKS_SEARCH, QUALITY_VERSION

    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )

    now_iso = datetime.now(UTC).isoformat(timespec="microseconds")
    with transaction() as con:
        con.execute("UPDATE sources SET enabled=0")
        con.execute("DELETE FROM candidates")
        perm_id = con.execute(
            "INSERT INTO sources(name,url,enabled,kind,lifecycle,last_status,last_scanned_at,last_attempted_at) "
            "VALUES(?,?,1,'web','permanent','deferred:1',?,?)",
            ("Deferred Perm", "https://feed.example.test/perm.xml", now_iso, now_iso),
        ).lastrowid
        one_time_id = con.execute(
            "INSERT INTO sources(name,url,enabled,kind,lifecycle,last_status,last_scanned_at,last_attempted_at) "
            "VALUES(?,?,1,'web','one_time','deferred:1',?,?)",
            ("Deferred One-Time", "https://feed.example.test/one-time.xml", now_iso, now_iso),
        ).lastrowid
        failing_id = con.execute(
            "INSERT INTO sources(name,url,enabled,kind,lifecycle,last_status,last_scanned_at,last_attempted_at) "
            "VALUES(?,?,1,'web','permanent','deferred:1',?,?)",
            ("Failing Perm", "https://feed.example.test/failing.xml", now_iso, now_iso),
        ).lastrowid

        perm_cand_id = con.execute(
            "INSERT INTO candidates(title,author,source_id,status,normalized_key) VALUES(?,?,?,?,?)",
            ("Children of Time", "Adrian Tchaikovsky", perm_id, "new", "children of time adrian tchaikovsky"),
        ).lastrowid
        one_time_cand_id = con.execute(
            "INSERT INTO candidates(title,author,source_id,status,normalized_key) VALUES(?,?,?,?,?)",
            ("Project Hail Mary", "Andy Weir", one_time_id, "new", "project hail mary andy weir"),
        ).lastrowid
        failing_cand_id = con.execute(
            "INSERT INTO candidates(title,author,source_id,status,normalized_key) VALUES(?,?,?,?,?)",
            ("Piranesi", "Susanna Clarke", failing_id, "new", "piranesi susanna clarke"),
        ).lastrowid

        for cid in (perm_cand_id, one_time_cand_id, failing_cand_id):
            con.execute(
                "UPDATE candidate_quality SET quality_status='quarantine',audit_version=?,audited_at=?,"
                "flags_json='[\"catalog_provider_unavailable\"]' WHERE candidate_id=?",
                (QUALITY_VERSION, now_iso, cid),
            )

    assert _one_time_source_completed(row("SELECT * FROM sources WHERE id=?", (one_time_id,))) is False

    def feed_response(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/perm.xml"):
            xml = """<?xml version="1.0"?>
            <rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/">
              <channel><title>Perm</title>
                <item>
                  <title>Children of Time</title>
                  <dc:creator>Adrian Tchaikovsky</dc:creator>
                  <link>https://feed.example.test/books/children-of-time</link>
                </item>
              </channel>
            </rss>"""
            return httpx.Response(200, headers={"content-type": "application/rss+xml"}, text=xml)
        if path.endswith("/one-time.xml"):
            xml = """<?xml version="1.0"?>
            <rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/">
              <channel><title>One-Time</title>
                <item>
                  <title>Project Hail Mary</title>
                  <dc:creator>Andy Weir</dc:creator>
                  <link>https://feed.example.test/books/project-hail-mary</link>
                </item>
              </channel>
            </rss>"""
            return httpx.Response(200, headers={"content-type": "application/rss+xml"}, text=xml)
        return httpx.Response(500, text="Internal Server Error")

    respx.get(url__regex=r"^https://93\.184\.216\.34/.*").mock(side_effect=feed_response)

    def healthy_ol(request: httpx.Request) -> httpx.Response:
        q = str(request.url)
        if "Children" in q:
            return httpx.Response(
                200,
                json={
                    "docs": [
                        {
                            "key": "/works/OL17352669W",
                            "title": "Children of Time",
                            "author_name": ["Adrian Tchaikovsky"],
                            "isbn": ["9780316452502"],
                        }
                    ]
                },
            )
        if "Hail+Mary" in q or "Hail%20Mary" in q:
            return httpx.Response(
                200,
                json={
                    "docs": [
                        {
                            "key": "/works/OL20877610W",
                            "title": "Project Hail Mary",
                            "author_name": ["Andy Weir"],
                            "isbn": ["9780593135204"],
                        }
                    ]
                },
            )
        return httpx.Response(200, json={"docs": []})

    respx.get(OPEN_LIBRARY_SEARCH).mock(side_effect=healthy_ol)
    respx.get(GOOGLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"items": []}))
    respx.get(APPLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"results": []}))

    result = asyncio.run(handle_job("sync"))
    assert len(result["errors"]) == 1
    assert result["errors"][0]["id"] == failing_id

    assert row("SELECT last_status FROM sources WHERE id=?", (perm_id,))["last_status"] == "ok:1"
    assert row("SELECT last_status FROM sources WHERE id=?", (one_time_id,))["last_status"] == "ok:1"
    assert str(row("SELECT last_status FROM sources WHERE id=?", (failing_id,))["last_status"]).startswith("error:")

    assert (
        row("SELECT quality_status FROM candidate_quality WHERE candidate_id=?", (perm_cand_id,))["quality_status"]
        == "accepted"
    )
    assert (
        row("SELECT quality_status FROM candidate_quality WHERE candidate_id=?", (one_time_cand_id,))["quality_status"]
        == "accepted"
    )
    assert (
        row("SELECT quality_status FROM candidate_quality WHERE candidate_id=?", (failing_cand_id,))["quality_status"]
        == "quarantine"
    )
    assert _one_time_source_completed(row("SELECT * FROM sources WHERE id=?", (one_time_id,))) is True


@respx.mock
def test_sync_due_retries_deferred_permanent_and_one_time_web_sources_after_retry_window(
    database, monkeypatch
):
    from afterword_engine.main import (
        SOURCE_SYNC_ERROR_RETRY_SECONDS,
        source_sync_due_sources,
    )
    from afterword_engine.quality import APPLE_BOOKS_SEARCH, QUALITY_VERSION

    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )

    now = datetime.now(UTC)
    recent_attempt = (now - timedelta(seconds=SOURCE_SYNC_ERROR_RETRY_SECONDS - 60)).isoformat()
    due_attempt = (now - timedelta(seconds=SOURCE_SYNC_ERROR_RETRY_SECONDS + 60)).isoformat()

    with transaction() as con:
        con.execute("UPDATE sources SET enabled=0")
        con.execute("DELETE FROM candidates")
        recent_perm_id = con.execute(
            "INSERT INTO sources(name,url,enabled,kind,lifecycle,last_status,last_scanned_at,last_attempted_at) "
            "VALUES(?,?,1,'web','permanent','deferred:1',?,?)",
            ("Recent Deferred Perm", "https://feed.example.test/recent-perm.xml", recent_attempt, recent_attempt),
        ).lastrowid
        due_perm_id = con.execute(
            "INSERT INTO sources(name,url,enabled,kind,lifecycle,last_status,last_scanned_at,last_attempted_at) "
            "VALUES(?,?,1,'web','permanent','deferred:1',?,?)",
            ("Due Deferred Perm", "https://feed.example.test/due-perm.xml", due_attempt, due_attempt),
        ).lastrowid
        recent_one_time_id = con.execute(
            "INSERT INTO sources(name,url,enabled,kind,lifecycle,last_status,last_scanned_at,last_attempted_at) "
            "VALUES(?,?,1,'web','one_time','deferred:1',?,?)",
            ("Recent Deferred One-Time", "https://feed.example.test/recent-ot.xml", recent_attempt, recent_attempt),
        ).lastrowid
        due_one_time_id = con.execute(
            "INSERT INTO sources(name,url,enabled,kind,lifecycle,last_status,last_scanned_at,last_attempted_at) "
            "VALUES(?,?,1,'web','one_time','deferred:1',?,?)",
            ("Due Deferred One-Time", "https://feed.example.test/due-ot.xml", due_attempt, due_attempt),
        ).lastrowid
        pasted_deferred_id = con.execute(
            "INSERT INTO sources(name,url,enabled,kind,lifecycle,last_status,last_scanned_at,last_attempted_at) "
            "VALUES(?,?,1,'pasted','one_time','deferred:1',?,?)",
            ("Pasted Deferred", "pasted://deferred-1", due_attempt, due_attempt),
        ).lastrowid

        perm_cand_id = con.execute(
            "INSERT INTO candidates(title,author,source_id,status,normalized_key) VALUES(?,?,?,?,?)",
            ("Children of Time", "Adrian Tchaikovsky", due_perm_id, "new", "children of time adrian tchaikovsky"),
        ).lastrowid
        ot_cand_id = con.execute(
            "INSERT INTO candidates(title,author,source_id,status,normalized_key) VALUES(?,?,?,?,?)",
            ("Project Hail Mary", "Andy Weir", due_one_time_id, "new", "project hail mary andy weir"),
        ).lastrowid
        for cid in (perm_cand_id, ot_cand_id):
            con.execute(
                "UPDATE candidate_quality SET quality_status='quarantine',audit_version=?,audited_at=?,"
                "flags_json='[\"catalog_provider_unavailable\"]' WHERE candidate_id=?",
                (QUALITY_VERSION, due_attempt, cid),
            )

    due_ids = [s["id"] for s in source_sync_due_sources(now=now)]
    assert due_ids == [due_perm_id, due_one_time_id]
    assert recent_perm_id not in due_ids
    assert recent_one_time_id not in due_ids
    assert pasted_deferred_id not in due_ids

    def feed_response(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/due-perm.xml"):
            xml = """<?xml version="1.0"?>
            <rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/">
              <channel><title>Due Perm</title>
                <item>
                  <title>Children of Time</title>
                  <dc:creator>Adrian Tchaikovsky</dc:creator>
                  <link>https://feed.example.test/books/children-of-time</link>
                </item>
              </channel>
            </rss>"""
            return httpx.Response(200, headers={"content-type": "application/rss+xml"}, text=xml)
        xml = """<?xml version="1.0"?>
        <rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/">
          <channel><title>Due One-Time</title>
            <item>
              <title>Project Hail Mary</title>
              <dc:creator>Andy Weir</dc:creator>
              <link>https://feed.example.test/books/project-hail-mary</link>
            </item>
          </channel>
        </rss>"""
        return httpx.Response(200, headers={"content-type": "application/rss+xml"}, text=xml)

    respx.get(url__regex=r"^https://93\.184\.216\.34/.*").mock(side_effect=feed_response)

    def healthy_ol(request: httpx.Request) -> httpx.Response:
        q = str(request.url)
        if "Children" in q:
            return httpx.Response(
                200,
                json={
                    "docs": [
                        {
                            "key": "/works/OL17352669W",
                            "title": "Children of Time",
                            "author_name": ["Adrian Tchaikovsky"],
                            "isbn": ["9780316452502"],
                        }
                    ]
                },
            )
        if "Hail+Mary" in q or "Hail%20Mary" in q:
            return httpx.Response(
                200,
                json={
                    "docs": [
                        {
                            "key": "/works/OL20877610W",
                            "title": "Project Hail Mary",
                            "author_name": ["Andy Weir"],
                            "isbn": ["9780593135204"],
                        }
                    ]
                },
            )
        return httpx.Response(200, json={"docs": []})

    respx.get(OPEN_LIBRARY_SEARCH).mock(side_effect=healthy_ol)
    respx.get(GOOGLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"items": []}))
    respx.get(APPLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"results": []}))

    result = asyncio.run(handle_job("sync_due"))
    assert result["errors"] == []
    assert row("SELECT last_status FROM sources WHERE id=?", (due_perm_id,))["last_status"] == "ok:1"
    assert row("SELECT last_status FROM sources WHERE id=?", (due_one_time_id,))["last_status"] == "ok:1"
    assert row("SELECT last_status FROM sources WHERE id=?", (recent_perm_id,))["last_status"] == "deferred:1"
    assert row("SELECT last_status FROM sources WHERE id=?", (recent_one_time_id,))["last_status"] == "deferred:1"


def test_reconcile_post_audit_sources_preserves_deferred_for_mixed_quarantines(database):
    from afterword_engine.main import _reconcile_post_audit_sources
    from afterword_engine.quality import QUALITY_VERSION

    now_iso = datetime.now(UTC).isoformat(timespec="microseconds")
    with transaction() as con:
        con.execute("UPDATE sources SET enabled=0")
        con.execute("DELETE FROM candidates")
        mixed_source_id = con.execute(
            "INSERT INTO sources(name,url,enabled,kind,lifecycle,last_status,last_scanned_at) "
            "VALUES('Mixed Quarantine Feed','https://feed.example.test/mixed.xml',1,'web','permanent','ok:3',?)",
            (now_iso,),
        ).lastrowid
        unverified_source_id = con.execute(
            "INSERT INTO sources(name,url,enabled,kind,lifecycle,last_status,last_scanned_at) "
            "VALUES('Unverified Only Feed','https://feed.example.test/unverified.xml',1,'web','permanent','ok:2',?)",
            (now_iso,),
        ).lastrowid

        for idx, flags in enumerate(
            [
                '["catalog_provider_unavailable"]',
                '["catalog_provider_unavailable"]',
                '["catalog_unverified"]',
            ]
        ):
            cid = con.execute(
                "INSERT INTO candidates(title,author,source_id,status,normalized_key) VALUES(?,?,?,?,?)",
                (f"Mixed Book {idx}", f"Author {idx}", mixed_source_id, "new", f"mixed book {idx} author {idx}"),
            ).lastrowid
            con.execute(
                "UPDATE candidate_quality SET quality_status='quarantine',audit_version=?,audited_at=?,flags_json=? "
                "WHERE candidate_id=?",
                (QUALITY_VERSION, now_iso, flags, cid),
            )

        for idx in range(2):
            cid = con.execute(
                "INSERT INTO candidates(title,author,source_id,status,normalized_key) VALUES(?,?,?,?,?)",
                (f"Unverified Book {idx}", f"Writer {idx}", unverified_source_id, "new", f"unverified book {idx} writer {idx}"),
            ).lastrowid
            con.execute(
                "UPDATE candidate_quality SET quality_status='quarantine',audit_version=?,audited_at=?,"
                "flags_json='[\"catalog_unverified\"]' WHERE candidate_id=?",
                (QUALITY_VERSION, now_iso, cid),
            )

    _reconcile_post_audit_sources()
    assert row("SELECT last_status FROM sources WHERE id=?", (mixed_source_id,))["last_status"] == "deferred:2"
    assert row("SELECT last_status FROM sources WHERE id=?", (unverified_source_id,))["last_status"] == "unverified:0"


def test_reconcile_post_audit_sources_prefers_deferred_over_filtered_and_keeps_one_time_retries(
    database, monkeypatch
):
    from afterword_engine import main
    from afterword_engine.main import (
        SOURCE_SYNC_ERROR_RETRY_SECONDS,
        _one_time_source_completed,
        _reconcile_post_audit_sources,
        source_sync_due_sources,
    )
    from afterword_engine.quality import METADATA_NORMALIZATION_VERSION, QUALITY_VERSION

    now = datetime.now(UTC)
    now_iso = now.isoformat(timespec="microseconds")
    stale_iso = (now - timedelta(seconds=SOURCE_SYNC_ERROR_RETRY_SECONDS + 120)).isoformat(
        timespec="microseconds"
    )
    sci_fi_filters = '{"include_genres": ["Science Fiction"], "exclude_genres": []}'

    with transaction() as con:
        con.execute("UPDATE sources SET enabled=0")
        con.execute("DELETE FROM candidates")

        # 1. Genre-filtered one_time source with 1 non-matching accepted book + 1 outage quarantine -> deferred:1
        partial_outage_id = con.execute(
            "INSERT INTO sources(name,url,enabled,kind,lifecycle,filters,last_status,last_scanned_at,last_attempted_at) "
            "VALUES('Filtered Partial Outage','https://feed.example.test/partial-outage.xml',1,'web','one_time',?,'ok:2',?,?)",
            (sci_fi_filters, stale_iso, stale_iso),
        ).lastrowid
        non_matching_cid = con.execute(
            "INSERT INTO candidates(title,author,source_id,status,genres,normalized_key) "
            "VALUES('History Essay','Historian A',?,'new','[\"History\"]','history essay historian a')",
            (partial_outage_id,),
        ).lastrowid
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',audit_version=?,audited_at=?,"
            "metadata_version=?,metadata_checked_at=? WHERE candidate_id=?",
            (QUALITY_VERSION, now_iso, METADATA_NORMALIZATION_VERSION, now_iso, non_matching_cid),
        )
        outage_cid = con.execute(
            "INSERT INTO candidates(title,author,source_id,status,normalized_key) "
            "VALUES('Orbit Unknown','Author B',?,'new','orbit unknown author b')",
            (partial_outage_id,),
        ).lastrowid
        con.execute(
            "UPDATE candidate_quality SET quality_status='quarantine',audit_version=?,audited_at=?,"
            "flags_json='[\"catalog_provider_unavailable\"]' WHERE candidate_id=?",
            (QUALITY_VERSION, now_iso, outage_cid),
        )

        # 2. Genre-filtered one_time source with 1 non-matching accepted book and 0 outage quarantines -> filtered:0
        pure_filtered_id = con.execute(
            "INSERT INTO sources(name,url,enabled,kind,lifecycle,filters,last_status,last_scanned_at,last_attempted_at) "
            "VALUES('Pure Filtered','https://feed.example.test/pure-filtered.xml',1,'web','one_time',?,'ok:1',?,?)",
            (sci_fi_filters, stale_iso, stale_iso),
        ).lastrowid
        pure_filtered_cid = con.execute(
            "INSERT INTO candidates(title,author,source_id,status,genres,normalized_key) "
            "VALUES('Cookbook Notes','Chef C',?,'new','[\"Cooking\"]','cookbook notes chef c')",
            (pure_filtered_id,),
        ).lastrowid
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',audit_version=?,audited_at=?,"
            "metadata_version=?,metadata_checked_at=? WHERE candidate_id=?",
            (QUALITY_VERSION, now_iso, METADATA_NORMALIZATION_VERSION, now_iso, pure_filtered_cid),
        )

        # 3. Previously stranded filtered:0 source holding 2 outage quarantines -> self-heals to deferred:2
        stranded_id = con.execute(
            "INSERT INTO sources(name,url,enabled,kind,lifecycle,filters,last_status,last_scanned_at,last_attempted_at) "
            "VALUES('Stranded Filtered','https://feed.example.test/stranded.xml',1,'web','one_time',?,'filtered:0',?,?)",
            (sci_fi_filters, stale_iso, stale_iso),
        ).lastrowid
        stranded_accepted_cid = con.execute(
            "INSERT INTO candidates(title,author,source_id,status,genres,normalized_key) "
            "VALUES('Garden Almanac','Botanist D',?,'new','[\"Gardening\"]','garden almanac botanist d')",
            (stranded_id,),
        ).lastrowid
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',audit_version=?,audited_at=?,"
            "metadata_version=?,metadata_checked_at=? WHERE candidate_id=?",
            (QUALITY_VERSION, now_iso, METADATA_NORMALIZATION_VERSION, now_iso, stranded_accepted_cid),
        )
        for idx in range(2):
            cid = con.execute(
                "INSERT INTO candidates(title,author,source_id,status,normalized_key) VALUES(?,?,?,?,?)",
                (f"Stranded Outage {idx}", f"Writer {idx}", stranded_id, "new", f"stranded outage {idx} writer {idx}"),
            ).lastrowid
            con.execute(
                "UPDATE candidate_quality SET quality_status='quarantine',audit_version=?,audited_at=?,"
                "flags_json='[\"catalog_provider_unavailable\"]' WHERE candidate_id=?",
                (QUALITY_VERSION, now_iso, cid),
            )

        # 4. Genre-filtered source with eligible_count > 0 and outage quarantine -> keeps ok:* precedence
        eligible_with_outage_id = con.execute(
            "INSERT INTO sources(name,url,enabled,kind,lifecycle,filters,last_status,last_scanned_at,last_attempted_at) "
            "VALUES('Eligible With Outage','https://feed.example.test/eligible.xml',1,'web','one_time',?,'ok:1',?,?)",
            (sci_fi_filters, stale_iso, stale_iso),
        ).lastrowid
        matching_cid = con.execute(
            "INSERT INTO candidates(title,author,source_id,status,genres,normalized_key) "
            "VALUES('Deep Star','SciFi Author E',?,'new','[\"Science Fiction\"]','deep star scifi author e')",
            (eligible_with_outage_id,),
        ).lastrowid
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',audit_version=?,audited_at=?,"
            "metadata_version=?,metadata_checked_at=? WHERE candidate_id=?",
            (QUALITY_VERSION, now_iso, METADATA_NORMALIZATION_VERSION, now_iso, matching_cid),
        )
        eligible_outage_cid = con.execute(
            "INSERT INTO candidates(title,author,source_id,status,normalized_key) "
            "VALUES('Pending Nebula','SciFi Author F',?,'new','pending nebula scifi author f')",
            (eligible_with_outage_id,),
        ).lastrowid
        con.execute(
            "UPDATE candidate_quality SET quality_status='quarantine',audit_version=?,audited_at=?,"
            "flags_json='[\"catalog_provider_unavailable\"]' WHERE candidate_id=?",
            (QUALITY_VERSION, now_iso, eligible_outage_cid),
        )

    changed = _reconcile_post_audit_sources()
    changed_by_id = {item["id"]: item["last_status"] for item in changed}
    assert changed_by_id == {
        partial_outage_id: "deferred:1",
        pure_filtered_id: "filtered:0",
        stranded_id: "deferred:2",
    }

    partial_row = row("SELECT * FROM sources WHERE id=?", (partial_outage_id,))
    pure_filtered_row = row("SELECT * FROM sources WHERE id=?", (pure_filtered_id,))
    stranded_row = row("SELECT * FROM sources WHERE id=?", (stranded_id,))
    eligible_row = row("SELECT * FROM sources WHERE id=?", (eligible_with_outage_id,))

    assert partial_row["last_status"] == "deferred:1"
    assert pure_filtered_row["last_status"] == "filtered:0"
    assert stranded_row["last_status"] == "deferred:2"
    assert eligible_row["last_status"] == "ok:1"

    assert _one_time_source_completed(partial_row) is False
    assert _one_time_source_completed(pure_filtered_row) is True
    assert _one_time_source_completed(stranded_row) is False
    assert _one_time_source_completed(eligible_row) is True

    due_ids = [item["id"] for item in source_sync_due_sources(now=now)]
    assert partial_outage_id in due_ids
    assert stranded_id in due_ids
    assert pure_filtered_id not in due_ids
    assert eligible_with_outage_id not in due_ids

    scanned_ids: list[int] = []

    async def fake_scan_source(source):
        scanned_ids.append(int(source["id"]))
        return 0

    async def fake_audit_candidates(*args, **kwargs):
        return {"audited": 0, "accepted": 0, "quarantined": 0, "remaining": 0}

    monkeypatch.setattr(main, "scan_source", fake_scan_source)
    monkeypatch.setattr(main, "audit_candidates", fake_audit_candidates)
    asyncio.run(handle_job("sync"))
    assert scanned_ids == [partial_outage_id, stranded_id]


