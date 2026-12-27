"""Compare the current base scorer with the frozen Discover first page."""

from __future__ import annotations

import asyncio
from collections import defaultdict
import json

import numpy as np

from afterword_engine import ingestion, main, scoring
from afterword_engine.book_reference import load_book_reference
from afterword_engine.config import settings
from afterword_engine.database import connect, initialize, transaction
from afterword_engine.discovery_slate import diversify_discovery_slate
from afterword_engine.embeddings import LocalHashingEmbedder
from afterword_engine.open_catalog import catalog_key, load_open_catalog
from afterword_engine.ranking import LOCAL_CONFIDENCE_MIN_RATINGS, rank_candidates
from afterword_engine.reader_model import load_reader_model
from afterword_engine.scoring_evidence import (
    V6_SCORING_POLICY_VERSION, V7_SCORING_POLICY_VERSION, V10_SCORING_POLICY_VERSION,
    load_scoring_batch, replay_scoring_batch,
)


def _reference_books_with_topic(topic: str) -> list:
    reference = load_book_reference()
    catalog = load_open_catalog()
    wanted = catalog_key(topic.casefold())
    result = []
    for book in reference.books:
        work = catalog.match({"title": book.title, "author": book.author})
        if work and any(catalog.topic_codes[index] == wanted for index in work.labels):
            result.append(book)
    return result


def _seed_local_fixture() -> list[dict]:
    books = _reference_books_with_topic("Fantasy")
    history_books = books[:25]
    candidate_books = books[25:125]
    assert len(history_books) == 25
    assert len(candidate_books) == 100
    candidate_identities = {book.identity for book in (*history_books, *candidate_books)}
    mystery_books = [
        book for book in _reference_books_with_topic("Mystery")
        if book.identity not in candidate_identities
    ][:20]

    ratings = [5, 4, 4.5, 2, 3, 1, 4, 5, 3.5, 4, 2, 5, 4, 3, 1, 5, 4, 2, 4.5, 3, 5, 1, 4, 4, 2]
    reads = [
        {
            "title": book.title,
            "author": book.author,
            "rating": rating,
            "source": "test",
        }
        for book, rating in zip(history_books, ratings, strict=True)
    ]

    candidates = [
        {
            "title": book.title,
            "author": book.author,
            "description": f"A fantasy adventure about {book.title}.",
            "genres": ["Fantasy"],
        }
        for book in candidate_books
    ]
    candidates.extend(
        {
            "title": book.title,
            "author": book.author,
            "description": f"A mystery about {book.title}.",
            "genres": ["Mystery"],
        }
        for book in mystery_books
    )
    # Many unrelated but near-identical local descriptions create rounded
    # score ties without changing the scorer's stored scores.
    candidates.extend(
        {
            "title": f"A Distant Dragon {index}",
            "author": f"Example Writer {index}",
            "description": "A fantasy adventure about a distant dragon and an old kingdom.",
            "genres": ["Fantasy"],
        }
        for index in range(40)
    )
    # This fixture is known to receive weak inferred-topic evidence from the
    # bundled catalog and is not an exact collaborative work match.
    candidates.append({
        "title": "A distant dragon",
        "author": "Example Writer",
        "description": "An old kingdom faces a distant dragon.",
        "genres": [],
    })

    initialize(seed_demo=False)
    with transaction() as con:
        con.execute("DELETE FROM reads")
        con.execute("DELETE FROM candidates")
        con.executemany(
            "INSERT INTO reads(title,author,rating,source) VALUES(:title,:author,:rating,:source)",
            reads,
        )
        source = con.execute(
            "SELECT id FROM sources WHERE url='builtin://upcoming'"
        ).fetchone()
        assert source is not None
        source_id = int(source[0])
        for index, item in enumerate(candidates):
            con.execute(
                "INSERT INTO candidates(title,author,description,genres,status,normalized_key,source_id) "
                "VALUES(?,?,?,?,'new',?,?)",
                (
                    item["title"], item["author"], item["description"],
                    json.dumps(item["genres"]), f"serving-parity-{index}", source_id,
                ),
            )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',quality_score=1,metadata_confidence=1"
        )
    return candidates


