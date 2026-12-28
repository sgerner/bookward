"""A colliding event primary key must not mask an unrelated candidate."""

import sqlite3

from afterword_engine.embeddings import content_hash, vector_blob
from afterword_engine.interaction_personalization import load_cached_candidate_vectors
from afterword_engine.scoring import document


def test_event_primary_key_collision_keeps_ranked_vector_and_skips_miskeyed_event():
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    connection.execute(
        "CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT NOT NULL)"
    )
    connection.executemany(
        "INSERT INTO settings(key,value) VALUES(?,?)",
        [("embedding_backend", "local"), ("embedding_model", "hashing-768")],
    )
    connection.execute(
        "CREATE TABLE embeddings(entity_type TEXT, entity_id INTEGER, backend TEXT, "
        "model TEXT, vector BLOB, content_hash TEXT)"
    )

    ranked = {
        "id": 1,
        "title": "Visible ranked candidate",
        "author": "Ranked author",
        "description": "ranked text",
        "genres": "[]",
        "status": "recommended",
        "score": 50.0,
    }
    interacted_candidate = {
        "title": "Old rejected item",
        "author": "Event author",
        "description": "old item text",
        "genres": "[]",
    }
    event = {
        "id": 1,  # recommendation_events.id, not candidates.id
        "candidate_id": 44,
        "event_type": "reject",
        **interacted_candidate,
    }
    for candidate_id, item, vector in (
        (1, ranked, [1.0, 0.0]),
        (44, interacted_candidate, [0.0, 1.0]),
    ):
        connection.execute(
            "INSERT INTO embeddings VALUES(?,?,?,?,?,?)",
            (
                "candidate",
                candidate_id,
                "local",
                "hashing-768",
                vector_blob(vector),
                content_hash(document(item)),
            ),
        )

    # Historical inputs mixed two ID spaces. Neither input order should
    # let an event borrow or displace the current vector for candidate 1.
    for items in ([ranked, event], [event, ranked]):
        loaded = load_cached_candidate_vectors(items, connection)
        assert set(loaded) == {1}
        assert loaded[1].tolist() == [1.0, 0.0]

    # Re-keying the event row to candidate_id restores the expected coverage.
    normalized_event = {**event, "id": event["candidate_id"]}
    corrected = load_cached_candidate_vectors([ranked, normalized_event], connection)
    assert set(corrected) == {1, 44}
