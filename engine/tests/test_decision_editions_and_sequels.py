import asyncio
import json
from pathlib import Path
import zlib

import pytest
from fastapi.testclient import TestClient

from auth_helpers import authenticated_headers
from afterword_engine import profiles
from afterword_engine.config import settings
from afterword_engine.database import initialize, normalize_key, row, transaction
from afterword_engine.digest import _candidate_rows
from afterword_engine.identity import (
    WorkIdentityIndex,
    book_identity_match_index,
    book_row_identity_match_keys,
    book_rows_match_asymmetrically,
)
from afterword_engine.ingestion import (
    _select_read_work_identity_batch,
    purge_deleted_shelf_evidence,
)
from afterword_engine.llm_reranker import (
    _build_rerank_prompt_data,
    _resolve_active_discovery_decisions,
)
from afterword_engine.main import app, recommendation_list
from afterword_engine.quality import (
    QUALITY_VERSION,
    _dedupe_and_hide,
    active_decision_identity_index,
    recover_stale_hidden_candidates,
)
from afterword_engine.scoring import score_all


@pytest.fixture()
def database(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "decision-sequels.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    initialize(seed_demo=False)
    profiles.initialize_auth()
    with transaction() as con:
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM reads")
    return settings.db


def _insert_candidate(
    con,
    *,
    title: str,
    author: str,
    status: str = "recommended",
    score: float = 90.0,
    source_id: int | None = None,
    isbn13: str = "",
    isbn10: str = "",
    quality_status: str = "accepted",
    quality_score: float = 0.92,
    work_id: str = "",
    openlibrary_work_id: str = "",
    provider: str = "",
    provider_id: str = "",
    quality_isbn13: str | None = None,
    isbn_verified: int | None = None,
    audit_version: str | None = None,
    flags: list[str] | None = None,
) -> int:
    if source_id is None:
        source_id = int(
            con.execute("SELECT id FROM sources WHERE url='builtin://upcoming'").fetchone()[0]
        )
    cid = int(
        con.execute(
            "INSERT INTO candidates(title,author,score,status,isbn13,isbn10,normalized_key,source_id) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (
                title,
                author,
                score,
                status,
                isbn13,
                isbn10,
                f"{normalize_key(title, author)}:{status}:{score}:{isbn13}:{work_id}:{openlibrary_work_id}",
                source_id,
            ),
        ).lastrowid
    )
    resolved_q_isbn13 = isbn13 if quality_isbn13 is None else quality_isbn13
    resolved_verified = int(bool(isbn13 or isbn10)) if isbn_verified is None else int(isbn_verified)
    con.execute(
        "UPDATE candidate_quality SET quality_status=?,quality_score=?,work_id=?,"
        "openlibrary_work_id=?,provider=?,provider_id=?,isbn13=?,isbn10=?,isbn_verified=?,"
        "audit_version=COALESCE(?,audit_version),flags_json=? WHERE candidate_id=?",
        (
            quality_status,
            quality_score,
            work_id,
            openlibrary_work_id,
            provider,
            provider_id,
            resolved_q_isbn13,
            isbn10,
            resolved_verified,
            audit_version,
            json.dumps(flags or []),
            cid,
        ),
    )
    return cid


class _ConstantEmbedder:
    name = "test"
    model = "two-tier"

    def __init__(self):
        self.texts: list[str] = []

    async def embed(self, texts):
        self.texts.extend(texts)
        return [[1.0, 0.25] for _ in texts]


def test_two_tier_work_identity_index_blocks_prefix_to_prefix_while_matching_bare_to_subtitle():
    bare = {"title": "The Dark Tower", "author": "Stephen King"}
    gunslinger = {"title": "The Dark Tower: The Gunslinger", "author": "Stephen King"}
    gunslinger_audio = {
        "title": "The Dark Tower: The Gunslinger (Unabridged)",
        "author": "Stephen King",
    }
    drawing = {"title": "The Dark Tower: The Drawing of the Three", "author": "Stephen King"}
    waste_lands = {"title": "The Dark Tower: The Waste Lands", "author": "Stephen King"}

    # Bare title matches subtitled edition in both directions.
    assert book_rows_match_asymmetrically(bare, gunslinger)
    assert book_rows_match_asymmetrically(gunslinger, bare)
    assert book_row_identity_match_keys(bare) & book_identity_match_index([gunslinger])
    assert book_row_identity_match_keys(gunslinger) & book_identity_match_index([bare])

    # Format variants of the same installment match on exact keys.
    assert book_rows_match_asymmetrically(gunslinger, gunslinger_audio)
    assert book_row_identity_match_keys(gunslinger_audio) & book_identity_match_index([gunslinger])

    # Distinct sequels sharing the prefix never collide against each other.
    sequel_index = WorkIdentityIndex.from_items([gunslinger])
    assert not sequel_index.matches(drawing)
    assert not sequel_index.matches(waste_lands)
    assert not (book_row_identity_match_keys(drawing) & book_identity_match_index([gunslinger]))
    assert not (book_row_identity_match_keys(waste_lands) & book_identity_match_index([drawing]))


