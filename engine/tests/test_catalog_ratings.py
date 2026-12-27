"""Rating priors must follow a verified work, never a scraped source or stale row."""

import asyncio
import json

import pytest
import respx

from afterword_engine.catalog_ratings import (
    attach_catalog_rating,
    rating_adjustment,
    rating_snapshot,
    parse_catalog_rating,
)
from afterword_engine.config import settings
from afterword_engine.covers import GOOGLE_BOOKS_SEARCH, OPEN_LIBRARY_SEARCH
from afterword_engine.database import connect, initialize, row, transaction
from afterword_engine.embeddings import LocalHashingEmbedder
from afterword_engine.quality import APPLE_BOOKS_SEARCH, audit_candidates
from afterword_engine.scoring import score_all, score_single_book
from afterword_engine.scoring_evidence import load_scoring_batch, verify_scoring_batch_replay

TITLE = "The Winter Lens"
AUTHOR = "Marin North"


@pytest.mark.parametrize("average,count", [
    (True, 123), (5, True), (float("nan"), 50), (float("inf"), 50),
    (0, 100), (5.1, 100), (5, 4), (3, 1_000_000_001), (3, 100.5), ("5", 5),
    (None, 8), ([2], 8), (5, "123"), (5, None),
])
def test_bad_ratings_and_tiny_samples_are_ignored(average, count):
    assert not parse_catalog_rating(average, count)
    assert rating_adjustment({"provider": "openlibrary", "average": average, "count": count}) == (0, "")


def test_conservative_rating_limits_and_matching(monkeypatch):
    def points(average, count, provider="openlibrary"):
        return rating_adjustment({"provider": provider, "average": average, "count": count})[0]

    assert points(1, 100) == -6
    assert points(5, 100) == 3
    assert 0 < points(4.5, 5) < points(4.5, 25) == 2
    assert points(3.5, 25) == -4
    assert points(4, 100) == points(4.4, 10, "apple_books") == points(5, 100, "source") == 0

    audit = {
        "quality_score": 1, "catalog_title": TITLE, "catalog_author": AUTHOR,
        "provider": "openlibrary", "provider_id": "/works/OL123W", "work_id": "/works/OL123W",
        "rating_average": 3.75, "rating_count": 18,
    }
    record = rating_snapshot(TITLE, AUTHOR, audit)
    assert record
    for changed in [
        {"provider": "source"}, {"provider_id": ""}, {"work_id": "/works/OL1234W"},
        {"quality_score": 0.98}, {"identifier_mismatch": True}, {"identifier_evidence": "mismatch"},
        {"catalog_author": "Other Author"}, {"catalog_title": TITLE + ": The Sequel"},
    ]:
        assert rating_snapshot(TITLE, AUTHOR, {**audit, **changed}) is None
    quality = {
        "quality_status": "accepted", "catalog_confidence": 1, "_catalog_rating": record,
        "quality_provider": "openlibrary", "quality_provider_id": "/works/OL123W",
        "quality_work_id": "/works/OL123W",
    }
    candidate = {"title": TITLE, "author": AUTHOR}
    attach_catalog_rating(candidate, quality)
    assert candidate["catalog_rating"] == {"provider": "openlibrary", "average": 3.75, "count": 18}
    for changed in [
        {"quality_provider": "source"}, {"quality_provider_id": "/works/OL1234W"},
        {"quality_work_id": "/works/OL5W"}, {"quality_openlibrary_work_id": "/works/OL6W"},
        {"quality_status": "pending"}, {"catalog_confidence": 0.95},
        {"_catalog_rating": "{}"}, {"_catalog_rating": "{"}, {"_catalog_rating": "null"},
        {"_catalog_rating": json.dumps({**json.loads(record), "average": -1})},
    ]:
        item = candidate.copy()
        attach_catalog_rating(item, {**quality, **changed})
        assert "catalog_rating" not in item
    for changed in [
        {"title": "Sequel"}, {"author": "Other Author"}, {"openlibrary_work_id": "/works/OL4W"},
    ]:
        item = {**candidate, **changed}
        attach_catalog_rating(item, quality)
        assert "catalog_rating" not in item
    monkeypatch.setattr(settings, "community_ratings_enabled", False)
    assert rating_snapshot(TITLE, AUTHOR, audit) is None
    attach_catalog_rating(candidate, quality)
    assert "catalog_rating" not in candidate