def test_current_base_scores_match_discover_first_eight_with_filter_and_ties(monkeypatch):
    monkeypatch.setattr(settings, "community_ratings_enabled", True)
    monkeypatch.setattr(settings, "impression_fatigue_enabled", False)
    monkeypatch.setattr(settings, "exploration_enabled", False)
    monkeypatch.setattr(settings, "llm_rerank_enabled", False)
    # Keep the production scoring entry point but explicitly remove its
    # optional era fit, which this parity fixture does not evaluate.
    monkeypatch.setattr(scoring, "_calibrate_scoring_era_stage", lambda *_args: None)
    candidates = _seed_local_fixture()

    assert asyncio.run(scoring.score_all(embedder=LocalHashingEmbedder())) == len(candidates)

    with connect() as con:
        stored = con.execute(
            "SELECT id,status,score,updated_at FROM candidates ORDER BY id"
        ).fetchall()
        assert all(row["status"] == "recommended" for row in stored)
        batch_ids = {
            row[0]
            for row in con.execute(
                "SELECT DISTINCT score_batch_id FROM candidates WHERE score_batch_id IS NOT NULL"
            )
        }
        assert len(batch_ids) == 1
        batch = load_scoring_batch(con, batch_ids.pop())

    decision = batch["decision"]
    vector_rows = {
        (row["entity_type"], int(row["entity_id"])): row
        for row in decision["vectors"]
    }
    vectors = {
        key: np.frombuffer(row["vector_bytes"], dtype="<f4")
        for key, row in vector_rows.items()
    }
    rated = decision["rated_read_inputs"]
    ranked = rank_candidates(
        rated,
        [vectors[("read", int(row["id"]))] for row in rated],
        decision["candidate_inputs"],
        [vectors[("candidate", int(row["id"]))] for row in decision["candidate_inputs"]],
        exact_words=True,
        publication_era=False,
        book_reference=load_book_reference(),
        reader_model=load_reader_model(),
        open_catalog=load_open_catalog(),
        reader_interests=True,
        calibrated_topics=True,
        min_personal_ratings=LOCAL_CONFIDENCE_MIN_RATINGS,
    )
    direct = {int(row["id"]): row for row in ranked}
    assert len(direct) == len(candidates)
    assert all(float(row["score"]) == float(next(s["score"] for s in stored if s["id"] == cid))
               for cid, row in direct.items())
    assert any(
        row.get("book_reference", {}).get("match") == "work"
        and row["book_reference"].get("v5_points") != row["book_reference"].get("points")
        for row in ranked
    ), "fixture must exercise the learned reader-model correction"
    inferred = next(row for row in ranked if row["title"] == "A distant dragon")
    assert inferred["reader_interest"]["points"] > 0
    assert inferred["reader_interest"]["inferred"] is True

    db_pool = main.recommendation_list(status="recommended", limit=None)
    assert len(db_pool) == len(candidates)
    tied = defaultdict(list)
    for row in db_pool:
        tied[(float(row["score"]), row["updated_at"])].append(int(row["id"]))
    tied_groups = [ids for ids in tied.values() if len(ids) > 1]
    assert tied_groups, "fixture must include rounded score ties"
    for ids in tied_groups:
        assert ids == sorted(ids, reverse=True), "Discover DB ties use descending candidate id"

    filtered = [row for row in db_pool if main._matches_recommendation_filter(row, genre="Fantasy")]
    assert len(filtered) > 8
    expected_pool = [
        {
            **direct[int(item["id"])],
            **item,
            "score": direct[int(item["id"])]["score"],
            "explanation": direct[int(item["id"])]["explanation"],
        }
        for item in filtered
    ]
    candidate_vectors = {
        int(row["id"]): vectors[("candidate", int(row["id"]))]
        for row in decision["candidate_inputs"]
    }
    expected, _ = diversify_discovery_slate(expected_pool, candidate_vectors)
    served, run_id, _ = main.tracked_recommendations_page(
        status="recommended",
        limit=1000,
        offset=0,
        genre="Fantasy",
        track=False,
        track_impressions=False,
    )
    assert run_id == ""
    assert [row["id"] for row in served[:8]] == [row["id"] for row in expected[:8]]