def test_passing_or_deferring_edition_suppresses_alternate_editions_and_undo_or_restore_returns_them(
    database,
):
    headers = authenticated_headers()
    client = TestClient(app, headers=headers)

    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,rating,source) VALUES(?,?,5,'manual')",
            ("Anchor Science Fiction", "Anchor Author"),
        )
        # Work 1: passed via subtitle variant + un-scored 'new' edition.
        pass_primary_id = _insert_candidate(
            con,
            title="Station Eleven",
            author="Emily St. John Mandel",
            score=95.0,
        )
        pass_alt_rec_id = _insert_candidate(
            con,
            title="Station Eleven: A Novel",
            author="Emily St. John Mandel",
            score=91.0,
        )
        pass_alt_new_id = _insert_candidate(
            con,
            title="Station Eleven (Unabridged)",
            author="Emily St. John Mandel",
            status="new",
            score=0.0,
        )

        # Work 2: deferred via shared Open Library work ID with distinct catalog title.
        defer_primary_id = _insert_candidate(
            con,
            title="Northern Lights",
            author="Philip Pullman",
            score=94.0,
            work_id="/works/OL999888W",
            provider="openlibrary",
        )
        defer_alt_rec_id = _insert_candidate(
            con,
            title="The Golden Compass",
            author="Philip Pullman",
            score=89.0,
            work_id="/works/OL999888W",
            provider="openlibrary",
        )
        defer_alt_new_id = _insert_candidate(
            con,
            title="The Golden Compass (Deluxe Edition)",
            author="Philip Pullman",
            status="new",
            score=0.0,
            work_id="/works/OL999888W",
            provider="openlibrary",
        )

        # Unrelated control candidate.
        control_id = _insert_candidate(
            con,
            title="Piranesi",
            author="Susanna Clarke",
            score=85.0,
        )

        # Seed a digest delivery containing the alternate editions + control.
        con.execute(
            "INSERT INTO notification_deliveries(period_key,channel,status,recipient,candidate_ids) "
            "VALUES('2026-W48','email','sent','reader@example.com',?)",
            (json.dumps([pass_alt_rec_id, defer_alt_rec_id, control_id]),),
        )

    pass_resp = client.post(
        f"/api/recommendations/{pass_primary_id}/feedback",
        json={"action": "reject"},
    )
    assert pass_resp.status_code == 200
    pass_decision_id = pass_resp.json()["decision_id"]

    defer_resp = client.post(
        f"/api/recommendations/{defer_primary_id}/feedback",
        json={"action": "maybe_later", "defer_until": "2199-01-01"},
    )
    assert defer_resp.status_code == 200

    # Discover, Overview, weekly digest selection, and Digest Review all suppress alternate editions.
    discover_ids = {item["id"] for item in client.get("/api/recommendations").json()}
    assert discover_ids == {control_id}

    overview = client.get("/api/overview").json()
    assert {item["id"] for item in overview["recommendations"]} == {control_id}
    assert {item["id"] for item in overview["decisions"]} == {pass_primary_id, defer_primary_id}

    digest_ids = {
        item["id"]
        for item in _candidate_rows({"minimum_score": 0, "maximum_books": 20, "only_new": False})
    }
    assert digest_ids == {control_id}

    review = client.get("/api/digest/review?period=2026-W48").json()
    assert [item["id"] for item in review["items"]] == [control_id]

    # score_all refreshes maybe_later score in place without promoting 'new' alternate editions.
    embedder = _ConstantEmbedder()
    asyncio.run(score_all(embedder=embedder))
    assert row("SELECT status FROM candidates WHERE id=?", (pass_alt_new_id,))["status"] == "new"
    assert row("SELECT status FROM candidates WHERE id=?", (defer_alt_new_id,))["status"] == "new"
    assert (
        row("SELECT status FROM candidates WHERE id=?", (defer_primary_id,))["status"]
        == "maybe_later"
    )

    # _dedupe_and_hide must NOT mark the active alternate edition of passed/deferred works quality_status='rejected'.
    with transaction() as con:
        _dedupe_and_hide(con)
    assert (
        row("SELECT quality_status FROM candidate_quality WHERE candidate_id=?", (pass_alt_rec_id,))[
            "quality_status"
        ]
        == "accepted"
    )
    assert (
        row(
            "SELECT quality_status FROM candidate_quality WHERE candidate_id=?",
            (defer_alt_rec_id,),
        )["quality_status"]
        == "accepted"
    )

    # Undoing the pass immediately restores Station Eleven to Discover, digests, and Digest Review.
    undo_resp = client.post(
        f"/api/recommendations/{pass_primary_id}/undo",
        json={"decision_id": pass_decision_id},
    )
    assert undo_resp.status_code == 200

    discover_after_undo = {item["id"] for item in client.get("/api/recommendations").json()}
    assert pass_primary_id in discover_after_undo
    assert defer_alt_rec_id not in discover_after_undo

    # _ConstantEmbedder gives all refreshed recommended editions equal scores, so
    # digest_review's tracked_recommendations orders tied picks by candidate id DESC.
    review_after_undo = client.get("/api/digest/review?period=2026-W48").json()
    assert [item["id"] for item in review_after_undo["items"]] == [pass_alt_rec_id, control_id]

    # Restoring the deferred book immediately lifts suppression for Northern Lights / Golden Compass.
    restore_resp = client.post(
        f"/api/recommendations/{defer_primary_id}/feedback",
        json={"action": "restore"},
    )
    assert restore_resp.status_code == 200

    discover_after_restore = {item["id"] for item in client.get("/api/recommendations").json()}
    assert len(discover_after_restore & {defer_primary_id, defer_alt_rec_id}) == 1

    digest_after_restore = {
        item["id"]
        for item in _candidate_rows({"minimum_score": 0, "maximum_books": 20, "only_new": False})
    }
    assert pass_primary_id in digest_after_restore
    assert len(digest_after_restore & {defer_primary_id, defer_alt_rec_id}) == 1

    review_after_restore = client.get("/api/digest/review?period=2026-W48").json()
    assert [item["id"] for item in review_after_restore["items"]] == [
        pass_alt_rec_id,
        defer_alt_rec_id,
        control_id,
    ]


def test_malformed_quarantined_foreign_and_derivative_decisions_do_not_suppress_valid_editions(
    database,
):
    headers = authenticated_headers()
    client = TestClient(app, headers=headers)

    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,rating,source) VALUES(?,?,5,'manual')",
            ("Hyperion", "Dan Simmons"),
        )
        valid_dune_id = _insert_candidate(
            con,
            title="Dune",
            author="Frank Herbert",
            score=96.0,
            isbn13="9780441172719",
            work_id="/works/OL893415W",
            provider="openlibrary",
        )
        valid_new_dune_id = _insert_candidate(
            con,
            title="Dune: Deluxe Edition",
            author="Frank Herbert",
            status="new",
            score=0.0,
            work_id="/works/OL893415W",
            provider="openlibrary",
        )

        # Foreign title marker edition (rejected with feedback)
        spanish_id = _insert_candidate(
            con,
            title="Dune (Spanish Edition)",
            author="Frank Herbert",
            status="rejected",
            work_id="/works/OL893415W",
            provider="openlibrary",
        )
        # Non-Latin script edition (maybe_later)
        _insert_candidate(
            con,
            title="Дюна",
            author="Frank Herbert",
            status="maybe_later",
            work_id="/works/OL893415W",
            provider="openlibrary",
        )
        # Quarantined foreign-language edition (rejected with feedback)
        quarantined_foreign_id = _insert_candidate(
            con,
            title="Duna",
            author="Frank Herbert",
            status="rejected",
            quality_status="quarantine",
            work_id="/works/OL893415W",
            provider="openlibrary",
            flags=["catalog_unmatched", "catalog_foreign_language"],
        )
        # Derivative summary / box set editions (maybe_later / rejected)
        _insert_candidate(
            con,
            title="Summary of Dune",
            author="Frank Herbert",
            status="maybe_later",
        )
        box_set_id = _insert_candidate(
            con,
            title="Dune Boxed Set Books 1-3",
            author="Frank Herbert",
            status="rejected",
        )
        # Malformed unknown-author row sharing ISBN (rejected with feedback)
        malformed_id = _insert_candidate(
            con,
            title="Dune",
            author="Unknown author",
            status="rejected",
            isbn13="9780441172719",
            quality_status="accepted",
        )
        for cid in (spanish_id, quarantined_foreign_id, box_set_id, malformed_id):
            con.execute(
                "INSERT INTO feedback(candidate_id,action,previous_status) VALUES(?,?,?)",
                (cid, "reject", "recommended"),
            )

    decision_index = active_decision_identity_index()
    assert not decision_index.matches(
        {
            "title": "Dune",
            "author": "Frank Herbert",
            "isbn13": "9780441172719",
            "quality_work_id": "/works/OL893415W",
            "quality_provider": "openlibrary",
        }
    )

    visible_ids = {item["id"] for item in client.get("/api/recommendations").json()}
    assert valid_dune_id in visible_ids

    digest_ids = {
        item["id"]
        for item in _candidate_rows({"minimum_score": 0, "maximum_books": 20, "only_new": False})
    }
    assert valid_dune_id in digest_ids

    asyncio.run(score_all(embedder=_ConstantEmbedder()))
    assert (
        row("SELECT status FROM candidates WHERE id=?", (valid_new_dune_id,))["status"]
        == "recommended"
    )