@pytest.mark.parametrize("provider", ["openlibrary", "google_books", "apple_books"])
def test_audited_prior_replays_and_disappears_after_an_edit(provider, monkeypatch, google_books_key):
    initialize()
    with transaction() as con:
        con.execute("DELETE FROM reads")
        con.execute("DELETE FROM candidates")
        con.execute(
            "INSERT INTO reads(title,author,rating,source) VALUES('Earlier Read','An Author',4,'fixture')"
        )
        con.execute(
            "INSERT INTO candidates(title,author,source_url,normalized_key,source_id) "
            "SELECT ?,?,'https://example.com/book','winter lens',id FROM sources WHERE url='builtin://upcoming'",
            (TITLE, AUTHOR),
        )

    with respx.mock(assert_all_called=False) as router:
        ol = router.get(OPEN_LIBRARY_SEARCH).respond(200, json={"docs": [{
            "key": "/works/OL123W", "title": TITLE, "author_name": [AUTHOR],
            "ratings_average": 4.875, "ratings_count": 120,
        }] if provider == "openlibrary" else []})
        router.get(GOOGLE_BOOKS_SEARCH).respond(200, json={"items": [{
            "id": "volume", "volumeInfo": {
                "title": TITLE, "authors": [AUTHOR], "averageRating": 4.875, "ratingsCount": 120,
            },
        }] if provider == "google_books" else []})
        router.get(APPLE_BOOKS_SEARCH).respond(200, json={"results": [{
            "trackId": 5312, "trackName": TITLE, "artistName": AUTHOR,
            "averageUserRating": 4.875, "userRatingCount": 120,
        }] if provider == "apple_books" else []})
        asyncio.run(audit_candidates(only_pending=False))
        assert "ratings_average,ratings_count" in ol.calls[0].request.url.params["fields"]

    quality = row("SELECT quality_status,catalog_rating FROM candidate_quality")
    assert quality["quality_status"] == "accepted"
    assert json.loads(quality["catalog_rating"])["provider"] == provider

    embedder = LocalHashingEmbedder()

    def score():
        assert asyncio.run(score_all(embedder=embedder)) == 1
        with connect() as con:
            current = con.execute("SELECT score,score_batch_id FROM candidates").fetchone()
            return current["score"], load_scoring_batch(con, current["score_batch_id"])

    with_rating, evidence = score()
    assert evidence["decision"]["candidate_inputs"][0]["catalog_rating"] == {
        "average": 4.875, "count": 120, "provider": provider,
    }
    checked = asyncio.run(score_single_book(title=TITLE, author=AUTHOR, enrich=False, embedder=embedder))
    assert any("4.88 out of 5 from 120" in r for r in checked["explanation"])
    assert checked["score"] == with_rating

    monkeypatch.setattr(settings, "community_ratings_enabled", False)
    without, disabled = score()
    assert with_rating - without == pytest.approx(3, abs=0.1)
    assert "catalog_rating" not in disabled["decision"]["candidate_inputs"][0]
    assert verify_scoring_batch_replay(evidence)["matches_archived"]

    monkeypatch.setattr(settings, "community_ratings_enabled", True)
    with transaction() as con:
        con.execute("UPDATE candidates SET author='Other Author'")
    _, edited = score()
    assert "catalog_rating" not in edited["decision"]["candidate_inputs"][0]


