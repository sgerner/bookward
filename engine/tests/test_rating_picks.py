"""Local discovery is explicit, profile-scoped and subject to the usual catalog gates."""

import asyncio
import json

from fastapi import HTTPException
from fastapi.testclient import TestClient
import numpy as np
import pytest
import respx

from afterword_engine import main
from afterword_engine.book_reference import load_book_reference
from afterword_engine.config import settings
from afterword_engine.covers import GOOGLE_BOOKS_SEARCH, OPEN_LIBRARY_SEARCH
from afterword_engine.database import (
    add_content_warning_term, connect, initialize, mute_author, mute_genre, mute_series,
    row, rows, set_content_warning_mode, transaction,
)
from afterword_engine.decision_evidence import load_decision_evidence, verify_decision_evidence_replay
from afterword_engine.embeddings import LocalHashingEmbedder
from afterword_engine.identity import book_identity, derive_series_metadata, is_series_starter_volume
from afterword_engine.quality import APPLE_BOOKS_SEARCH, audit_candidates
from afterword_engine.rating_picks import PICK_LIMIT, preview_matcher, select_books, suggest_books
from afterword_engine.read_profile import prepare_read_profile
from afterword_engine.scoring import score_all
from afterword_engine.scoring_evidence import load_scoring_batch, verify_scoring_batch_replay
from afterword_engine.tenancy import profile_scope
from auth_helpers import authenticated_headers

PREVIEW = "/api/sources/ratings/preview"
IMPORT = "/api/sources/ratings"


@pytest.fixture()
def client():
    initialize(seed_demo=False)
    with transaction() as con:
        con.executemany(
            "INSERT INTO reads(title,author,rating,source) VALUES(?,?,?,'test')",
            [
                ("The Hobbit", "J.R.R. Tolkien", 5), ("Dune", "Frank Herbert", 5),
                ("The Hunger Games", "Suzanne Collins", 4.5), ("Emma", "Jane Austen", 1),
            ],
        )
    with TestClient(main.app, headers=authenticated_headers()) as instance:
        yield instance


def preview(client):
    response = client.post(PREVIEW)
    assert response.status_code == 200, response.text
    return response.json()["items"]


def test_shared_reference_keeps_profile_preferences_and_selection_separate():
    # Identical read IDs and books, with opposite ratings in the second profile.
    reads = [("Dune", "Frank Herbert"), ("Emma", "Jane Austen")]
    reader_a, reader_b = "a" * 32, "b" * 32
    for profile, ratings in ((reader_a, (5, 1)), (reader_b, (1, 5))):
        with profile_scope(profile):
            initialize(seed_demo=False)
            with transaction() as con:
                con.executemany(
                    "INSERT INTO reads(title,author,rating,source) VALUES(?,?,?,'test')",
                    [(*book, stars) for book, stars in zip(reads, ratings, strict=True)],
                )

    with profile_scope(reader_a):
        first = main.preview_rating_list()["items"]
        assert first
    with profile_scope(reader_b):
        second = main.preview_rating_list()["items"]
        assert second
        unavailable = {b["key"] for b in first} - {b["key"] for b in second}
        assert unavailable
        before = _counts()
        with pytest.raises(HTTPException) as exc:
            main.import_rating_list(main.RatingListIn(keys=[min(unavailable)]))
        assert exc.value.status_code == 409
        assert _counts() == before
    with profile_scope(reader_a):
        assert main.preview_rating_list()["items"] == first


def _counts():
    return {
        table: row(f"SELECT COUNT(*) AS n FROM {table}")["n"]
        for table in ("sources", "candidates", "jobs", "embeddings", "feedback")
    }


def test_preview_is_read_only_diverse_and_does_not_use_disliked_authors(client):
    before = _counts()
    items = preview(client)
    assert len(items) == PICK_LIMIT
    assert len({book["author"] for book in items}) == PICK_LIMIT
    assert len({book["key"] for book in items}) == PICK_LIMIT
    assert all(book["author"] != "Jane Austen" for book in items)
    assert not {book["title"] for book in items} & {"The Hobbit", "Dune", "The Hunger Games", "Emma"}
    for book in items:
        volume = derive_series_metadata(book["title"]).series_volume
        assert volume is None or is_series_starter_volume(volume)
        assert set(book) == {"key", "title", "author", "genres", "matched_content_warnings", "reason"}
    assert preview(client) == items
    assert _counts() == before