def test_unread_sequels_coexist_across_serving_digest_review_shortlist_and_secondary_callers(
    database,
):
    headers = authenticated_headers()
    client = TestClient(app, headers=headers)

    with transaction() as con:
        gunslinger_id = _insert_candidate(
            con,
            title="The Dark Tower: The Gunslinger",
            author="Stephen King",
            score=96.0,
            work_id="/works/OL10001W",
            provider="openlibrary",
        )
        drawing_id = _insert_candidate(
            con,
            title="The Dark Tower: The Drawing of the Three",
            author="Stephen King",
            score=94.0,
            work_id="/works/OL10002W",
            provider="openlibrary",
        )
        waste_lands_id = _insert_candidate(
            con,
            title="The Dark Tower: The Waste Lands",
            author="Stephen King",
            score=92.0,
            work_id="/works/OL10003W",
            provider="openlibrary",
        )
        con.execute(
            "INSERT INTO notification_deliveries(period_key,channel,status,recipient,candidate_ids) "
            "VALUES('2026-W49','email','sent','reader@example.com',?)",
            (json.dumps([gunslinger_id, drawing_id, waste_lands_id]),),
        )

    # All three unread sequels coexist in Discover, weekly digests, and Digest Review.
    assert [item["id"] for item in recommendation_list(status="recommended", limit=None)] == [
        gunslinger_id,
        drawing_id,
        waste_lands_id,
    ]
    assert [
        item["id"]
        for item in _candidate_rows({"minimum_score": 0, "maximum_books": 20, "only_new": False})
    ] == [gunslinger_id, drawing_id, waste_lands_id]
    assert [
        item["id"] for item in client.get("/api/digest/review?period=2026-W49").json()["items"]
    ] == [gunslinger_id, drawing_id, waste_lands_id]

    # Shortlisting Book 1 suppresses Book 1 editions while keeping Books 2 and 3 visible.
    assert (
        client.post(
            f"/api/recommendations/{gunslinger_id}/feedback",
            json={"action": "save"},
        ).status_code
        == 200
    )
    with transaction() as con:
        gunslinger_dup_id = _insert_candidate(
            con,
            title="The Dark Tower: The Gunslinger (Unabridged)",
            author="Stephen King",
            score=99.0,
        )
    assert [item["id"] for item in recommendation_list(status="recommended", limit=None)] == [
        drawing_id,
        waste_lands_id,
    ]
    assert gunslinger_dup_id not in {
        item["id"]
        for item in _candidate_rows({"minimum_score": 0, "maximum_books": 20, "only_new": False})
    }
    assert [
        item["id"] for item in client.get("/api/digest/review?period=2026-W49").json()["items"]
    ] == [drawing_id, waste_lands_id]

    # LLM reranker keeps rated sequel reads and sequel decisions separate.
    decisions = _resolve_active_discovery_decisions(
        [
            {
                "id": 1,
                "candidate_id": 101,
                "event_type": "save",
                "title": "The Dark Tower: The Gunslinger",
                "author": "Stephen King",
                "occurred_at": "2026-05-01T00:00:00Z",
            },
            {
                "id": 2,
                "candidate_id": 102,
                "event_type": "reject",
                "title": "The Dark Tower: The Drawing of the Three",
                "author": "Stephen King",
                "occurred_at": "2026-05-02T00:00:00Z",
            },
        ]
    )
    assert len(decisions) == 2

    _messages, prompt_payload, _count = _build_rerank_prompt_data(
        reads=[
            {
                "id": 1,
                "title": "The Lord of the Rings: The Fellowship of the Ring",
                "author": "J. R. R. Tolkien",
                "rating": 5.0,
                "read_at": "2026-04-01",
            },
            {
                "id": 2,
                "title": "The Lord of the Rings: The Two Towers",
                "author": "J. R. R. Tolkien",
                "rating": 5.0,
                "read_at": "2026-04-02",
            },
        ],
        candidates=[
            {
                "id": 300,
                "title": "The Silmarillion",
                "author": "J. R. R. Tolkien",
                "score": 90.0,
            }
        ],
        interaction_events=[
            {
                "id": 10,
                "candidate_id": 101,
                "event_type": "save",
                "title": "The Dark Tower: The Gunslinger",
                "author": "Stephen King",
                "occurred_at": "2026-05-01T00:00:00Z",
            },
            {
                "id": 11,
                "candidate_id": 102,
                "event_type": "reject",
                "title": "The Dark Tower: The Drawing of the Three",
                "author": "Stephen King",
                "occurred_at": "2026-05-02T00:00:00Z",
            },
            {
                "id": 12,
                "candidate_id": 103,
                "event_type": "read",
                "value": 5.0,
                "title": "The Lord of the Rings: The Return of the King",
                "author": "J. R. R. Tolkien",
                "occurred_at": "2026-05-03T00:00:00Z",
            },
        ],
    )
    prompt_user_json = json.loads(_messages[1]["content"])
    assert len(prompt_user_json["rated_reads_liked"]) == 3
    assert len(prompt_user_json["recent_discovery_saved_books"]) == 1
    assert len(prompt_user_json["recent_discovery_rejected_books"]) == 1

    # Ingestion read work-ID batch selection does not treat an unread sequel candidate as already matching Book 1.
    with transaction() as con:
        con.execute("UPDATE candidates SET status='new' WHERE id=?", (drawing_id,))
        con.execute(
            "INSERT INTO reads(title,author,isbn,source) VALUES(?,?,?,?)",
            (
                "The Dark Tower: The Gunslinger",
                "Stephen King",
                "9780452284692",
                "goodreads_csv",
            ),
        )
    batch, _eligible = _select_read_work_identity_batch(limit=10)
    assert any(item["title"] == "The Dark Tower: The Gunslinger" for _prio, item in batch)

    # Evidence cleanup for a deleted shelf sequel does not purge scoring batches for Book 1.
    with transaction() as con:
        batch_keep = "batch_keep_book1"
        batch_purge = "batch_purge_book2"
        for bid, cid, title in (
            (batch_keep, gunslinger_id, "The Dark Tower: The Gunslinger"),
            (batch_purge, drawing_id, "The Dark Tower: The Drawing of the Three"),
        ):
            payload = zlib.compress(
                json.dumps(
                    {
                        "schema_version": 2,
                        "candidate_inputs": [
                            {"id": cid, "title": title, "author": "Stephen King"}
                        ],
                        "candidate_outputs": [{"candidate_id": cid, "on_goodreads_to_read": True}],
                    }
                ).encode()
            )
            con.execute(
                "INSERT INTO scoring_batches(id,schema_version,capture_status,captured_at,"
                "payload_encoding,payload,payload_sha256,payload_bytes) "
                "VALUES(?,2,'complete','2026-05-01T00:00:00Z','zlib-json',?,'sha256-test',?)",
                (bid, payload, len(payload)),
            )
        # Reads contains Book 1 ("The Gunslinger"); previous shelf had Book 2 ("The Drawing of the Three").
        purge_deleted_shelf_evidence(
            con,
            [
                {
                    "shelf": "to-read",
                    "title": "The Dark Tower: The Drawing of the Three",
                    "author": "Stephen King",
                    "isbn": None,
                    "openlibrary_work_id": None,
                }
            ],
        )
        remaining_batches = {
            r["id"] for r in con.execute("SELECT id FROM scoring_batches").fetchall()
        }
    assert batch_keep in remaining_batches
    assert batch_purge not in remaining_batches


