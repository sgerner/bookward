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