@pytest.mark.parametrize("provider", ["openlibrary", "google_books"])
@pytest.mark.parametrize("enabled", [True, False])
def test_sparse_refresh_captures_verified_rating_without_extra_requests(provider, enabled, monkeypatch, google_books_key):
    from afterword_engine.main import handle_job

    monkeypatch.setattr(settings, "community_ratings_enabled", enabled)
    initialize()
    provider_id = "/works/OL123W" if provider == "openlibrary" else "volume123"
    work_id = provider_id if provider == "openlibrary" else ""
    with transaction() as con:
        con.execute("DELETE FROM candidates")
        cid = con.execute(
            "INSERT INTO candidates(title,author,description,release_date,genres,normalized_key) "
            "VALUES(?,?,?,'2020-01-01','[\"Fiction\"]','winter lens')",
            (TITLE, AUTHOR, "Existing description"),
        ).lastrowid
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',quality_score=1,"
            "provider=?,provider_id=?,work_id=?,openlibrary_work_id=? WHERE candidate_id=?",
            (provider, provider_id, work_id, work_id, cid),
        )
    with respx.mock(assert_all_called=False) as router:
        ol = router.get(OPEN_LIBRARY_SEARCH).respond(200, json={"docs": [{
            "key": "/works/OL123W", "title": TITLE, "author_name": [AUTHOR],
            "ratings_average": 4.8, "ratings_count": 120,
        }]})
        google = router.get(GOOGLE_BOOKS_SEARCH).respond(200, json={"items": [{
            "id": "volume123", "volumeInfo": {"title": TITLE, "authors": [AUTHOR],
            "averageRating": 4.8, "ratingsCount": 120},
        }]})
        job = asyncio.run(handle_job("metadata"))
    assert ol.call_count == google.call_count == 1
    assert ("ratings_average" in ol.calls[0].request.url.params["fields"]) is enabled
    stored = row("SELECT catalog_rating FROM candidate_quality WHERE candidate_id=?", (cid,))["catalog_rating"]
    if enabled:
        assert json.loads(stored)["provider"] == provider
        assert json.loads(stored)["average"] == 4.8
        assert job["metadata"] == 1
        assert job["score_job_id"] is not None  # A rating alone schedules a rescore.
    else:
        assert stored is None
        assert job["metadata"] == 0
        assert job["score_job_id"] is None


@pytest.mark.parametrize("outcome", ["removed", "four_votes", "outage", "no_match", "other_id", "other_author", "off"])
def test_sparse_refresh_retires_only_confirmed_missing_ratings(outcome, monkeypatch, google_books_key):
    from afterword_engine.main import handle_job

    monkeypatch.setattr(settings, "community_ratings_enabled", True)
    initialize()
    provider_id = "/works/OL123W"
    prior = rating_snapshot(TITLE, AUTHOR, {
        "quality_score": 1, "catalog_title": TITLE, "catalog_author": AUTHOR,
        "provider": "openlibrary", "provider_id": provider_id, "work_id": provider_id,
        "rating_average": 4.8, "rating_count": 120,
    })
    assert prior
    with transaction() as con:
        con.execute("DELETE FROM candidates")
        cid = con.execute(
            "INSERT INTO candidates(title,author,description,release_date,genres,normalized_key) "
            "VALUES(?,?,?,'2020-01-01','[\"Fiction\"]','winter lens')", (TITLE, AUTHOR, "Existing")
        ).lastrowid
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',quality_score=1,"
            "provider='openlibrary',provider_id=?,work_id=?,openlibrary_work_id=?,catalog_rating=? "
            "WHERE candidate_id=?", (provider_id, provider_id, provider_id, prior, cid),
        )
    if outcome == "off":
        monkeypatch.setattr(settings, "community_ratings_enabled", False)
    doc = {
        "key": "/works/OL456W" if outcome == "other_id" else provider_id, "title": TITLE,
        "author_name": ["Different Person" if outcome == "other_author" else AUTHOR],
    }
    if outcome == "four_votes":
        doc.update(ratings_average=5.0, ratings_count=4)
    with respx.mock(assert_all_called=False) as router:
        ol = router.get(OPEN_LIBRARY_SEARCH).respond(
            503 if outcome == "outage" else 200, json={"docs": [] if outcome == "no_match" else [doc]},
        )
        google = router.get(GOOGLE_BOOKS_SEARCH).respond(200, json={"items": []})
        job = asyncio.run(handle_job("metadata"))
    assert ol.call_count == google.call_count == 1
    stored = row("SELECT catalog_rating FROM candidate_quality WHERE candidate_id=?", (cid,))["catalog_rating"]
    removed = outcome in {"removed", "four_votes"}
    assert stored == (None if removed else prior)
    assert job["metadata"] == int(removed)
    assert (job["score_job_id"] is not None) == removed