def test_score_all_applies_shelf_hiding_and_boost_to_matching_work_not_sequels_and_recovers_stale_hidden(
    database,
):
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,rating,source) VALUES(?,?,5,'manual')",
            ("Anchor Fantasy", "Anchor Writer"),
        )
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf,source,title,author) VALUES"
            "('currently-reading','goodreads_rss','The Dark Tower: The Gunslinger','Stephen King'),"
            "('to-read','goodreads_rss','The Lord of the Rings: The Fellowship of the Ring','J. R. R. Tolkien')"
        )
        gunslinger_id = _insert_candidate(
            con,
            title="The Dark Tower: The Gunslinger (Unabridged)",
            author="Stephen King",
            status="new",
            score=0.0,
        )
        bare_dark_tower_id = _insert_candidate(
            con,
            title="The Dark Tower",
            author="Stephen King",
            status="new",
            score=0.0,
        )
        drawing_stale_hidden_id = _insert_candidate(
            con,
            title="The Dark Tower: The Drawing of the Three",
            author="Stephen King",
            status="hidden",
            score=0.0,
        )
        rejected_hidden_id = _insert_candidate(
            con,
            title="The Dark Tower: The Waste Lands",
            author="Stephen King",
            status="hidden",
            score=0.0,
        )
        con.execute(
            "INSERT INTO feedback(candidate_id,action,previous_status) VALUES(?,?,?)",
            (rejected_hidden_id, "reject", "recommended"),
        )
        fellowship_id = _insert_candidate(
            con,
            title="The Lord of the Rings: The Fellowship of the Ring",
            author="J. R. R. Tolkien",
            status="new",
            score=0.0,
        )
        two_towers_id = _insert_candidate(
            con,
            title="The Lord of the Rings: The Two Towers",
            author="J. R. R. Tolkien",
            status="new",
            score=0.0,
        )

    asyncio.run(score_all(embedder=_ConstantEmbedder()))

    assert row("SELECT status FROM candidates WHERE id=?", (gunslinger_id,))["status"] == "hidden"
    assert (
        row("SELECT status FROM candidates WHERE id=?", (bare_dark_tower_id,))["status"]
        == "hidden"
    )
    # Previously prefix-hidden sequel recovers to 'recommended' while active-reject hidden stays 'hidden'.
    assert (
        row("SELECT status FROM candidates WHERE id=?", (drawing_stale_hidden_id,))["status"]
        == "recommended"
    )
    assert (
        row("SELECT status FROM candidates WHERE id=?", (rejected_hidden_id,))["status"]
        == "hidden"
    )

    fellowship = row("SELECT status,score,explanation FROM candidates WHERE id=?", (fellowship_id,))
    two_towers = row("SELECT status,score,explanation FROM candidates WHERE id=?", (two_towers_id,))
    assert fellowship["status"] == "recommended"
    assert two_towers["status"] == "recommended"
    assert "On your Goodreads to-read shelf" in json.loads(fellowship["explanation"])
    assert "On your Goodreads to-read shelf" not in json.loads(two_towers["explanation"])
    assert float(fellowship["score"]) == pytest.approx(
        min(100.0, float(two_towers["score"]) + 10.0), abs=0.2
    )


def test_dedupe_and_hide_preserves_distinct_sequels_and_recovers_previously_rejected_sequels(
    database,
):
    with transaction() as con:
        saved_book1_id = _insert_candidate(
            con,
            title="The Lord of the Rings: The Fellowship of the Ring",
            author="J. R. R. Tolkien",
            status="saved",
            score=88.0,
        )
        book1_dup_id = _insert_candidate(
            con,
            title="The Lord of the Rings: The Fellowship of the Ring (Deluxe Edition)",
            author="J. R. R. Tolkien",
            status="recommended",
            score=91.0,
        )
        # Previously falsely rejected via shortlisted_overlap (scored > 0 -> recovers to 'recommended')
        book2_prev_shortlisted_id = _insert_candidate(
            con,
            title="The Lord of the Rings: The Two Towers",
            author="J. R. R. Tolkien",
            status="rejected",
            score=93.0,
            quality_status="rejected",
            flags=["shortlisted_overlap"],
        )
        # Previously falsely rejected via duplicate_identity (score == 0 -> recovers to 'new')
        book3_prev_dup_id = _insert_candidate(
            con,
            title="The Lord of the Rings: The Return of the King",
            author="J. R. R. Tolkien",
            status="rejected",
            score=0.0,
            quality_status="rejected",
            flags=["duplicate_identity"],
        )
        # User-rejected row must NEVER be recovered even if flags_json had duplicate_identity.
        user_rejected_id = _insert_candidate(
            con,
            title="The Silmarillion",
            author="J. R. R. Tolkien",
            status="rejected",
            score=90.0,
            quality_status="rejected",
            flags=["duplicate_identity"],
        )
        con.execute(
            "INSERT INTO feedback(candidate_id,action,previous_status) VALUES(?,?,?)",
            (user_rejected_id, "reject", "recommended"),
        )

        changed = _dedupe_and_hide(con)
        # 1 newly hidden (book1_dup_id) + 2 recovered sequels = 3 changes
        assert changed == 3
        # Second call is strictly idempotent.
        assert _dedupe_and_hide(con) == 0

    assert row("SELECT status FROM candidates WHERE id=?", (saved_book1_id,))["status"] == "saved"
    assert row("SELECT status FROM candidates WHERE id=?", (book1_dup_id,))["status"] == "hidden"
    assert row(
        "SELECT quality_status,flags_json FROM candidate_quality WHERE candidate_id=?",
        (book1_dup_id,),
    ) == {"quality_status": "accepted", "flags_json": '["shortlisted_overlap"]'}
    assert (
        row("SELECT status FROM candidates WHERE id=?", (book2_prev_shortlisted_id,))["status"]
        == "recommended"
    )
    assert row("SELECT quality_status,flags_json FROM candidate_quality WHERE candidate_id=?", (book2_prev_shortlisted_id,)) == {
        "quality_status": "accepted",
        "flags_json": "[]",
    }
    assert (
        row("SELECT status FROM candidates WHERE id=?", (book3_prev_dup_id,))["status"]
        == "new"
    )
    assert row("SELECT quality_status,flags_json FROM candidate_quality WHERE candidate_id=?", (book3_prev_dup_id,)) == {
        "quality_status": "accepted",
        "flags_json": "[]",
    }
    assert (
        row("SELECT status FROM candidates WHERE id=?", (user_rejected_id,))["status"]
        == "rejected"
    )


def test_fixture_connection_compatibility_and_preupgrade_duplicate_restore_supersedes(
    database,
):
    from scripts.audit_production_pipeline import _fixture_connection, _score_eligible_candidates

    snapshot = {
        "sources": [{"id": 1, "name": "Feed", "kind": "rss", "enabled": 1, "weight": 1.0}],
        "candidates": [
            {
                "id": 10,
                "title": "Project Hail Mary",
                "author": "Andy Weir",
                "source_id": 1,
                "status": "rejected",
                "score": 92.0,
            },
            {
                "id": 11,
                "title": "Project Hail Mary: A Novel",
                "author": "Andy Weir",
                "source_id": 1,
                "status": "recommended",
                "score": 88.0,
            },
            {
                "id": 12,
                "title": "The Dark Tower: The Gunslinger",
                "author": "Stephen King",
                "source_id": 1,
                "status": "recommended",
                "score": 91.0,
            },
            {
                "id": 13,
                "title": "The Dark Tower: The Drawing of the Three",
                "author": "Stephen King",
                "source_id": 1,
                "status": "recommended",
                "score": 89.0,
            },
        ],
        "candidate_quality": [
            {"candidate_id": 10, "quality_status": "accepted", "quality_score": 0.95},
            {"candidate_id": 11, "quality_status": "accepted", "quality_score": 0.90},
            {"candidate_id": 12, "quality_status": "accepted", "quality_score": 0.93},
            {"candidate_id": 13, "quality_status": "accepted", "quality_score": 0.93},
        ],
        "reads": [],
        "feedback": [
            {
                "id": 1,
                "candidate_id": 10,
                "action": "reject",
                "previous_status": "recommended",
                "undone_at": None,
            }
        ],
        "recommendation_events": [],
        "embeddings": [],
        "settings": {},
    }
    fixture_con = _fixture_connection(snapshot)
    try:
        visible = recommendation_list(fixture_con, status="recommended", limit=None)
        assert [item["id"] for item in visible] == [12, 13]
        eligible = _score_eligible_candidates(fixture_con)
        assert {item["id"] for item in eligible} == {12, 13}
    finally:
        fixture_con.close()

    # Pre-upgrade DB where two editions of the same work were both passed; restoring one lifts suppression.
    headers = authenticated_headers()
    client = TestClient(app, headers=headers)
    with transaction() as con:
        older_pass_id = _insert_candidate(
            con,
            title="Children of Time",
            author="Adrian Tchaikovsky",
            status="rejected",
            score=87.0,
        )
        newer_pass_id = _insert_candidate(
            con,
            title="Children of Time: A Novel",
            author="Adrian Tchaikovsky",
            status="rejected",
            score=91.0,
        )
        con.execute(
            "INSERT INTO feedback(candidate_id,action,previous_status) VALUES(?,?,?)",
            (older_pass_id, "reject", "recommended"),
        )
        con.execute(
            "INSERT INTO feedback(candidate_id,action,previous_status) VALUES(?,?,?)",
            (newer_pass_id, "reject", "recommended"),
        )
    assert (
        client.post(
            f"/api/recommendations/{newer_pass_id}/feedback",
            json={"action": "restore"},
        ).status_code
        == 200
    )
    assert [item["id"] for item in client.get("/api/recommendations").json()] == [newer_pass_id]