def test_named_preview_reasons_are_backed_by_a_link_and_respect_private_filters(client):
    ref = load_book_reference()
    items = preview(client)
    seed = ref.works[book_identity("Dune", "Frank Herbert")]
    linked = [p for p in items if "“Dune”" in p["reason"]]
    assert linked
    for pick in linked:
        target = ref.works[book_identity(pick["title"], pick["author"])]
        assert ref.strengths[seed, ref.links[seed] == target].item() > 0
    assert all("Emma" not in p["reason"] for p in items)
    assert any("by this author" in p["reason"] for p in items)
    assert any("tag with a favorite" in p["reason"] for p in items)
    mute_author("Frank Herbert")
    assert all("“Dune”" not in p["reason"] for p in preview(client))
    add_content_warning_term("Hunger Games")
    assert all("“The Hunger Games”" not in p["reason"] for p in preview(client))
    with transaction() as con:
        con.execute("UPDATE reads SET exclude_from_recommendations=1 WHERE title='The Hobbit'")
    assert all("“The Hobbit”" not in p["reason"] for p in preview(client))


def test_ineligible_titles_and_later_volumes_do_not_consume_an_author_slot():
    reference = load_book_reference()
    choices = np.full(len(reference.books), -np.inf)
    titles = (
        "The Great Dune Trilogy", "The Hitchhiker's Guide to the Galaxy: A Trilogy in Four Parts",
        "The Hunger Games Trilogy Boxset", "A Storm of Swords: Blood and Gold",
        "Equal Rites (Discworld, #3", "The Hunger Games (The Hunger Games, #1)",
    )
    for pos, title in enumerate(titles):
        idx = next(i for i, book in enumerate(reference.books) if book.title.startswith(title))
        choices[idx] = 10 - pos
    picks = select_books(reference, choices, eligible=lambda _: True, limit=4)
    assert [book["title"] for book in picks] == [titles[-1]]


def test_preview_excludes_bare_titles_and_long_subtitles_without_merging_different_books():
    reference = load_book_reference()
    edition = next(b for b in reference.books if b.title.startswith("Freakonomics:"))
    bare = {"title": "Freakonomics", "author": edition.author}
    full = {**bare, "title": edition.title}
    assert preview_matcher([bare])(full)
    assert preview_matcher([full])(bare)
    assert not preview_matcher([full])({**bare, "title": "Freakonomics: A New View of Risks"})
    assert not preview_matcher([bare])({**full, "author": "Another Writer"})
    assert not preview_matcher([bare])({**bare, "title": "Freakonomics: The Next Big Question (Book 2)"})
    assert not preview_matcher([bare])({**bare, "title": "Freakonomics: Economics Revisited"})
    assert not preview_matcher([{**full, "additional_authors": "Second Writer"}])(bare)


def test_shelves_excluded_and_unrated_reads_existing_candidates_and_mutes_all_apply(client):
    items = preview(client)
    with transaction() as con:
        for book, rating, excluded in [(items[0], 5, 1), (items[1], None, 0)]:
            con.execute(
                "INSERT INTO reads(title,author,rating,source,exclude_from_recommendations) VALUES(?,?,?,'test',?)",
                (book["title"] + " (Unabridged)", book["author"], rating, excluded),
            )
        for shelf, item in zip(("to-read", "currently-reading", "did-not-finish"), items[2:5], strict=True):
            con.execute(
                "INSERT INTO goodreads_shelf_items(shelf,source,title,author) VALUES(?,'goodreads_csv',?,?)",
                (shelf, item["title"], item["author"]),
            )
    imported = client.post("/api/sources/paste", json={"text": f"{items[5]['title']} by {items[5]['author']}"})
    assert imported.status_code == 200
    mute_author(items[6]["author"])
    series_book = next(b for b in items[7:] if derive_series_metadata(b["title"]).series_name)
    mute_series(derive_series_metadata(series_book["title"]).series_name, author=series_book["author"])
    fresh = preview(client)
    assert not {b["key"] for b in [*items[:7], series_book]} & {b["key"] for b in fresh}
    assert items[6]["author"] not in {b["author"] for b in fresh}
    genre = fresh[0]["genres"][0]
    mute_genre(genre)
    assert all(genre not in item["genres"] for item in preview(client))