@pytest.mark.parametrize("clearing", [False, True])
@pytest.mark.parametrize("edit", ["title", "provider", "audit", "refresh", "rating", "status", "flags", "initial_flags"])
def test_refresh_does_not_store_rating_from_stale_lookup(edit, clearing, monkeypatch):
    from afterword_engine import ingestion
    from datetime import UTC, datetime

    initialize()
    with transaction() as con:
        con.execute("DELETE FROM candidates")
        cid = con.execute(
            "INSERT INTO candidates(title,author,description,release_date,genres,normalized_key) "
            "VALUES(?,?,?,'2020-01-01','[\"Fiction\"]','winter lens')", (TITLE, AUTHOR, "Existing")
        ).lastrowid
        con.execute("UPDATE candidate_quality SET quality_status='accepted',quality_score=1,"
                    "provider='openlibrary',provider_id='/works/OL123W',work_id='/works/OL123W',"
                    "openlibrary_work_id='/works/OL123W' WHERE candidate_id=?", (cid,))
        if edit == "initial_flags":
            con.execute("UPDATE candidate_quality SET flags_json='[\"identifier_mismatch\"]' WHERE candidate_id=?", (cid,))
    snapshot = rating_snapshot(TITLE, AUTHOR, {
        "quality_score": 1, "catalog_title": TITLE, "catalog_author": AUTHOR,
        "provider": "openlibrary", "provider_id": "/works/OL123W", "work_id": "/works/OL123W",
        "rating_average": 4.8, "rating_count": 120,
    })
    assert snapshot
    prior = snapshot if clearing else None
    with transaction() as con:
        con.execute("UPDATE candidate_quality SET catalog_rating=? WHERE candidate_id=?", (prior, cid))
    _, candidates, _ = ingestion._prepare_missing_candidate_metadata_inputs(datetime.now(UTC))
    with transaction() as con:
        changes = {
            "title": ("UPDATE candidates SET title='Changed' WHERE id=?", (cid,)),
            "provider": ("UPDATE candidate_quality SET provider_id='/works/OL456W' WHERE candidate_id=?", (cid,)),
            "audit": ("UPDATE candidate_quality SET audited_at='2026-01-01' WHERE candidate_id=?", (cid,)),
            "refresh": ("UPDATE candidate_quality SET metadata_checked_at='2026-01-01' WHERE candidate_id=?", (cid,)),
            "rating": ("UPDATE candidate_quality SET catalog_rating='{}' WHERE candidate_id=?", (cid,)),
            "status": ("UPDATE candidate_quality SET quality_status='pending' WHERE candidate_id=?", (cid,)),
            "flags": ("UPDATE candidate_quality SET flags_json='[\"identifier_mismatch\"]' WHERE candidate_id=?", (cid,)),
            "initial_flags": ("UPDATE candidate_quality SET flags_json=flags_json WHERE candidate_id=?", (cid,)),
        }
        con.execute(*changes[edit])
    assert not ingestion._persist_missing_candidate_metadata(
        candidates, [{**candidates[0], "_catalog_rating": None if clearing else snapshot}], datetime.now(UTC)
    )
    stored = row("SELECT catalog_rating FROM candidate_quality WHERE candidate_id=?", (cid,))["catalog_rating"]
    assert stored == ("{}" if edit == "rating" else prior)


@pytest.mark.parametrize("changed_title", [False, True])
def test_duplicate_audit_record_preserves_only_matching_rating(changed_title, monkeypatch):
    import httpx
    from afterword_engine import quality

    monkeypatch.setattr(settings, "community_ratings_enabled", True)
    async def open_library(title, author, client, *, isbn="", **kwargs):
        record = {
            "provider": "openlibrary", "provider_id": "/works/OL123W", "work_id": "/works/OL123W",
            "openlibrary_work_id": "/works/OL123W", "quality_score": 1, "title_match": 1,
            "author_match": 1, "catalog_title": TITLE if not (isbn and changed_title) else "Other Title",
            "catalog_author": AUTHOR, "identifier_evidence": "not_applicable", "genres": [],
            "metadata_provenance": {"source_payloads": []},
        }
        if isbn:
            record.update(rating_average=4.8, rating_count=120)
        else:
            record.update(description="A more complete synopsis", description_kind="synopsis")
        return record
    async def google(*args, **kwargs):
        return None
    monkeypatch.setattr(quality, "_open_library_match", open_library)
    monkeypatch.setattr(quality, "_google_books_match", google)
    async def run():
        async with httpx.AsyncClient() as client:
            return await quality.resolve_catalog_match(TITLE, AUTHOR, client=client, cache={}, isbn13="9780307474278")
    result = asyncio.run(run())
    assert result["description"] == "A more complete synopsis"
    assert bool(rating_snapshot(TITLE, AUTHOR, result)) is not changed_title