def test_decoupled_openlibrary_work_id_and_unverified_v6_isbns_in_decisions_and_shelf_recovery(
    database,
):
    headers = authenticated_headers()
    client = TestClient(app, headers=headers)
    box_set_isbn = "9780345538376"

    with transaction() as con:
        # Google Books primary match (work_id='') with decoupled Open Library work ID.
        gb_passed_id = _insert_candidate(
            con,
            title="Les Dépossédés",
            author="Ursula K. Le Guin",
            score=95.0,
            provider="google_books",
            provider_id="gb-dispossessed",
            work_id="",
            openlibrary_work_id="/works/OL59863W",
            audit_version=QUALITY_VERSION,
        )
        ol_alt_edition_id = _insert_candidate(
            con,
            title="The Dispossessed",
            author="Ursula K. Le Guin",
            score=91.0,
            provider="openlibrary",
            provider_id="/works/OL59863W",
            work_id="/works/OL59863W",
            openlibrary_work_id="/works/OL59863W",
            audit_version=QUALITY_VERSION,
        )
        # Deferred v6 title-search candidate carrying an unverified box-set ISBN in candidate_quality.
        deferred_book1_id = _insert_candidate(
            con,
            title="A Game of Thrones",
            author="George R. R. Martin",
            score=93.0,
            provider="openlibrary",
            provider_id="/works/OL257943W",
            work_id="/works/OL257943W",
            openlibrary_work_id="/works/OL257943W",
            quality_isbn13=box_set_isbn,
            isbn_verified=0,
            audit_version=QUALITY_VERSION,
        )
        sequel_with_boxset_isbn_id = _insert_candidate(
            con,
            title="A Clash of Kings",
            author="George R. R. Martin",
            score=90.0,
            isbn13=box_set_isbn,
            provider="openlibrary",
            provider_id="/works/OL257942W",
            work_id="/works/OL257942W",
            openlibrary_work_id="/works/OL257942W",
            isbn_verified=1,
            audit_version=QUALITY_VERSION,
        )
        # Shelf currently-reading recovery respects decoupled openlibrary_work_id and v6 isbn_verified=0.
        shelf_box_set_isbn = "9780553588484"
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf,source,title,author,isbn,openlibrary_work_id) VALUES"
            "('currently-reading','goodreads_rss','Left Hand','U. K. Le Guin',?,'/works/OL59864W')",
            (shelf_box_set_isbn,),
        )
        hidden_matching_decoupled_work_id = _insert_candidate(
            con,
            title="The Left Hand of Darkness",
            author="Ursula K. Le Guin",
            status="hidden",
            score=0.0,
            provider="google_books",
            provider_id="gb-lhod",
            work_id="",
            openlibrary_work_id="/works/OL59864W",
            audit_version=QUALITY_VERSION,
        )
        hidden_unverified_v6_isbn_sequel_id = _insert_candidate(
            con,
            title="A Storm of Swords",
            author="George R. R. Martin",
            status="hidden",
            score=0.0,
            provider="openlibrary",
            provider_id="/works/OL257958W",
            work_id="/works/OL257958W",
            openlibrary_work_id="/works/OL257958W",
            quality_isbn13=shelf_box_set_isbn,
            isbn_verified=0,
            audit_version=QUALITY_VERSION,
        )

    assert (
        client.post(
            f"/api/recommendations/{gb_passed_id}/feedback",
            json={"action": "reject"},
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/recommendations/{deferred_book1_id}/feedback",
            json={"action": "maybe_later", "defer_until": "2199-01-01"},
        ).status_code
        == 200
    )

    visible_ids = {item["id"] for item in client.get("/api/recommendations").json()}
    assert ol_alt_edition_id not in visible_ids
    assert sequel_with_boxset_isbn_id in visible_ids

    with transaction() as con:
        recovered_count = recover_stale_hidden_candidates(con)
    assert recovered_count == 1
    assert (
        row("SELECT status FROM candidates WHERE id=?", (hidden_matching_decoupled_work_id,))[
            "status"
        ]
        == "hidden"
    )
    assert (
        row("SELECT status FROM candidates WHERE id=?", (hidden_unverified_v6_isbn_sequel_id,))[
            "status"
        ]
        == "new"
    )


