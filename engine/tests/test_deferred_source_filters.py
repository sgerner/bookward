"""Tests for deferred untagged source filters across preview, audits, scoring, and serving."""

from __future__ import annotations

import asyncio
import json

import numpy as np
import pytest
from fastapi.testclient import TestClient

from auth_helpers import authenticated_headers

from afterword_engine import ingestion, profiles, quality as quality_module
from afterword_engine.config import settings
from afterword_engine.covers import METADATA_NORMALIZATION_VERSION
from afterword_engine.database import initialize, normalize_key, row, rows, transaction
from afterword_engine.digest import _candidate_rows as digest_candidate_rows, digest_config
from afterword_engine.ingestion import (
    SOURCE_PREVIEW_ENRICHMENT_SAMPLE_SIZE,
    preview_source,
    refresh_missing_candidate_metadata,
    scan_source,
)
from afterword_engine.main import app, handle_job
from afterword_engine.quality import QUALITY_AUDIT_BATCH_SIZE, audit_candidates
from afterword_engine.scoring import score_all


class _StubEmbedder:
    name = "stub-embedder"
    model = "stub-v1"

    async def embed(self, texts: list[str]) -> list[np.ndarray]:
        vectors: list[np.ndarray] = []
        for index, text in enumerate(texts):
            vec = np.ones(8, dtype=np.float32)
            vec[index % 8] += (sum(ord(ch) for ch in text) % 17) * 0.01
            vec /= np.linalg.norm(vec)
            vectors.append(vec)
        return vectors


@pytest.fixture()
def database(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "deferred_filters.db"))
    initialize(seed_demo=False)
    profiles.initialize_auth()
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,rating,source) VALUES(?,?,?,?)",
            ("Dune", "Frank Herbert", 5.0, "manual"),
        )
    return settings.db


def test_250_item_untagged_one_time_include_source_promotes_all_after_audits(
    database, monkeypatch
):
    """AC 1: A 250-item untagged one_time source with include_genres promotes all 250 matches after audits and scoring."""

    feed_items = [
        {
            "title": f"Untagged Space Opera {idx:03d}",
            "author": f"Author {idx:03d}",
            "source_url": f"https://example.com/books/{idx}",
            "genres": [],
        }
        for idx in range(1, 251)
    ]

    async def fake_fetch(_url, **_kwargs):
        return "application/rss+xml", [dict(item) for item in feed_items]

    async def no_scan_subjects(items):
        return [dict(item) for item in items]

    async def fake_resolve_catalog_match(title, author, **_kwargs):
        idx = int(title.rsplit(" ", 1)[1])
        return {
            "provider": "openlibrary",
            "provider_id": f"/works/OL{idx}W",
            "work_id": f"/works/OL{idx}W",
            "quality_score": 0.93,
            "title_match": 1.0,
            "author_match": 1.0,
            "catalog_title": title,
            "catalog_author": author,
            "description": f"Verified catalog synopsis for {title}.",
            "description_provider": "openlibrary",
            "description_provider_id": f"/works/OL{idx}W",
            "genres": ["Science fiction"],
            "genres_provider": "openlibrary",
            "genres_provider_id": f"/works/OL{idx}W",
        }

    monkeypatch.setattr(ingestion, "_fetch_and_parse_source", fake_fetch)
    monkeypatch.setattr(ingestion, "enrich_book_metadata", no_scan_subjects)
    monkeypatch.setattr(
        quality_module, "resolve_catalog_match", fake_resolve_catalog_match
    )

    with transaction() as con:
        source_id = con.execute(
            "INSERT INTO sources(name,url,enabled,lifecycle,filters) VALUES(?,?,1,'one_time',?) RETURNING id",
            (
                "Sci-Fi Import",
                "https://example.com/scifi-one-time.xml",
                json.dumps({"include_genres": ["Science fiction"]}),
            ),
        ).fetchone()[0]

    source = row("SELECT * FROM sources WHERE id=?", (source_id,))
    assert asyncio.run(scan_source(source)) == 250
    assert (
        row("SELECT COUNT(*) AS count FROM candidates WHERE source_id=?", (source_id,))[
            "count"
        ]
        == 250
    )

    # Even if quality_status were accepted before subjects arrived, untagged items must not promote.
    assert asyncio.run(score_all(embedder=_StubEmbedder())) == 0

    total_accepted = 0
    for _ in range(5):
        audit_summary = asyncio.run(
            audit_candidates(only_pending=True, limit=QUALITY_AUDIT_BATCH_SIZE)
        )
        total_accepted += audit_summary["accepted"]
    assert total_accepted == 250

    scored_count = asyncio.run(score_all(embedder=_StubEmbedder()))
    assert scored_count == 250
    assert (
        row(
            "SELECT COUNT(*) AS count FROM candidates WHERE source_id=? AND status='recommended'",
            (source_id,),
        )["count"]
        == 250
    )

    with TestClient(app, headers=authenticated_headers()) as client:
        served = []
        for offset in (0, 100, 200):
            page = client.get(
                f"/api/recommendations?status=recommended&limit=100&offset={offset}"
            )
            assert page.status_code == 200
            served.extend(page.json())
        assert len(served) == 250