def test_sparse_refresh_batch_shares_existing_requests_for_mixed_candidates(monkeypatch, google_books_key):
    from afterword_engine.ingestion import enrich_book_metadata

    monkeypatch.setattr(settings, "community_ratings_enabled", True)
    initialize()
    item = {"title": TITLE, "author": AUTHOR, "description": "", "genres": []}
    with respx.mock(assert_all_called=False) as router:
        ol = router.get(OPEN_LIBRARY_SEARCH).respond(200, json={"docs": [{
            "key": "/works/OL123W", "title": TITLE, "author_name": [AUTHOR],
            "ratings_average": 4.8, "ratings_count": 120,
        }]})
        google = router.get(GOOGLE_BOOKS_SEARCH).respond(200, json={"items": []})
        enriched = asyncio.run(enrich_book_metadata(iter([
            item, {**item, "_rating_provider": "openlibrary", "_rating_provider_id": "/works/OL123W"},
        ])))
    assert ol.call_count == google.call_count == 1
    assert "_catalog_rating" not in enriched[0]
    assert json.loads(enriched[1]["_catalog_rating"])["count"] == 120


def test_batch_uses_verified_rating_even_when_another_edition_has_better_metadata(monkeypatch, google_books_key):
    from afterword_engine.ingestion import enrich_book_metadata

    monkeypatch.setattr(settings, "community_ratings_enabled", True)
    initialize()

    def item(provider, provider_id):
        return {
            "title": TITLE, "author": AUTHOR, "description": "", "genres": [],
            "_expected_provider": provider, "_expected_provider_id": provider_id,
            "_rating_provider": provider, "_rating_provider_id": provider_id,
        }

    cases = [
        item("openlibrary", "/works/OL123W"), item("openlibrary", "/works/OL456W"),
        item("google_books", "volume7"), item("google_books", "volume8"),
        item("google_books", "volume9"), item("google_books", "volume10"),
        item("google_books", "volume11"),
    ]
    with respx.mock(assert_all_called=False) as router:
        ol = router.get(OPEN_LIBRARY_SEARCH).respond(200, json={"docs": [
            {"key": "/works/OL123W", "title": TITLE, "author_name": [AUTHOR],
             "ratings_average": 4.8, "ratings_count": 120},
            {"key": "/works/OL456W", "title": TITLE, "author_name": [AUTHOR],
             "description": "A longer synopsis", "ratings_average": 4.1, "ratings_count": 220},
        ]})
        google = router.get(GOOGLE_BOOKS_SEARCH).respond(200, json={"items": [
            {"id": "volume7", "volumeInfo": {"title": TITLE, "authors": [AUTHOR],
                                             "averageRating": 3.2, "ratingsCount": 30}},
            {"id": "volume8", "volumeInfo": {"title": TITLE, "authors": [AUTHOR],
                                             "description": "The best available synopsis"}},
            {"id": "volume9", "volumeInfo": {"title": TITLE, "authors": ["Unrelated Person"],
                                             "averageRating": 4.7, "ratingsCount": 600}},
            {"id": "volume10", "volumeInfo": {"title": TITLE, "authors": [AUTHOR],
                                              "averageRating": 4.7, "ratingsCount": 3}},
            {"id": "volume11", "volumeInfo": {"title": TITLE, "authors": [AUTHOR],
                                              "averageRating": 4.7, "ratingsCount": "bad"}},
        ]})
        enriched = asyncio.run(enrich_book_metadata(cases))
    assert ol.call_count == google.call_count == 1
    assert len(enriched) == len(cases)
    for before, after, count in zip(cases[:3], enriched[:3], (120, 220, 30), strict=True):
        stored = json.loads(after["_catalog_rating"])
        assert stored["provider"] == before["_rating_provider"]
        assert stored["provider_id"] == before["_rating_provider_id"]
        assert stored["count"] == count
    assert "_catalog_rating" not in enriched[3]
    assert "_catalog_rating" not in enriched[4]
    assert enriched[5]["_catalog_rating"] is None
    assert "_catalog_rating" not in enriched[6]
    assert all("_matched_ratings" not in result for result in enriched)