def test_passed_subtitled_series_installment_suppresses_editions_while_keeping_sequels_distinct_and_reusing_indexes(
    database,
):
    from afterword_engine import main as main_module

    headers = authenticated_headers()
    client = TestClient(app, headers=headers)

    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,rating,source) VALUES(?,?,5,'manual')",
            ("The Stand", "Stephen King"),
        )
        # _recommendation_identity_context keeps its 2-tuple (ReadIdentityIndex, WorkIdentityIndex)
        # structure and reuses the cached ReadIdentityIndex across calls.
        read_idx_1, shortlist_idx_1 = main_module._recommendation_identity_context(con)
        read_idx_2, shortlist_idx_2 = main_module._recommendation_identity_context(con)
        assert read_idx_1 is read_idx_2
        assert isinstance(shortlist_idx_1, WorkIdentityIndex)
        assert isinstance(shortlist_idx_2, WorkIdentityIndex)

        gunslinger_id = _insert_candidate(
            con,
            title="The Dark Tower: The Gunslinger",
            author="Stephen King",
            score=96.0,
            work_id="/works/OL10001W",
            provider="openlibrary",
        )
        gunslinger_audio_id = _insert_candidate(
            con,
            title="The Dark Tower: The Gunslinger (Unabridged)",
            author="Stephen King",
            score=95.0,
        )
        bare_dark_tower_id = _insert_candidate(
            con,
            title="The Dark Tower",
            author="Stephen King",
            score=94.5,
        )
        gunslinger_new_id = _insert_candidate(
            con,
            title="The Dark Tower: The Gunslinger (Deluxe Edition)",
            author="Stephen King",
            status="new",
            score=0.0,
        )
        drawing_id = _insert_candidate(
            con,
            title="The Dark Tower: The Drawing of the Three",
            author="Stephen King",
            score=93.0,
            work_id="/works/OL10002W",
            provider="openlibrary",
        )
        waste_lands_id = _insert_candidate(
            con,
            title="The Dark Tower: The Waste Lands",
            author="Stephen King",
            score=91.0,
            work_id="/works/OL10003W",
            provider="openlibrary",
        )
        con.execute(
            "INSERT INTO notification_deliveries(period_key,channel,status,recipient,candidate_ids) "
            "VALUES('2026-W50','email','sent','reader@example.com',?)",
            (
                json.dumps(
                    [
                        gunslinger_audio_id,
                        bare_dark_tower_id,
                        drawing_id,
                        waste_lands_id,
                    ]
                ),
            ),
        )

    # Pass Book 1 ("The Dark Tower: The Gunslinger").
    pass_resp = client.post(
        f"/api/recommendations/{gunslinger_id}/feedback",
        json={"action": "reject"},
    )
    assert pass_resp.status_code == 200
    decision_id = pass_resp.json()["decision_id"]

    # Alternate editions of the passed work (Unabridged, bare title, Deluxe new) stay suppressed,
    # while subtitled series sequels (Drawing of the Three, Waste Lands) remain distinct and visible.
    assert [item["id"] for item in client.get("/api/recommendations").json()] == [
        drawing_id,
        waste_lands_id,
    ]
    overview = client.get("/api/overview").json()
    assert [item["id"] for item in overview["recommendations"]] == [
        drawing_id,
        waste_lands_id,
    ]
    assert [item["id"] for item in overview["decisions"]] == [gunslinger_id]

    assert [
        item["id"]
        for item in _candidate_rows({"minimum_score": 0, "maximum_books": 20, "only_new": False})
    ] == [drawing_id, waste_lands_id]

    review = client.get("/api/digest/review?period=2026-W50").json()
    assert [item["id"] for item in review["items"]] == [drawing_id, waste_lands_id]

    asyncio.run(score_all(embedder=_ConstantEmbedder()))
    assert row("SELECT status FROM candidates WHERE id=?", (gunslinger_new_id,))["status"] == "new"
    assert row("SELECT status FROM candidates WHERE id=?", (drawing_id,))["status"] == "recommended"
    assert (
        row("SELECT status FROM candidates WHERE id=?", (waste_lands_id,))["status"]
        == "recommended"
    )

    # Undoing the pass restores Book 1 eligibility while keeping sequels distinct.
    assert (
        client.post(
            f"/api/recommendations/{gunslinger_id}/undo",
            json={"decision_id": decision_id},
        ).status_code
        == 200
    )
    visible_after_undo = {
        item["id"]
        for item in client.get("/api/recommendations?status=recommended").json()
    }
    assert visible_after_undo == {gunslinger_id, drawing_id, waste_lands_id}