def test_250_item_permanent_source_with_150_subjectless_items_avoids_starvation(
    database, monkeypatch
):
    """AC 2: 150 subjectless leading items record check timestamps and items 151..250 promote without starvation."""

    feed_items = [
        {
            "title": f"Permanent Feed Book {idx:03d}",
            "author": f"Feed Writer {idx:03d}",
            "source_url": f"https://example.com/perm/{idx}",
            "genres": [],
        }
        for idx in range(1, 251)
    ]
    enriched_titles_per_scan: list[list[str]] = []

    async def fake_fetch(_url, **_kwargs):
        return "application/rss+xml", [dict(item) for item in feed_items]

    async def fake_enrich(items):
        enriched_titles_per_scan.append([item["title"] for item in items])
        output = []
        for item in items:
            idx = int(item["title"].rsplit(" ", 1)[1])
            enriched = dict(item)
            if idx > 150:
                enriched["genres"] = ["Science fiction"]
            output.append(enriched)
        return output

    async def fake_resolve_catalog_match(title, author, **_kwargs):
        idx = int(title.rsplit(" ", 1)[1])
        genres = ["Science fiction"] if idx > 150 else []
        return {
            "provider": "openlibrary",
            "provider_id": f"/works/OLPERM{idx}W",
            "work_id": f"/works/OLPERM{idx}W",
            "quality_score": 0.91,
            "title_match": 1.0,
            "author_match": 1.0,
            "catalog_title": title,
            "catalog_author": author,
            "description": f"Catalog description for {title}.",
            "description_provider": "openlibrary",
            "description_provider_id": f"/works/OLPERM{idx}W",
            "genres": genres,
            "genres_provider": "openlibrary" if genres else "",
            "genres_provider_id": f"/works/OLPERM{idx}W" if genres else "",
        }

    monkeypatch.setattr(ingestion, "_fetch_and_parse_source", fake_fetch)
    monkeypatch.setattr(ingestion, "enrich_book_metadata", fake_enrich)
    monkeypatch.setattr(
        quality_module, "resolve_catalog_match", fake_resolve_catalog_match
    )

    with transaction() as con:
        source_id = con.execute(
            "INSERT INTO sources(name,url,enabled,lifecycle,filters) VALUES(?,?,1,'permanent',?) RETURNING id",
            (
                "Permanent Mixed Feed",
                "https://example.com/perm-mixed.xml",
                json.dumps({"include_genres": ["Science fiction"]}),
            ),
        ).fetchone()[0]

    source = row("SELECT * FROM sources WHERE id=?", (source_id,))
    assert asyncio.run(scan_source(source)) == 250
    # First scan enriched 3 chunks of 50 (items 1..150) and recorded check timestamps on all 150.
    first_scan_enriched = [title for batch in enriched_titles_per_scan for title in batch]
    assert len(first_scan_enriched) == 150
    assert first_scan_enriched[0] == "Permanent Feed Book 001"
    assert first_scan_enriched[-1] == "Permanent Feed Book 150"

    leading_checked = rows(
        """SELECT c.title, q.metadata_checked_at, q.metadata_version
        FROM candidates c JOIN candidate_quality q ON q.candidate_id=c.id
        WHERE c.source_id=? ORDER BY c.id ASC LIMIT 150""",
        (source_id,),
    )
    assert len(leading_checked) == 150
    assert all(
        item["metadata_checked_at"]
        and item["metadata_version"] == METADATA_NORMALIZATION_VERSION
        for item in leading_checked
    )

    # Background audits populate genres and check timestamps on items 151..250 without starving them.
    for _ in range(5):
        asyncio.run(audit_candidates(only_pending=True, limit=QUALITY_AUDIT_BATCH_SIZE))

    all_checked = rows(
        """SELECT q.metadata_checked_at, q.metadata_version
        FROM candidates c JOIN candidate_quality q ON q.candidate_id=c.id
        WHERE c.source_id=?""",
        (source_id,),
    )
    assert len(all_checked) == 250
    assert all(
        item["metadata_checked_at"]
        and item["metadata_version"] == METADATA_NORMALIZATION_VERSION
        for item in all_checked
    )

    # A subsequent scan skips all 250 recently checked items rather than re-enriching 1..150.
    enriched_titles_per_scan.clear()
    assert asyncio.run(scan_source(row("SELECT * FROM sources WHERE id=?", (source_id,)))) == 250
    assert enriched_titles_per_scan == []

    scored_count = asyncio.run(score_all(embedder=_StubEmbedder()))
    assert scored_count == 100
    promoted = rows(
        "SELECT title FROM candidates WHERE source_id=? AND status='recommended' ORDER BY title ASC",
        (source_id,),
    )
    assert len(promoted) == 100
    assert promoted[0]["title"] == "Permanent Feed Book 151"
    assert promoted[-1]["title"] == "Permanent Feed Book 250"

    unpromoted_leading = row(
        "SELECT COUNT(*) AS count FROM candidates WHERE source_id=? AND status='new'",
        (source_id,),
    )["count"]
    assert unpromoted_leading == 150