def test_preview_rechecks_editions_across_reads_shelves_and_existing_candidates(client):
    ref = load_book_reference()
    editions = [
        (item["key"], book.isbn13) for item in preview(client)
        if (book := ref.books[ref.works[book_identity(item["title"], item["author"])]]).isbn13
    ]
    assert len(editions) >= 4
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,isbn,source) VALUES('Translated','Other Name',?,'test')",
            (editions[0][1],),
        )
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf,source,title,author,isbn) "
            "VALUES('to-read','goodreads_csv','Another Translation','Other Name',?)",
            (editions[1][1],),
        )
        for i in (2, 3):
            cursor = con.execute(
                "INSERT INTO candidates(title,author,normalized_key) VALUES(?,'Different Name',?)",
                (f"Different Title {i}", f"different-{i}"),
            )
            con.execute(
                "UPDATE candidate_quality SET isbn13=?,isbn_verified=?,quality_status='accepted',"
                "audit_version='candidate-quality-v6' WHERE candidate_id=?",
                (editions[i][1], int(i == 2), cursor.lastrowid),
            )
    fresh = {item["key"] for item in preview(client)}
    assert all(key not in fresh for key, _ in editions[:3])
    assert editions[3][0] in fresh
    assert client.post(IMPORT, json={"keys": [editions[0][0]]}).status_code == 409


def test_flags_and_hide_mode_apply_to_book_topics(client):
    book = preview(client)[0]
    term = book["genres"][0]
    add_content_warning_term(term)
    flagged = preview(client)[0]
    assert flagged["title"] == book["title"]
    assert term.casefold() in [w.casefold() for w in flagged["matched_content_warnings"]]
    assert flagged["key"] != book["key"]
    before = _counts()
    assert client.post(IMPORT, json={"keys": [book["key"]]}).status_code == 409
    assert _counts() == before
    set_content_warning_mode("hide")
    assert book["title"] not in {item["title"] for item in preview(client)}
    assert client.post(IMPORT, json={"keys": [flagged["key"]]}).status_code == 409
    assert _counts() == before


def test_title_only_warning_also_requires_review_and_respects_hide_mode(client):
    book = next(item for item in preview(client) if len(item["title"]) <= 40)
    add_content_warning_term(book["title"])
    flagged = next(item for item in preview(client) if item["title"] == book["title"])
    assert flagged["key"] != book["key"]
    assert flagged["matched_content_warnings"]
    assert client.post(IMPORT, json={"keys": [book["key"]]}).status_code == 409
    set_content_warning_mode("hide")
    assert book["title"] not in {item["title"] for item in preview(client)}


def test_reviewed_suggestion_requires_audit_and_replays_through_discover(client, monkeypatch):
    pick = next(item for item in preview(client) if "(" not in item["title"])
    response = client.post(IMPORT, json={"keys": [pick["key"]]})
    assert response.status_code == 200
    assert response.json()["imported"] == 1
    url = "/api/recommendations?status=recommended"
    assert client.get(url).json() == []
    # Only ordinary catalog verification runs after selection. Keep the
    # lookup offline and include a conflicting second population average.
    with respx.mock(assert_all_called=False) as router:
        router.get(OPEN_LIBRARY_SEARCH).respond(200, json={"docs": [{
            "key": "/works/OL207W", "title": pick["title"], "author_name": [pick["author"]],
            "description": "A verified synopsis.", "subject": pick["genres"],
            "ratings_average": 1, "ratings_count": 200,
        }]})
        router.get(GOOGLE_BOOKS_SEARCH).respond(200, json={"items": []})
        router.get(APPLE_BOOKS_SEARCH).respond(200, json={"results": []})
        asyncio.run(audit_candidates(only_pending=True))
    assert row("SELECT quality_status FROM candidate_quality")["quality_status"] == "accepted"
    assert asyncio.run(score_all(embedder=LocalHashingEmbedder())) == 1
    shown = client.get(url)
    assert shown.status_code == 200
    assert [item["title"] for item in shown.json()] == [pick["title"]]
    run_id = shown.headers["X-Bookward-Recommendation-Run"]
    with connect() as con:
        batch_id = con.execute("SELECT score_batch_id FROM candidates").fetchone()[0]
        batch = load_scoring_batch(con, batch_id)
        run = load_decision_evidence(con, run_id)
    active = batch["decision"]["candidate_inputs"][0]
    assert active["book_reference"]["match"] == "work"
    assert active["catalog_rating"]["average"] == 1
    assert not any("Open Library ratings" in text for text in shown.json()[0]["explanation"])
    assert run["decision"]["base_score_provenance"]["derivation_status"] == "complete"
    monkeypatch.setattr(settings, "community_ratings_enabled", False)
    assert verify_scoring_batch_replay(batch)["matches_archived"]
    assert verify_decision_evidence_replay(run)["matches_archived"]