def test_upgrade_from_real_version_38_schema_preserves_375_edition_suppression_and_recovers_sequels(
    tmp_path: Path, monkeypatch
):
    from afterword_engine import database as db_module
    from afterword_engine.database import (
        AUDIO_MINUTES_MIGRATION_VERSION,
        BOOK_QUOTES_MIGRATION_VERSION,
        BOOK_QUOTES_RESURFACE_MIGRATION_VERSION,
        BOOK_LOANS_MIGRATION_VERSION,
        CANDIDATES_NOTE_MIGRATION_VERSION,
        CONTENT_WARNINGS_MIGRATION_VERSION,
        NARRATOR_TRANSLATOR_MIGRATION_VERSION,
        CUSTOM_CSV_SHELF_SOURCE_MIGRATION_VERSION,
        DNF_REASON_MIGRATION_VERSION,
        CUSTOM_LISTS_MIGRATION_VERSION,
        FEEDBACK_PREVIOUS_SHORTLIST_POSITION_MIGRATION_VERSION,
        GOODREADS_RSS_STATE_REPAIR_MIGRATION_VERSION,
        HARDCOVER_FABLE_SHELF_SOURCES_MIGRATION_VERSION,
        LIBRARR_IMPORTS_METADATA_MIGRATION_VERSION,
        MIGRATIONS,
        MOOD_PACE_MIGRATION_VERSION,
        OWNED_FORMAT_MIGRATION_VERSION,
        PAGE_COUNT_MIGRATION_VERSION,
        PERSONAL_TAGS_MIGRATION_VERSION,
        READ_COMPLETIONS_MIGRATION_VERSION,
        READING_CHALLENGES_MIGRATION_VERSION,
        READS_EXCLUDE_FROM_RECOMMENDATIONS_MIGRATION_VERSION,
        READS_REVIEW_MIGRATION_VERSION,
        RECOMMENDED_BY_MIGRATION_VERSION,
        SHELF_ACQUISITION_MIGRATION_VERSION,
        SHORTLIST_POSITION_MIGRATION_VERSION,
        rows,
    )
    from afterword_engine.overlap_migration import REVERSIBLE_OVERLAP_MIGRATION_VERSION

    assert REVERSIBLE_OVERLAP_MIGRATION_VERSION <= len(MIGRATIONS)
    assert GOODREADS_RSS_STATE_REPAIR_MIGRATION_VERSION <= len(MIGRATIONS)
    assert (
        GOODREADS_RSS_STATE_REPAIR_MIGRATION_VERSION
        < HARDCOVER_FABLE_SHELF_SOURCES_MIGRATION_VERSION
        < LIBRARR_IMPORTS_METADATA_MIGRATION_VERSION
        < READS_REVIEW_MIGRATION_VERSION
        < CUSTOM_CSV_SHELF_SOURCE_MIGRATION_VERSION
        < CANDIDATES_NOTE_MIGRATION_VERSION
        < PAGE_COUNT_MIGRATION_VERSION
        < READS_EXCLUDE_FROM_RECOMMENDATIONS_MIGRATION_VERSION
        < PERSONAL_TAGS_MIGRATION_VERSION
        < READ_COMPLETIONS_MIGRATION_VERSION
        < SHORTLIST_POSITION_MIGRATION_VERSION
        < FEEDBACK_PREVIOUS_SHORTLIST_POSITION_MIGRATION_VERSION
        < OWNED_FORMAT_MIGRATION_VERSION
        < BOOK_QUOTES_MIGRATION_VERSION
        < DNF_REASON_MIGRATION_VERSION
        < READING_CHALLENGES_MIGRATION_VERSION
        < CUSTOM_LISTS_MIGRATION_VERSION
        < BOOK_LOANS_MIGRATION_VERSION
        < CONTENT_WARNINGS_MIGRATION_VERSION
        < NARRATOR_TRANSLATOR_MIGRATION_VERSION
        < SHELF_ACQUISITION_MIGRATION_VERSION
        < AUDIO_MINUTES_MIGRATION_VERSION
        < RECOMMENDED_BY_MIGRATION_VERSION
        < MOOD_PACE_MIGRATION_VERSION
        < BOOK_QUOTES_RESURFACE_MIGRATION_VERSION
        < MIGRATIONS[-1][0]
        == len(MIGRATIONS)
    )

    monkeypatch.setattr(settings, "db", str(tmp_path / "upgrade-from-v38.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    full_migrations = list(MIGRATIONS)
    monkeypatch.setattr(
        db_module,
        "MIGRATIONS",
        [entry for entry in full_migrations if entry[0] <= 38],
    )
    initialize(seed_demo=False)
    profiles.initialize_auth()
    headers = authenticated_headers()
    client = TestClient(app, headers=headers)

    assert [
        item["version"] for item in rows("SELECT version FROM schema_migrations ORDER BY version")
    ] == list(range(1, 39))

    box_set_isbn = "9780345538376"
    with transaction() as con:
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM reads")
        con.execute(
            "INSERT INTO reads(title,author,rating,source) VALUES(?,?,5,'manual')",
            ("Anchor Foundation", "Isaac Asimov"),
        )
        rss_source_id = int(
            con.execute(
                "INSERT INTO sources(name,url,kind,enabled,weight) "
                "VALUES('V38 Upgrade Feed','https://example.com/v38.xml','rss',1,1.0) RETURNING id"
            ).fetchone()[0]
        )

        # 1. Passed work (#375) with v38 duplicate-rejected alternate edition, active 'new' edition, and series sequels.
        gunslinger_primary = _insert_candidate(
            con,
            title="The Dark Tower: The Gunslinger",
            author="Stephen King",
            status="rejected",
            score=96.0,
            source_id=rss_source_id,
            provider="openlibrary",
            provider_id="/works/OL10001W",
            work_id="/works/OL10001W",
            openlibrary_work_id="/works/OL10001W",
            audit_version=QUALITY_VERSION,
        )
        gunslinger_pass_fb_id = int(
            con.execute(
                "INSERT INTO feedback(candidate_id,action,previous_status) "
                "VALUES(?,'reject','recommended') RETURNING id",
                (gunslinger_primary,),
            ).fetchone()[0]
        )
        gunslinger_audio_v38_dup = _insert_candidate(
            con,
            title="The Dark Tower: The Gunslinger (Unabridged)",
            author="Stephen King",
            status="rejected",
            score=94.0,
            source_id=rss_source_id,
            quality_status="rejected",
            provider="openlibrary",
            provider_id="/works/OL10001W",
            work_id="/works/OL10001W",
            openlibrary_work_id="/works/OL10001W",
            audit_version=QUALITY_VERSION,
            flags=["duplicate_identity"],
        )
        gunslinger_deluxe_new = _insert_candidate(
            con,
            title="The Dark Tower: The Gunslinger (Deluxe Edition)",
            author="Stephen King",
            status="new",
            score=0.0,
            source_id=rss_source_id,
            provider="openlibrary",
            provider_id="/works/OL10001W",
            work_id="/works/OL10001W",
            openlibrary_work_id="/works/OL10001W",
            audit_version=QUALITY_VERSION,
        )
        drawing_v38_prefix_dup = _insert_candidate(
            con,
            title="The Dark Tower: The Drawing of the Three",
            author="Stephen King",
            status="rejected",
            score=92.0,
            source_id=rss_source_id,
            quality_status="rejected",
            provider="openlibrary",
            provider_id="/works/OL10002W",
            work_id="/works/OL10002W",
            openlibrary_work_id="/works/OL10002W",
            audit_version=QUALITY_VERSION,
            flags=["duplicate_identity"],
        )
        waste_lands_rec = _insert_candidate(
            con,
            title="The Dark Tower: The Waste Lands",
            author="Stephen King",
            status="recommended",
            score=90.0,
            source_id=rss_source_id,
            provider="openlibrary",
            provider_id="/works/OL10003W",
            work_id="/works/OL10003W",
            openlibrary_work_id="/works/OL10003W",
            audit_version=QUALITY_VERSION,
        )

        # 2. Deferred work (#375) with decoupled openlibrary_work_id + unverified v6 box-set ISBN non-collision.
        depossedes_deferred = _insert_candidate(
            con,
            title="Les Dépossédés",
            author="Ursula K. Le Guin",
            status="maybe_later",
            score=95.0,
            source_id=rss_source_id,
            provider="google_books",
            provider_id="gb-dispossessed",
            work_id="",
            openlibrary_work_id="/works/OL59863W",
            quality_isbn13=box_set_isbn,
            isbn_verified=0,
            audit_version=QUALITY_VERSION,
        )
        con.execute(
            "INSERT INTO feedback(candidate_id,action,previous_status) VALUES(?,'maybe_later','recommended')",
            (depossedes_deferred,),
        )
        dispossessed_alt_v38 = _insert_candidate(
            con,
            title="The Dispossessed",
            author="Ursula K. Le Guin",
            status="rejected",
            score=91.0,
            source_id=rss_source_id,
            quality_status="rejected",
            provider="openlibrary",
            provider_id="/works/OL59863W",
            work_id="/works/OL59863W",
            openlibrary_work_id="/works/OL59863W",
            audit_version=QUALITY_VERSION,
            flags=["shortlisted_overlap"],
        )
        unrelated_boxset_isbn_v38 = _insert_candidate(
            con,
            title="The Word for World Is Forest",
            author="Ursula K. Le Guin",
            status="rejected",
            score=88.0,
            source_id=rss_source_id,
            isbn13=box_set_isbn,
            quality_status="rejected",
            provider="openlibrary",
            provider_id="/works/OL59899W",
            work_id="/works/OL59899W",
            openlibrary_work_id="/works/OL59899W",
            isbn_verified=1,
            audit_version=QUALITY_VERSION,
            flags=["duplicate_identity"],
        )

        # 3. Newer restore superseding older reject on another edition (#375).
        children_old_pass = _insert_candidate(
            con,
            title="Children of Time",
            author="Adrian Tchaikovsky",
            status="rejected",
            score=87.0,
            source_id=rss_source_id,
            provider="openlibrary",
            provider_id="/works/OL17352669W",
            work_id="/works/OL17352669W",
            openlibrary_work_id="/works/OL17352669W",
            audit_version=QUALITY_VERSION,
        )
        con.execute(
            "INSERT INTO feedback(candidate_id,action,previous_status) VALUES(?,'reject','recommended')",
            (children_old_pass,),
        )
        children_restored = _insert_candidate(
            con,
            title="Children of Time: A Novel",
            author="Adrian Tchaikovsky",
            status="recommended",
            score=89.0,
            source_id=rss_source_id,
            provider="openlibrary",
            provider_id="/works/OL17352669W",
            work_id="/works/OL17352669W",
            openlibrary_work_id="/works/OL17352669W",
            audit_version=QUALITY_VERSION,
        )
        con.execute(
            "INSERT INTO feedback(candidate_id,action,previous_status) VALUES(?,'restore','rejected')",
            (children_restored,),
        )
        children_third_dup_v38 = _insert_candidate(
            con,
            title="Children of Time (Deluxe Edition)",
            author="Adrian Tchaikovsky",
            status="rejected",
            score=85.0,
            source_id=rss_source_id,
            quality_status="rejected",
            provider="openlibrary",
            provider_id="/works/OL17352669W",
            work_id="/works/OL17352669W",
            openlibrary_work_id="/works/OL17352669W",
            audit_version=QUALITY_VERSION,
            flags=["duplicate_identity"],
        )

        # 4. Disqualified foreign decision row (#375), v37 did-not-finish shelf, and intrinsic derivative rejection.
        piranesi_spanish_pass = _insert_candidate(
            con,
            title="Piranesi (Spanish Edition)",
            author="Susanna Clarke",
            status="rejected",
            score=70.0,
            source_id=rss_source_id,
            provider="openlibrary",
            provider_id="/works/OL20856847W",
            work_id="/works/OL20856847W",
            openlibrary_work_id="/works/OL20856847W",
            audit_version=QUALITY_VERSION,
        )
        con.execute(
            "INSERT INTO feedback(candidate_id,action,previous_status) VALUES(?,'reject','recommended')",
            (piranesi_spanish_pass,),
        )
        piranesi_en_v38_overlap = _insert_candidate(
            con,
            title="Piranesi",
            author="Susanna Clarke",
            status="rejected",
            score=93.0,
            source_id=rss_source_id,
            quality_status="rejected",
            provider="openlibrary",
            provider_id="/works/OL20856847W",
            work_id="/works/OL20856847W",
            openlibrary_work_id="/works/OL20856847W",
            audit_version=QUALITY_VERSION,
            flags=["read_overlap"],
        )
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf,source,title,author) "
            "VALUES('did-not-finish','storygraph_csv','Hyperion','Dan Simmons')"
        )
        hyperion_dnf_v38_overlap = _insert_candidate(
            con,
            title="Hyperion: A Novel",
            author="Dan Simmons",
            status="rejected",
            score=90.5,
            source_id=rss_source_id,
            quality_status="rejected",
            provider="openlibrary",
            provider_id="/works/OL1963268W",
            work_id="/works/OL1963268W",
            openlibrary_work_id="/works/OL1963268W",
            audit_version=QUALITY_VERSION,
            flags=["read_overlap"],
        )
        derivative_rejected_v38 = _insert_candidate(
            con,
            title="Summary of Piranesi: A Study Guide",
            author="QuickNotes",
            status="rejected",
            score=0.0,
            source_id=rss_source_id,
            quality_status="rejected",
            provider="openlibrary",
            quality_score=0.1,
            audit_version=QUALITY_VERSION,
            flags=["catalog_derivative_edition", "duplicate_identity"],
        )

        con.execute(
            "INSERT INTO notification_deliveries(period_key,channel,status,recipient,candidate_ids) "
            "VALUES('2026-W51','email','sent','reader@example.com',?)",
            (
                json.dumps(
                    [
                        gunslinger_audio_v38_dup,
                        dispossessed_alt_v38,
                        drawing_v38_prefix_dup,
                        waste_lands_rec,
                    ]
                ),
            ),
        )

    # Upgrade the real version-38 database through the overlap migration (run twice for idempotency).
    monkeypatch.setattr(db_module, "MIGRATIONS", full_migrations)
    initialize(seed_demo=False)
    initialize(seed_demo=False)

    assert [
        item["version"] for item in rows("SELECT version FROM schema_migrations ORDER BY version")
    ] == list(range(1, len(MIGRATIONS) + 1))

    # Passed/deferred alternate editions stay suppressed in 'hidden' (with accepted catalog quality),
    # while distinct sequels, unverified-v6-ISBN non-matches, newer-restore winners, and valid English
    # editions alongside disqualified foreign decisions recover cleanly.
    assert row("SELECT status FROM candidates WHERE id=?", (gunslinger_primary,))["status"] == "rejected"
    assert row("SELECT status FROM candidates WHERE id=?", (gunslinger_audio_v38_dup,))["status"] == "hidden"
    assert (
        row("SELECT quality_status FROM candidate_quality WHERE candidate_id=?", (gunslinger_audio_v38_dup,))[
            "quality_status"
        ]
        == "accepted"
    )
    assert row("SELECT status FROM candidates WHERE id=?", (depossedes_deferred,))["status"] == "maybe_later"
    assert row("SELECT status FROM candidates WHERE id=?", (dispossessed_alt_v38,))["status"] == "hidden"
    assert (
        row("SELECT quality_status FROM candidate_quality WHERE candidate_id=?", (dispossessed_alt_v38,))[
            "quality_status"
        ]
        == "accepted"
    )
    assert row("SELECT status FROM candidates WHERE id=?", (hyperion_dnf_v38_overlap,))["status"] == "hidden"
    assert row("SELECT status FROM candidates WHERE id=?", (children_third_dup_v38,))["status"] == "hidden"
    assert row("SELECT status FROM candidates WHERE id=?", (derivative_rejected_v38,))["status"] == "rejected"
    assert (
        row("SELECT quality_status FROM candidate_quality WHERE candidate_id=?", (derivative_rejected_v38,))[
            "quality_status"
        ]
        == "rejected"
    )

    expected_visible = {
        drawing_v38_prefix_dup,
        waste_lands_rec,
        unrelated_boxset_isbn_v38,
        children_restored,
        piranesi_en_v38_overlap,
    }
    assert {item["id"] for item in client.get("/api/recommendations").json()} == expected_visible
    assert {item["id"] for item in client.get("/api/overview").json()["recommendations"]} == expected_visible
    assert {
        item["id"] for item in client.get("/api/overview?view=discover").json()["recommendations"]
    } == expected_visible
    assert {
        item["id"]
        for item in _candidate_rows({"minimum_score": 0, "maximum_books": 20, "only_new": False})
    } == expected_visible
    assert [
        item["id"] for item in client.get("/api/digest/review?period=2026-W51").json()["items"]
    ] == [drawing_v38_prefix_dup, waste_lands_rec]

    # score_all keeps active decision's 'new' alternate edition suppressed in 'new'.
    asyncio.run(score_all(embedder=_ConstantEmbedder()))
    assert row("SELECT status FROM candidates WHERE id=?", (gunslinger_deluxe_new,))["status"] == "new"
    assert row("SELECT status FROM candidates WHERE id=?", (gunslinger_audio_v38_dup,))["status"] == "hidden"
    assert row("SELECT status FROM candidates WHERE id=?", (dispossessed_alt_v38,))["status"] == "hidden"

    # Undoing the pass and restoring the deferred work lift suppression and reconcile one winning edition per work.
    assert (
        client.post(
            f"/api/recommendations/{gunslinger_primary}/undo",
            json={"decision_id": gunslinger_pass_fb_id},
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/recommendations/{depossedes_deferred}/feedback",
            json={"action": "restore"},
        ).status_code
        == 200
    )
    visible_after_reversal = {
        item["id"] for item in client.get("/api/recommendations").json()
    }
    assert (
        len(
            visible_after_reversal
            & {gunslinger_primary, gunslinger_audio_v38_dup, gunslinger_deluxe_new}
        )
        == 1
    )
    assert len(visible_after_reversal & {depossedes_deferred, dispossessed_alt_v38}) == 1
    assert [
        item["id"] for item in client.get("/api/digest/review?period=2026-W51").json()["items"]
    ] == [
        gunslinger_audio_v38_dup,
        dispossessed_alt_v38,
        drawing_v38_prefix_dup,
        waste_lands_rec,
    ]