def test_preview_source_reuses_stored_genres_bounds_sample_and_reports_untagged(
    database, monkeypatch
):
    """AC 3: preview_source reuses known genres, enriches a bounded sample within timeout, and reports untagged_count."""

    with transaction() as con:
        src_id = con.execute(
            "INSERT INTO sources(name,url,enabled) VALUES('Seed','https://example.com/seed',1) RETURNING id"
        ).fetchone()[0]
        con.execute(
            "INSERT INTO candidates(title,author,source_id,genres,normalized_key) VALUES(?,?,?,?,?)",
            (
                "Known Sci-Fi Title",
                "Known Author",
                src_id,
                json.dumps(["Science fiction"]),
                normalize_key("Known Sci-Fi Title", "Known Author"),
            ),
        )

    feed_items = [
        {"title": "Known Sci-Fi Title", "author": "Known Author", "genres": []},
        {"title": "Inline Romance Title", "author": "Other Author", "genres": ["Romance"]},
        *[
            {"title": f"Untagged Novel {idx}", "author": "Mystery Writer", "genres": []}
            for idx in range(1, 13)
        ],
    ]
    sampled_batches: list[list[str]] = []

    async def fake_fetch(url, include_resolved_url=False):
        if url.endswith("/empty"):
            return ("application/rss+xml", [], url) if include_resolved_url else ("application/rss+xml", [])
        return (
            ("application/rss+xml", [dict(item) for item in feed_items], url)
            if include_resolved_url
            else ("application/rss+xml", [dict(item) for item in feed_items])
        )

    async def fake_enrich(items):
        sampled_batches.append([item["title"] for item in items])
        enriched = []
        for idx, item in enumerate(items):
            copy = dict(item)
            if idx < 2:
                copy["genres"] = ["Science fiction"]
            elif idx == 2:
                copy["genres"] = ["Cooking"]
            enriched.append(copy)
        return enriched

    monkeypatch.setattr(ingestion, "_fetch_and_parse_source", fake_fetch)
    monkeypatch.setattr(ingestion, "enrich_book_metadata", fake_enrich)

    with TestClient(app, headers=authenticated_headers()) as client:
        resp = client.post(
            "/api/sources/preview",
            json={
                "url": "https://example.com/untagged.xml",
                "filters": {"include_genres": ["Science fiction"]},
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        # Known Sci-Fi Title was hydrated from SQLite without consuming the 5-item sample!
        assert len(sampled_batches) == 1
        assert len(sampled_batches[0]) == SOURCE_PREVIEW_ENRICHMENT_SAMPLE_SIZE
        assert "Known Sci-Fi Title" not in sampled_batches[0]
        # 1 stored match + 2 sampled matches = 3 confirmed; 2 sampled remained untagged + 7 unsampled = 9 untagged.
        assert body["raw_count"] == 14
        assert body["count"] == 3
        assert body["untagged_count"] == 9

        empty_resp = client.post(
            "/api/sources/preview",
            json={
                "url": "https://example.com/empty",
                "filters": {"include_genres": ["Science fiction"]},
            },
        )
        assert empty_resp.status_code == 200
        assert empty_resp.json() == {
            "url": "https://example.com/empty",
            "content_type": "application/rss+xml",
            "count": 0,
            "raw_count": 0,
            "untagged_count": 0,
            "sample": [],
        }

    # Slow catalog lookups time out cleanly within settings.source_timeout_seconds.
    monkeypatch.setattr(settings, "source_timeout_seconds", 0.4)

    async def stalling_enrich(_items):
        await asyncio.sleep(5.0)
        return []

    monkeypatch.setattr(ingestion, "enrich_book_metadata", stalling_enrich)
    timed_preview = asyncio.run(
        preview_source(
            "https://example.com/untagged.xml",
            filters={"include_genres": ["Science fiction"]},
        )
    )
    assert timed_preview["count"] == 1  # Stored SQLite genre match still succeeds!
    assert timed_preview["untagged_count"] == 12
    assert timed_preview["raw_count"] == 14


def test_preview_source_leaves_uninitialized_profile_database_untouched(
    tmp_path, monkeypatch
):
    database_path = tmp_path / "cold-profile.db"
    monkeypatch.setattr(settings, "db", str(database_path))

    async def fake_fetch(_url, include_resolved_url=False):
        items = [
            {"title": "Cold Feed Book One", "author": "A. Reader", "genres": []},
            {"title": "Cold Feed Book Two", "author": "B. Reader", "genres": []},
        ]
        if include_resolved_url:
            return "application/rss+xml", items, _url
        return "application/rss+xml", items

    async def fake_resolve_metadata(title, author, *_args, **_kwargs):
        return {
            "cover_url": "",
            "description": "",
            "release_date": "",
            "genres": [],
            "provider": "",
            "provider_id": "",
            "work_id": "",
            "title_match": 0.0,
            "author_match": 0.0,
            "description_candidate": None,
            "metadata_provenance": {},
        }

    monkeypatch.setattr(ingestion, "_fetch_and_parse_source", fake_fetch)
    monkeypatch.setattr(ingestion, "resolve_book_metadata", fake_resolve_metadata)

    preview = asyncio.run(
        preview_source(
            "https://example.com/cold-feed.xml",
            filters={"include_genres": ["Science fiction"]},
        )
    )

    assert preview["raw_count"] == 2
    assert preview["count"] == 0
    assert preview["untagged_count"] == 2
    assert not database_path.exists()


@pytest.mark.parametrize("provider", ["openlibrary", "google_books", "apple_books"])
def test_excluded_catalog_genres_from_audits_and_metadata_refresh_never_appear_in_discover(
    database, monkeypatch, provider
):
    """AC 4: Candidates receiving excluded genres from Open Library, Google Books, or Apple Books never appear in Discover."""

    with transaction() as con:
        source_id = con.execute(
            "INSERT INTO sources(name,url,enabled,filters) VALUES(?,?,1,?) RETURNING id",
            (
                f"No Romance ({provider})",
                f"https://example.com/no-romance-{provider}",
                json.dumps({"exclude_genres": ["Romance"]}),
            ),
        ).fetchone()[0]
        audit_cid = con.execute(
            "INSERT INTO candidates(title,author,source_id,status,genres,normalized_key) "
            "VALUES(?,?,?,'new','[]',?) RETURNING id",
            (
                f"Audit Tagged {provider}",
                "Catalog Author",
                source_id,
                normalize_key(f"Audit Tagged {provider}", "Catalog Author"),
            ),
        ).fetchone()[0]
        refresh_cid = con.execute(
            "INSERT INTO candidates(title,author,source_id,status,score,genres,normalized_key) "
            "VALUES(?,?,?,'recommended',88.5,'[]',?) RETURNING id",
            (
                f"Refresh Tagged {provider}",
                "Catalog Author",
                source_id,
                normalize_key(f"Refresh Tagged {provider}", "Catalog Author"),
            ),
        ).fetchone()[0]
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.9,"
            "audit_version=?,audited_at=CURRENT_TIMESTAMP,"
            "provider=?,provider_id=?,work_id=? WHERE candidate_id=?",
            (
                quality_module.QUALITY_VERSION,
                provider,
                f"id-{provider}-2",
                f"work-{provider}-2",
                refresh_cid,
            ),
        )

    async def fake_resolve_catalog_match(title, author, **_kwargs):
        return {
            "provider": provider,
            "provider_id": f"id-{provider}-1",
            "work_id": f"work-{provider}-1",
            "quality_score": 0.92,
            "title_match": 1.0,
            "author_match": 1.0,
            "catalog_title": title,
            "catalog_author": author,
            "description": "Romantic drama.",
            "description_provider": provider,
            "description_provider_id": f"id-{provider}-1",
            "genres": ["Contemporary Romance"],
            "genres_provider": provider,
            "genres_provider_id": f"id-{provider}-1",
        }

    async def fake_enrich(items):
        output = []
        for item in items:
            enriched = dict(item)
            enriched["genres"] = ["Historical Romance"]
            enriched["_genres_provider"] = provider
            enriched["_genres_provider_id"] = f"id-{provider}-2"
            output.append(enriched)
        return output

    monkeypatch.setattr(
        quality_module, "resolve_catalog_match", fake_resolve_catalog_match
    )
    monkeypatch.setattr(ingestion, "enrich_book_metadata", fake_enrich)

    audit_summary = asyncio.run(audit_candidates(only_pending=True, limit=10))
    assert audit_summary["accepted"] == 1
    assert json.loads(
        row("SELECT genres FROM candidates WHERE id=?", (audit_cid,))["genres"]
    ) == ["Contemporary Romance"]

    assert asyncio.run(refresh_missing_candidate_metadata()) == 1
    assert json.loads(
        row("SELECT genres FROM candidates WHERE id=?", (refresh_cid,))["genres"]
    ) == ["Historical Romance"]

    # Even BEFORE score_all runs, Discover serving blocks both candidates immediately.
    with TestClient(app, headers=authenticated_headers()) as client:
        discover_ids = {
            item["id"] for item in client.get("/api/overview").json()["recommendations"]
        }
        assert audit_cid not in discover_ids
        assert refresh_cid not in discover_ids

    # Running score_all refuses to promote audit_cid and demotes refresh_cid to 'new'.
    assert asyncio.run(score_all(embedder=_StubEmbedder())) == 0
    assert row("SELECT status,score FROM candidates WHERE id=?", (audit_cid,)) == {
        "status": "new",
        "score": 0.0,
    }
    assert row("SELECT status,score FROM candidates WHERE id=?", (refresh_cid,)) == {
        "status": "new",
        "score": 0.0,
    }


def test_put_source_filters_hides_and_demotes_books_across_filtered_zero_one_time_and_disabled_sources(
    database, monkeypatch
):
    """AC 5 & Req 8: PUT /api/sources/{id} hides excluded books on filtered:0 rescans, preserves Shortlist/History, and triggers rescoring."""

    async def romance_feed(_url, **_kwargs):
        return "application/json", [
            {"title": "Promoted Book", "author": "Writer A", "genres": ["Fantasy"]},
            {"title": "Saved Book", "author": "Writer B", "genres": ["Fantasy"]},
            {"title": "Rejected Book", "author": "Writer C", "genres": ["Fantasy"]},
        ]

    async def no_enrichment(items):
        return items

    async def noop_audit(*_args, **_kwargs):
        return {"checked": 0, "accepted": 0, "quarantined": 0, "rejected": 0}

    monkeypatch.setattr(ingestion, "_fetch_and_parse_source", romance_feed)
    monkeypatch.setattr(ingestion, "enrich_book_metadata", no_enrichment)
    monkeypatch.setattr("afterword_engine.main.audit_candidates", noop_audit)
    monkeypatch.setattr(
        "afterword_engine.scoring.get_embedder", lambda *_a, **_kw: _StubEmbedder()
    )

    with transaction() as con:
        perm_id = con.execute(
            "INSERT INTO sources(name,url,enabled,lifecycle) VALUES(?,?,1,'permanent') RETURNING id",
            ("Fantasy Feed", "https://example.com/fantasy-feed"),
        ).fetchone()[0]
        disabled_id = con.execute(
            "INSERT INTO sources(name,url,enabled,lifecycle) VALUES(?,?,0,'permanent') RETURNING id",
            ("Disabled Feed", "https://example.com/disabled-feed"),
        ).fetchone()[0]
        one_time_id = con.execute(
            "INSERT INTO sources(name,url,enabled,lifecycle,last_scanned_at) "
            "VALUES(?,?,1,'one_time','2026-10-01 00:00:00') RETURNING id",
            ("One-Time Feed", "https://example.com/one-time-feed"),
        ).fetchone()[0]
        one_time_cid = con.execute(
            "INSERT INTO candidates(title,author,source_id,status,score,genres,normalized_key) "
            "VALUES('One-Time Book','Writer D',?,'recommended',85.0,?,?) RETURNING id",
            (
                one_time_id,
                json.dumps(["Fantasy"]),
                normalize_key("One-Time Book", "Writer D"),
            ),
        ).fetchone()[0]
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.9 WHERE candidate_id=?",
            (one_time_cid,),
        )

    assert asyncio.run(scan_source(row("SELECT * FROM sources WHERE id=?", (perm_id,)))) == 3
    promoted_cid = row("SELECT id FROM candidates WHERE title='Promoted Book'")["id"]
    saved_cid = row("SELECT id FROM candidates WHERE title='Saved Book'")["id"]
    rejected_cid = row("SELECT id FROM candidates WHERE title='Rejected Book'")["id"]

    with transaction() as con:
        for cid in (promoted_cid, saved_cid, rejected_cid):
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.92 WHERE candidate_id=?",
                (cid,),
            )
        con.execute(
            "UPDATE candidates SET status='recommended',score=91.0 WHERE id=?",
            (promoted_cid,),
        )
        con.execute("UPDATE candidates SET status='saved' WHERE id=?", (saved_cid,))
        con.execute("UPDATE candidates SET status='rejected' WHERE id=?", (rejected_cid,))
        con.execute(
            "INSERT INTO feedback(candidate_id,action,previous_status) VALUES(?,'reject','recommended')",
            (rejected_cid,),
        )

    with TestClient(app, headers=authenticated_headers()) as client:
        before_recs = {
            item["id"] for item in client.get("/api/overview").json()["recommendations"]
        }
        assert promoted_cid in before_recs
        assert one_time_cid in before_recs

        # 1) Edit permanent source filters to exclude all books -> immediate Discover removal + filtered:0 rescan + demotion.
        updated_perm = client.put(
            f"/api/sources/{perm_id}",
            json={"filters": {"exclude_genres": ["Fantasy"]}},
        )
        assert updated_perm.status_code == 200
        assert updated_perm.json()["job_id"]

        # Immediate serving check before background worker runs:
        immediate_overview = client.get("/api/overview").json()
        immediate_rec_ids = {
            item["id"]
            for item in immediate_overview["recommendations"]
            if item["status"] == "recommended"
        }
        assert promoted_cid not in immediate_rec_ids
        # Saved and rejected archive items remain visible regardless of source filter changes!
        shortlist_ids = {
            item["id"]
            for item in client.get("/api/recommendations?status=saved").json()
        }
        assert saved_cid in shortlist_ids
        assert rejected_cid in {item["id"] for item in immediate_overview["decisions"]}

        # Run queued source scan -> records filtered:0, keeps provenance, and demotes promoted_cid!
        job_result = asyncio.run(handle_job(f"source:{perm_id}"))
        assert job_result["collected"] == 0
        assert row("SELECT last_status FROM sources WHERE id=?", (perm_id,))[
            "last_status"
        ] == "filtered:0"
        assert row("SELECT status,score,source_id FROM candidates WHERE id=?", (promoted_cid,)) == {
            "status": "new",
            "score": 0.0,
            "source_id": perm_id,
        }
        assert [
            int(r["source_id"])
            for r in rows(
                "SELECT source_id FROM candidate_sources WHERE candidate_id=?",
                (promoted_cid,),
            )
        ] == [perm_id]

        # 2) Edit one-time source filters -> resets completion, queues scan/score, and demotes one_time_cid.
        updated_one_time = client.put(
            f"/api/sources/{one_time_id}",
            json={"filters": {"include_genres": ["Hard Sci-Fi"]}},
        )
        assert updated_one_time.status_code == 200
        assert updated_one_time.json()["job_id"]
        asyncio.run(handle_job(f"source:{one_time_id}"))
        assert row("SELECT status,score FROM candidates WHERE id=?", (one_time_cid,)) == {
            "status": "new",
            "score": 0.0,
        }

        # 3) Edit disabled source filters -> queues score job even while disabled.
        with transaction() as con:
            con.execute("DELETE FROM jobs WHERE status='queued'")
        updated_disabled = client.put(
            f"/api/sources/{disabled_id}",
            json={"filters": {"include_genres": ["Science fiction"]}},
        )
        assert updated_disabled.status_code == 200
        assert updated_disabled.json()["job_id"]
        queued_kinds = [
            r["kind"] for r in rows("SELECT kind FROM jobs WHERE status='queued'")
        ]
        assert "score" in queued_kinds