def test_local_topic_policy_replays_with_and_without_the_joint_rule(monkeypatch):
    """Use a real scoring batch with identical direct subjects and no public matches."""
    initialize(seed_demo=False)
    monkeypatch.setattr(settings, "community_ratings_enabled", False)

    def subjects(_con, reads):
        for read in reads:
            read["catalog_subjects"] = ["Mystery"]

    monkeypatch.setattr(ingestion, "attach_verified_read_subjects", subjects)
    with transaction() as con:
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM reads")
        con.executemany(
            "INSERT INTO reads(title,author,rating,source) VALUES(?,?,4,'test')",
            [("Silent Harbor" if i == 0 else f"Riverside Orchard {i}", f"Author {i}") for i in range(40)],
        )
        source = con.execute("SELECT id FROM sources WHERE url='builtin://upcoming'").fetchone()[0]
        cid = con.execute(
            "INSERT INTO candidates(title,author,genres,description,status,normalized_key,source_id) "
            "VALUES('Silent Marsh','New Writer',?,'A boat goes missing.','new','marsh',?)",
            (json.dumps(["Mystery"]), source),
        ).lastrowid
        con.execute("UPDATE candidate_quality SET quality_status='accepted',quality_score=1")
    assert asyncio.run(scoring.score_all(embedder=LocalHashingEmbedder())) == 1
    with connect() as con:
        batch_id = con.execute("SELECT score_batch_id FROM candidates WHERE id=?", (cid,)).fetchone()[0]
        batch = load_scoring_batch(con, batch_id)
    decision = batch["decision"]
    policy = decision["policy"]
    assert policy["version"] == V10_SCORING_POLICY_VERSION and policy["exact_word_similarity"]
    assert len(decision["rated_read_inputs"]) == 40
    assert all(r["catalog_subjects"] == ["Mystery"] for r in decision["rated_read_inputs"])
    replay = replay_scoring_batch(batch, compare_v6=True, compare_v7=True)
    assert replay["verification"]["matches_archived"]
    current = replay["candidate_outputs"][0]
    assert any("topic and a title word" in text for text in current["explanation"])

    vectors = {
        (v["entity_type"], v["entity_id"]): np.frombuffer(v["vector_bytes"], dtype="<f4")
        for v in decision["vectors"]
    }
    prior = rank_candidates(
        decision["rated_read_inputs"],
        [vectors["read", item["id"]] for item in decision["rated_read_inputs"]],
        decision["candidate_inputs"], [vectors["candidate", cid]],
        exact_words=True, reader_interests=True,
    )[0]
    assert prior["score"] != current["base_score"]
    assert replay["v6_base_scores"] == {cid: prior["score"]}
    topic_only = rank_candidates(
        decision["rated_read_inputs"],
        [vectors["read", item["id"]] for item in decision["rated_read_inputs"]],
        decision["candidate_inputs"], [vectors["candidate", cid]],
        exact_words=True, reader_interests=True, calibrated_topics=True,
    )[0]
    assert prior["score"] != topic_only["score"] < current["base_score"]
    assert replay["v7_base_scores"] == {cid: topic_only["score"]}
    v7 = {
        **decision,
        "policy": {**policy, "version": V7_SCORING_POLICY_VERSION},
        "candidate_outputs": [{
            **decision["candidate_outputs"][0], "base_score": topic_only["score"], "score": topic_only["score"],
            "explanation": topic_only["explanation"],
        }],
    }
    previous = replay_scoring_batch(v7, compare_v6=True, compare_v7=True)
    assert previous["verification"]["matches_archived"]
    assert previous["v6_base_scores"] == replay["v6_base_scores"]
    assert "v7_base_scores" not in previous
    incorrect = replay_scoring_batch({**v7, "policy": policy}, compare_v7=True)
    assert not incorrect["verification"]["matches_archived"]
    assert "v7_base_scores" not in incorrect
    v6 = {
        **decision,
        "policy": {**policy, "version": V6_SCORING_POLICY_VERSION},
        "candidate_outputs": [{
            **decision["candidate_outputs"][0], "base_score": prior["score"], "score": prior["score"],
            "explanation": prior["explanation"],
        }],
    }
    previous = replay_scoring_batch(v6, compare_v6=True)
    assert previous["verification"]["matches_archived"]
    assert "v6_base_scores" not in previous
    mislabeled = replay_scoring_batch({**v6, "policy": policy}, compare_v6=True)
    assert not mislabeled["verification"]["matches_archived"]
    assert "v6_base_scores" not in mislabeled