def test_read_candidate_isbn_suppresses_title_typo_without_read_isbn(database):
    author = "David Sedaris"
    isbn = "9780316264839"
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,source) VALUES(?,?,'goodreads_rss')",
            ("The Land and Its People", author),
        )
        read_id = _insert_candidate(
            con, title="THE LAND AND ITS PEOPLE", author=author, status="read", isbn13=isbn
        )
        duplicate = _insert_candidate(
            con, title="The Land and Its Peoples", author=author, isbn13=isbn
        )
        other = _insert_candidate(con, title="Happy-Go-Lucky", author=author)

    def visible():
        return {item["id"] for item in recommendation_list(status="recommended", limit=None)}

    assert visible() == {other}
    assert {
        item["id"]
        for item in _candidate_rows({"minimum_score": 0, "maximum_books": 20, "only_new": False})
    } == {other}

    with transaction() as con:
        con.execute(
            "UPDATE candidate_quality SET flags_json=? WHERE candidate_id=?",
            (json.dumps(["identifier_mismatch"]), read_id),
        )
    assert visible() == {other, duplicate}
    with transaction() as con:
        con.execute(
            "UPDATE candidate_quality SET flags_json='[]',isbn_verified=0 WHERE candidate_id=?",
            (read_id,),
        )
    assert visible() == {other, duplicate}
    with transaction() as con:
        con.execute("UPDATE candidate_quality SET isbn_verified=1 WHERE candidate_id=?", (read_id,))
        con.execute("DELETE FROM reads")
    assert visible() == {other, duplicate}