def test_shared_candidate_excluded_by_source_a_uses_source_b_attribution_and_weight(
    database, monkeypatch
):
    """AC 6: A shared candidate excluded by Source A stays in Discover with Source B's attribution and weight."""

    monkeypatch.setattr(
        "afterword_engine.scoring.get_embedder", lambda *_a, **_kw: _StubEmbedder()
    )

    with transaction() as con:
        source_a_id = con.execute(
            "INSERT INTO sources(name,url,enabled,weight,filters) VALUES(?,?,1,2.0,?) RETURNING id",
            (
                "Source A Heavy",
                "https://example.com/source-a",
                json.dumps({"exclude_genres": []}),
            ),
        ).fetchone()[0]
        source_b_id = con.execute(
            "INSERT INTO sources(name,url,enabled,weight,filters) VALUES(?,?,1,1.0,?) RETURNING id",
            (
                "Source B Light",
                "https://example.com/source-b",
                json.dumps({"include_genres": ["Science fiction"]}),
            ),
        ).fetchone()[0]

        shared_cid = con.execute(
            "INSERT INTO candidates(title,author,description,source_id,status,genres,normalized_key) "
            "VALUES(?,?,?,?,'new',?,?) RETURNING id",
            (
                "Shared Galactic Novel",
                "Shared Author",
                "Epic interstellar science fiction.",
                source_a_id,
                json.dumps(["Science fiction", "Space Opera"]),
                normalize_key("Shared Galactic Novel", "Shared Author"),
            ),
        ).fetchone()[0]
        con.execute(
            "INSERT INTO candidate_sources(candidate_id,source_id,source_url) VALUES(?,?,?)",
            (shared_cid, source_b_id, "https://example.com/source-b/shared"),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.95 WHERE candidate_id=?",
            (shared_cid,),
        )

        # Control candidate owned exclusively by a weight-1.0 source with identical text/genres/quality
        # so we can verify Source B's exact weight is used when Source A excludes the shared book.
        control_source_id = con.execute(
            "INSERT INTO sources(name,url,enabled,weight) VALUES('Control 1.0','https://example.com/control',1,1.0) RETURNING id"
        ).fetchone()[0]
        control_cid = con.execute(
            "INSERT INTO candidates(title,author,description,source_id,status,genres,normalized_key) "
            "VALUES(?,?,?,?,'new',?,?) RETURNING id",
            (
                "Shared Galactic Novel",
                "Control Author",
                "Epic interstellar science fiction.",
                control_source_id,
                json.dumps(["Science fiction", "Space Opera"]),
                normalize_key("Shared Galactic Novel", "Control Author"),
            ),
        ).fetchone()[0]
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.95 WHERE candidate_id=?",
            (control_cid,),
        )

    # Initially Source A allows Space Opera, so Source A (weight=2.0) wins attribution and boosts score.
    asyncio.run(score_all(embedder=_StubEmbedder()))
    before_shared = row("SELECT score,explanation,source_id FROM candidates WHERE id=?", (shared_cid,))
    before_control = row("SELECT score FROM candidates WHERE id=?", (control_cid,))
    assert before_shared["source_id"] == source_a_id
    assert before_shared["score"] > before_control["score"]
    assert "From Source A Heavy" in json.loads(before_shared["explanation"])

    # Now Source A excludes Space Opera, while Source B (weight=1.0) permits Science fiction.
    with TestClient(app, headers=authenticated_headers()) as client:
        resp = client.put(
            f"/api/sources/{source_a_id}",
            json={"filters": {"exclude_genres": ["Space Opera"]}},
        )
        assert resp.status_code == 200

        # Immediate Discover serving switches attribution and explanation to Source B even before rescore runs!
        immediate_recs = {
            item["id"]: item
            for item in client.get("/api/recommendations?status=recommended").json()
        }
        assert shared_cid in immediate_recs
        assert immediate_recs[shared_cid]["source_name"] == "Source B Light"
        assert immediate_recs[shared_cid]["source_id"] == source_b_id
        assert "From Source B Light" in immediate_recs[shared_cid]["explanation"]
        assert "From Source A Heavy" not in immediate_recs[shared_cid]["explanation"]

    # After rescoring, score uses Source B's weight (1.0) rather than Source A's weight (2.0),
    # while SQLite provenance memberships for both Source A and Source B remain intact.
    asyncio.run(score_all(embedder=_StubEmbedder()))
    after_shared = row("SELECT score,explanation,status,source_id FROM candidates WHERE id=?", (shared_cid,))
    after_control = row("SELECT score FROM candidates WHERE id=?", (control_cid,))
    assert after_shared["status"] == "recommended"
    assert after_shared["score"] == after_control["score"]
    assert "From Source B Light" in json.loads(after_shared["explanation"])
    assert "From Source A Heavy" not in json.loads(after_shared["explanation"])
    assert sorted(
        int(r["source_id"])
        for r in rows(
            "SELECT source_id FROM candidate_sources WHERE candidate_id=?",
            (shared_cid,),
        )
    ) == sorted([source_a_id, source_b_id])

    # Digest candidate selection also attributes to Source B.
    digest_items = {
        int(item["id"]): item
        for item in digest_candidate_rows({**digest_config(), "minimum_score": 0})
    }
    assert shared_cid in digest_items
    assert digest_items[shared_cid]["source_name"] == "Source B Light"
