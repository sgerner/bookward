import asyncio
import json
import sqlite3

from fastapi.testclient import TestClient
import httpx
import pytest

from auth_helpers import authenticated_headers
from afterword_engine import database as db_module, ingestion, main, quality
from afterword_engine.config import settings
from afterword_engine.covers import (
    search_alternate_covers,
    validate_user_cover_url,
)
from afterword_engine.database import (
    CUSTOM_COVER_URL_MIGRATION_VERSION,
    MIGRATIONS,
    SCORING_ARCHIVE_MIGRATION_VERSION,
    SOURCE_FETCH_STATE_MIGRATION_VERSION,
    candidate_has_user_cover,
    initialize,
    normalize_key,
    row,
    transaction,
)
from afterword_engine.identity import read_metadata_identity_hash
from afterword_engine.main import app


def _provider_client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def test_migration_v85_upgrades_and_preserves_source_state_and_scoring_archives(
    tmp_path, monkeypatch
):
    db_path = tmp_path / "custom-cover-upgrade.db"
    monkeypatch.setattr(settings, "db", str(db_path))

    pre_upgrade_migrations = [
        migration
        for migration in MIGRATIONS
        if migration[0] < CUSTOM_COVER_URL_MIGRATION_VERSION
    ]
    assert CUSTOM_COVER_URL_MIGRATION_VERSION == db_module.READING_CHALLENGES_BINGO_MIGRATION_VERSION + 1
    assert SOURCE_FETCH_STATE_MIGRATION_VERSION < SCORING_ARCHIVE_MIGRATION_VERSION
    monkeypatch.setattr(db_module, "MIGRATIONS", pre_upgrade_migrations)
    initialize(seed_demo=False)

    compressed_payload = b"\xfd7zXZ\x00test-scoring-archive-blob"
    expected_state = json.dumps({"etag": '"v1"', "seen": ["book-1"]})

    conn = sqlite3.connect(db_path)
    try:
        version_before = conn.execute(
            "SELECT MAX(version) FROM schema_migrations"
        ).fetchone()[0]
        reads_cols_before = {
            r[1] for r in conn.execute("PRAGMA table_info(reads)").fetchall()
        }
        assert version_before == db_module.READING_CHALLENGES_BINGO_MIGRATION_VERSION
        assert "custom_cover_url" not in reads_cols_before

        conn.execute(
            "INSERT INTO reads(title, author, rating, read_at, source) VALUES(?,?,?,?,?)",
            ("Pre-Upgrade Book", "Author Name", 5, "2026-01-10", "manual"),
        )
        source_id = conn.execute(
            "INSERT INTO sources(name, url, kind) VALUES(?,?,?)",
            ("Upgrade Feed", "https://feed.example.org/rss.xml", "rss"),
        ).lastrowid
        conn.execute(
            "INSERT INTO source_fetch_state(source_id, state) VALUES(?,?)",
            (source_id, expected_state),
        )
        archive_id = conn.execute(
            "INSERT INTO scoring_batch_archives(compressed, newest_captured_at, stored_bytes) "
            "VALUES(?,?,?)",
            (compressed_payload, "2026-01-15T00:00:00Z", len(compressed_payload)),
        ).lastrowid
        conn.execute(
            """
            INSERT INTO scoring_batch_archived(
                batch_id, archive_id, position, schema_version, capture_status,
                reason, captured_at, payload_encoding, payload_sha256, payload_bytes,
                read_count, candidate_count, vector_count, embedding_backend,
                embedding_model, shelf_evidence_indexed, segment_offset,
                segment_bytes, segment_sha256
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                "batch-pre-85",
                archive_id,
                0,
                1,
                "complete",
                "rescore",
                "2026-01-15T00:00:00Z",
                "json",
                "abc123",
                128,
                1,
                2,
                1,
                "hash",
                "local",
                0,
                0,
                128,
                "seg123",
            ),
        )
        conn.execute("INSERT INTO reading_challenges (title) VALUES (?)", ("Existing challenge",))
        conn.commit()
        budget_before = conn.execute(
            "SELECT used_bytes FROM recommendation_evidence_budget WHERE id=1"
        ).fetchone()[0]
    finally:
        conn.close()

    monkeypatch.setattr(db_module, "MIGRATIONS", MIGRATIONS)
    initialize(seed_demo=False)
    initialize(seed_demo=False)

    conn = sqlite3.connect(db_path)
    try:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert not conn.execute("PRAGMA foreign_key_check").fetchall()
        assert conn.execute(
            "SELECT 1 FROM schema_migrations WHERE version=?", (CUSTOM_COVER_URL_MIGRATION_VERSION,)
        ).fetchone() == (1,)
        assert conn.execute("SELECT title FROM reading_challenges").fetchone()[0] == "Existing challenge"
        version_after = conn.execute(
            "SELECT MAX(version) FROM schema_migrations"
        ).fetchone()[0]
        reads_cols_after = {
            r[1] for r in conn.execute("PRAGMA table_info(reads)").fetchall()
        }
        read_row = conn.execute(
            "SELECT title, custom_cover_url FROM reads WHERE title=?",
            ("Pre-Upgrade Book",),
        ).fetchone()
        state_row = conn.execute(
            "SELECT state FROM source_fetch_state WHERE source_id=?",
            (source_id,),
        ).fetchone()
        archive_row = conn.execute(
            "SELECT compressed, newest_captured_at, stored_bytes "
            "FROM scoring_batch_archives WHERE id=?",
            (archive_id,),
        ).fetchone()
        archived_batch = conn.execute(
            "SELECT archive_id, reason, payload_sha256 "
            "FROM scoring_batch_archived WHERE batch_id=?",
            ("batch-pre-85",),
        ).fetchone()
        budget_after = conn.execute(
            "SELECT used_bytes FROM recommendation_evidence_budget WHERE id=1"
        ).fetchone()[0]
    finally:
        conn.close()

    assert version_after == MIGRATIONS[-1][0]
    assert "custom_cover_url" in reads_cols_after
    assert read_row == ("Pre-Upgrade Book", None)
    assert state_row == (expected_state,)
    assert archive_row == (
        compressed_payload,
        "2026-01-15T00:00:00Z",
        len(compressed_payload),
    )
    assert archived_batch == (archive_id, "rescore", "abc123")
    assert budget_after == budget_before >= len(compressed_payload)


def test_validate_user_cover_url_accepts_public_https_and_rejects_unsafe():
    assert validate_user_cover_url(None) is None
    assert validate_user_cover_url("") is None
    assert validate_user_cover_url("   ") is None
    assert (
        validate_user_cover_url("https://covers.openlibrary.org/b/id/12345-L.jpg#frag")
        == "https://covers.openlibrary.org/b/id/12345-L.jpg"
    )
    assert (
        validate_user_cover_url("https://cdn.example-publisher.org/books/edition-2.webp?v=2")
        == "https://cdn.example-publisher.org/books/edition-2.webp?v=2"
    )

    invalid_urls = [
        "http://covers.openlibrary.org/b/id/12345-L.jpg",
        "javascript:alert(1)",
        "data:image/png;base64,AAAA",
        "https://user:pass@cdn.example.org/cover.jpg",
        "https://user@cdn.example.org/cover.jpg",
        "https://@cdn.example.org/cover.jpg",
        "https://localhost/cover.jpg",
        "https://sub.localhost/cover.jpg",
        "https://printer.local/cover.jpg",
        "https://metadata.internal/cover.jpg",
        "https://127.0.0.1/cover.jpg",
        "https://169.254.169.254/latest/meta-data/",
        "https://[::1]/cover.jpg",
        "https://2130706433/cover.jpg",
        "https://intranet/cover.jpg",
        "https://example.org/" + "a" * 1001,
    ]
    for bad in invalid_urls:
        with pytest.raises(ValueError, match="cover_url"):
            validate_user_cover_url(bad)


def test_search_alternate_covers_deduplicates_openlibrary_work_search_and_google_books():
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/works/OL42W.json" in url:
            return httpx.Response(
                200,
                json={
                    "key": "/works/OL42W",
                    "title": "Dune",
                    "covers": [101, 202, 101, -1, 303],
                },
            )
        if "openlibrary.org/search.json" in url:
            return httpx.Response(
                200,
                json={
                    "docs": [
                        {
                            "key": "/works/OL42W",
                            "title": "Dune",
                            "author_name": ["Frank Herbert"],
                            "cover_i": 202,
                            "first_publish_year": 1965,
                            "isbn": ["9780441172719"],
                        },
                        {
                            "key": "/works/OL99W",
                            "title": "Dune Illustrated Edition",
                            "author_name": ["Frank Herbert"],
                            "cover_i": 404,
                            "first_publish_year": 2019,
                        },
                    ]
                },
            )
        if "googleapis.com/books/v1/volumes" in url:
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "id": "gb-1",
                            "volumeInfo": {
                                "title": "Dune",
                                "authors": ["Frank Herbert"],
                                "publishedDate": "2020-01-01",
                                "imageLinks": {
                                    "thumbnail": "http://books.google.com/books/content?id=gb-1&printsec=frontcover"
                                },
                            },
                        },
                        {
                            "id": "gb-dup",
                            "volumeInfo": {
                                "title": "Dune",
                                "authors": ["Frank Herbert"],
                                "imageLinks": {
                                    "thumbnail": "https://books.google.com/books/content?id=gb-1&printsec=frontcover"
                                },
                            },
                        },
                    ]
                },
            )
        return httpx.Response(404)

    async def run():
        async with _provider_client(handler) as client:
            return await search_alternate_covers(
                "Dune",
                title="Dune",
                author="Frank Herbert",
                openlibrary_work_id="OL42W",
                limit=10,
                client=client,
                google_books_api_key="gb-test-key",
            )

    results = asyncio.run(run())
    urls = [item["cover_url"] for item in results]
    assert len(urls) == 5
    assert len(set(urls)) == 5
    assert "https://covers.openlibrary.org/b/id/101-L.jpg" in urls
    assert "https://covers.openlibrary.org/b/id/202-L.jpg" in urls
    assert "https://covers.openlibrary.org/b/id/303-L.jpg" in urls
    assert "https://covers.openlibrary.org/b/id/404-L.jpg" in urls
    assert "https://books.google.com/books/content?id=gb-1&printsec=frontcover" in urls


def test_covers_search_endpoint_returns_deduplicated_results(monkeypatch):
    async def fake_search_alternate_covers(query="", **kwargs):
        return [
            {
                "cover_url": "https://covers.openlibrary.org/b/id/111-L.jpg",
                "provider": "openlibrary",
                "provider_id": "/works/OL1W",
                "label": "Open Library edition",
                "title": "Piranesi",
                "author": "Susanna Clarke",
                "isbn": None,
                "publish_year": 2020,
            },
            {
                "cover_url": "https://covers.openlibrary.org/b/id/222-L.jpg",
                "provider": "openlibrary",
                "provider_id": "/works/OL1W",
                "label": "Open Library edition",
                "title": "Piranesi",
                "author": "Susanna Clarke",
                "isbn": None,
                "publish_year": 2021,
            },
        ]

    monkeypatch.setattr(main, "search_alternate_covers", fake_search_alternate_covers)
    with TestClient(app) as client:
        headers = authenticated_headers()
        bad = client.get("/api/covers/search", headers=headers)
        assert bad.status_code == 400

        resp = client.get(
            "/api/covers/search",
            params={"title": "Piranesi", "author": "Susanna Clarke", "openlibrary_work_id": "OL1W"},
            headers=headers,
        )
        assert resp.status_code == 200
        body = resp.json()
        assert len(body["results"]) == 2
        assert body["results"][0]["cover_url"] == "https://covers.openlibrary.org/b/id/111-L.jpg"


def test_candidate_and_read_cover_url_put_get_validation_and_reset():
    with TestClient(app) as client:
        headers = authenticated_headers()
        with transaction() as con:
            source_id = int(
                con.execute(
                    "INSERT INTO sources(name,url,kind,enabled) VALUES('Test Feed','https://example.org/feed','web',1)"
                ).lastrowid
            )
            cand_id = int(
                con.execute(
                    "INSERT INTO candidates(title,author,description,cover_url,source_url,source_id,status,normalized_key) "
                    "VALUES('Custom Cover Book','Jane Doe','Desc','https://covers.openlibrary.org/b/id/10-L.jpg','https://example.org/book',?,'saved',?)",
                    (source_id, normalize_key("Custom Cover Book", "Jane Doe")),
                ).lastrowid
            )
            con.execute(
                "INSERT OR REPLACE INTO candidate_quality(candidate_id,quality_status,quality_score,audit_version) "
                "VALUES(?,'accepted',0.95,'builtin-curated-v1')",
                (cand_id,),
            )
            con.execute(
                "INSERT INTO metadata_field_provenance(entity_type,entity_id,field,provider,provider_id,confidence,source_payload) "
                "VALUES('candidate',?,'cover_url','openlibrary','/works/OL55W',1.0,?)",
                (cand_id, json.dumps({"cover_url": "https://covers.openlibrary.org/b/id/10-L.jpg"})),
            )
            read_id = int(
                con.execute(
                    "INSERT INTO reads(title,author,rating,read_at,source) VALUES('Read Cover Book','John Roe',5,'2025-01-01','manual')"
                ).lastrowid
            )
            identity_hash = read_metadata_identity_hash(
                {"title": "Read Cover Book", "author": "John Roe", "isbn": ""}
            )
            con.execute(
                "INSERT INTO read_metadata(read_id,verified_work_id,identity_provider,identity_provider_id,identity_hash,cover_url) "
                "VALUES(?,'/works/OL77W','openlibrary','/works/OL77W',?,'https://covers.openlibrary.org/b/id/77-L.jpg')",
                (read_id, identity_hash),
            )

        custom_url = "https://cdn.my-bookshelf.example/editions/pt-br-cover.jpg"

        # Invalid URLs rejected with 400 on both endpoints
        for bad_url in (
            "http://example.org/cover.jpg",
            "https://user:pass@example.org/cover.jpg",
            "https://localhost/cover.jpg",
            "https://127.0.0.1/cover.jpg",
            "https://[::1]/cover.jpg",
        ):
            r_cand = client.put(
                f"/api/recommendations/{cand_id}/metadata",
                json={"cover_url": bad_url},
                headers=headers,
            )
            assert r_cand.status_code == 400
            r_read = client.put(
                f"/api/reading-history/{read_id}",
                json={"cover_url": bad_url},
                headers=headers,
            )
            assert r_read.status_code == 400

        # Persist custom HTTPS cover on candidate
        r_save_cand = client.put(
            f"/api/recommendations/{cand_id}/metadata",
            json={"cover_url": custom_url},
            headers=headers,
        )
        assert r_save_cand.status_code == 200
        assert r_save_cand.json()["cover_url"] == custom_url

        # Subsequent GET /api/recommendations preserves custom non-CDN HTTPS URL
        r_list = client.get("/api/recommendations", params={"status": "saved"}, headers=headers)
        assert r_list.status_code == 200
        saved_item = next(item for item in r_list.json() if item["id"] == cand_id)
        assert saved_item["cover_url"] == custom_url

        # Persist custom HTTPS cover on reading history item
        r_save_read = client.put(
            f"/api/reading-history/{read_id}",
            json={"cover_url": custom_url},
            headers=headers,
        )
        assert r_save_read.status_code == 200
        assert r_save_read.json()["cover_url"] == custom_url

        # Subsequent GET /api/reading-history prefers reads.custom_cover_url over read_metadata.cover_url
        r_hist = client.get("/api/reading-history", headers=headers)
        assert r_hist.status_code == 200
        hist_item = next(item for item in r_hist.json() if item["id"] == read_id)
        assert hist_item["cover_url"] == custom_url

        # Reset candidate cover_url to None -> removes user provenance & restores prior automatic cover
        r_reset_cand = client.put(
            f"/api/recommendations/{cand_id}/metadata",
            json={"cover_url": None},
            headers=headers,
        )
        assert r_reset_cand.status_code == 200
        assert r_reset_cand.json()["cover_url"] == "https://covers.openlibrary.org/b/id/10-L.jpg"
        with transaction() as con:
            assert not candidate_has_user_cover(con, cand_id)

        # Reset read cover_url to None -> clears custom_cover_url & restores read_metadata.cover_url
        r_reset_read = client.put(
            f"/api/reading-history/{read_id}",
            json={"cover_url": None},
            headers=headers,
        )
        assert r_reset_read.status_code == 200
        assert r_reset_read.json()["cover_url"] == "https://covers.openlibrary.org/b/id/77-L.jpg"

        r_hist_after = client.get("/api/reading-history", headers=headers)
        hist_item_after = next(item for item in r_hist_after.json() if item["id"] == read_id)
        assert hist_item_after["cover_url"] == "https://covers.openlibrary.org/b/id/77-L.jpg"


def test_quality_repair_and_read_metadata_refresh_preserve_user_locked_covers():
    with TestClient(app) as client:
        headers = authenticated_headers()
        with transaction() as con:
            source_id = int(
                con.execute(
                    "INSERT INTO sources(name,url,kind,enabled) VALUES('Sync Feed','https://example.org/sync','web',1)"
                ).lastrowid
            )
            cand_id = int(
                con.execute(
                    "INSERT INTO candidates(title,author,description,cover_url,source_url,source_id,status,normalized_key) "
                    "VALUES('Protected Book','Protected Author','Desc','https://covers.openlibrary.org/b/id/1-L.jpg','https://example.org/p',?,'saved',?)",
                    (source_id, normalize_key("Protected Book", "Protected Author")),
                ).lastrowid
            )
            read_id = int(
                con.execute(
                    "INSERT INTO reads(title,author,rating,read_at,source,openlibrary_work_id) "
                    "VALUES('Protected Read','Protected Author',5,'2025-02-01','manual','/works/OL88W')"
                ).lastrowid
            )

        user_cover = "https://cdn.example.org/my-chosen-edition.jpg"
        assert (
            client.put(
                f"/api/recommendations/{cand_id}/metadata",
                json={"cover_url": user_cover},
                headers=headers,
            ).status_code
            == 200
        )
        assert (
            client.put(
                f"/api/reading-history/{read_id}",
                json={"cover_url": user_cover},
                headers=headers,
            ).status_code
            == 200
        )

        # 1. Quality audit with a different catalog cover must NOT overwrite user cover
        with transaction() as con:
            candidate_row = dict(con.execute("SELECT * FROM candidates WHERE id=?", (cand_id,)).fetchone())
            quality._store_result(
                con,
                candidate_row,
                {
                    "quality_status": "accepted",
                    "quality_score": 0.99,
                    "flags": [],
                    "provider": "openlibrary",
                    "provider_id": "/works/OL88W",
                    "cover_url": "https://covers.openlibrary.org/b/id/99999-L.jpg",
                    "cover_provider": "openlibrary",
                    "cover_provider_id": "/works/OL88W",
                    "description": "Updated synopsis",
                    "description_provider": "openlibrary",
                    "description_provider_id": "/works/OL88W",
                },
            )
            after_accepted = con.execute("SELECT cover_url FROM candidates WHERE id=?", (cand_id,)).fetchone()
            assert after_accepted["cover_url"] == user_cover
            assert candidate_has_user_cover(con, cand_id)

            # 2. Quality audit with explicit pollution must NOT clear user cover
            candidate_row2 = dict(con.execute("SELECT * FROM candidates WHERE id=?", (cand_id,)).fetchone())
            quality._store_result(
                con,
                candidate_row2,
                {
                    "quality_status": "quarantine",
                    "quality_score": 0.2,
                    "flags": ["title_mismatch"],
                    "provider": "openlibrary",
                    "provider_id": "/works/OL88W",
                },
            )
            after_polluted = con.execute("SELECT cover_url FROM candidates WHERE id=?", (cand_id,)).fetchone()
            assert after_polluted["cover_url"] == user_cover
            assert candidate_has_user_cover(con, cand_id)

        # 3. Read metadata cache refresh must NOT wipe reads.custom_cover_url
        read_row = dict(row("SELECT * FROM reads WHERE id=?", (read_id,)))
        ingestion._persist_read_metadata_attempt(
            read_id=read_id,
            work_id="/works/OL88W",
            identity_hash=read_metadata_identity_hash(read_row),
            identity_provider="openlibrary",
            identity_provider_id="/works/OL88W",
            identity_evidence={"title_match": 1.0},
            metadata={"cover_url": "https://covers.openlibrary.org/b/id/88888-L.jpg"},
            metadata_provenance={"fields": {}},
            verified_work_id="/works/OL88W",
            description="Auto synopsis",
            description_kind="synopsis",
            genres=["Science Fiction"],
            setting_places=[],
            setting_periods=[],
            cover_url="https://covers.openlibrary.org/b/id/88888-L.jpg",
            release_date="2020-01-01",
            date_kind="catalog",
            checked_timestamp="2026-01-01T00:00:00+00:00",
        )
        r_hist = client.get("/api/reading-history", headers=headers)
        hist_item = next(item for item in r_hist.json() if item["id"] == read_id)
        assert hist_item["cover_url"] == user_cover