def test_single_nonfiction_favorite_keeps_the_first_picks_on_topic():
    reference = load_book_reference()
    book = next(b for b in reference.books if b.title.startswith("The Black Swan:"))
    profile = prepare_read_profile([{"title": book.title, "author": book.author, "rating": 5}], [(0.0,)])
    picks = suggest_books(profile, reference, eligible=lambda item: item["title"] != book.title)
    assert len(picks) == PICK_LIMIT
    assert sum("nonfiction" in item["genres"] for item in picks[:6]) >= 5
    assert any("economics" in item["genres"] for item in picks[:6])


def test_selected_books_only_are_imported_once_and_still_require_quality_review(client):
    picks = preview(client)[:3]
    payload = {"keys": [p["key"] for p in picks], "name": "  From   my ratings  "}
    response = client.post(IMPORT, json=payload)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["imported"] == 3
    assert data["source"]["name"] == "From my ratings"
    assert data["source"]["lifecycle"] == "one_time"
    assert data["source"]["last_status"] == "ok:3"
    assert row("SELECT kind FROM jobs WHERE id=?", (data["job_id"],))["kind"] == "candidate_quality"
    added = rows(
        "SELECT c.title,c.author,c.status,c.genres,q.quality_status FROM candidates c "
        "JOIN candidate_quality q ON q.candidate_id=c.id WHERE c.source_id=? ORDER BY c.id", (data["id"],)
    )
    assert [r["title"] for r in added] == [b["title"] for b in picks]
    assert all(r["status"] == "new" and r["quality_status"] != "accepted" for r in added)
    assert all(json.loads(r["genres"]) for r in added)
    assert not set(payload["keys"]) & {p["key"] for p in preview(client)}
    before = _counts()
    assert client.post(IMPORT, json=payload).status_code == 409
    assert _counts() == before


def test_stale_or_forged_selections_are_rejected_as_a_unit(client, monkeypatch):
    picks = preview(client)
    keys = [p["key"] for p in picks[:2]]
    mute_author(picks[1]["author"])
    before = _counts()
    for invalid, status in [
        (keys, 409), ([keys[0], "f" * 20], 409), ([keys[0]] * 2, 409),
        ([], 422), (["bad"], 422), ([keys[0]] * (PICK_LIMIT + 1), 422),
    ]:
        assert client.post(IMPORT, json={"keys": invalid}).status_code == status
    monkeypatch.setattr(settings, "community_ratings_enabled", False)
    assert main.safe_settings(include_api_tokens=False)["community_ratings_enabled"] is False
    assert client.post(PREVIEW).status_code == 409
    assert client.post(IMPORT, json={"keys": [keys[0]]}).status_code == 409
    assert _counts() == before


def test_a_failed_queue_rolls_back_the_source_and_candidates(client, monkeypatch):
    item = preview(client)[0]
    before = _counts()

    def fail(*args, **kwargs):
        raise RuntimeError("queue unavailable")

    monkeypatch.setattr(main, "enqueue_followup_job", fail)
    with pytest.raises(RuntimeError, match="queue unavailable"):
        main.import_rating_list(main.RatingListIn(keys=[item["key"]]))
    assert _counts() == before


def test_no_unsupported_or_excluded_favorites_and_verified_subject_fallback(client):
    with transaction() as con:
        con.execute("UPDATE reads SET exclude_from_recommendations=1 WHERE rating>=4")
    assert preview(client) == []
    reference = load_book_reference()
    read = {"title": "A New Title", "author": "An Unseen Author", "rating": 4.5}
    profile = prepare_read_profile([read], [(0.0,)])
    assert suggest_books(profile, reference, eligible=lambda _: True) == []
    profile = prepare_read_profile([{**read, "catalog_subjects": ["mythology"]}], [(0.0,)])
    picks = suggest_books(profile, reference, eligible=lambda _: True)
    assert picks
    assert all("mythology" in item["genres"] for item in picks)
    assert len({book_identity(item["title"], item["author"]) for item in picks}) == len(picks)
