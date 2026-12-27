"""An interrupted delivery keeps its order, but readers can still block a pick."""

import asyncio
import json

import pytest

from afterword_engine import database, digest
from afterword_engine.config import settings


@pytest.fixture
def interrupted_digest(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "db", str(tmp_path / "retry.db"))
    database.initialize(seed_demo=False)
    ids = []
    with database.transaction() as con:
        source = con.execute(
            "INSERT INTO sources(name,url,enabled) VALUES('Example','https://example.invalid/feed',1)"
        ).lastrowid
        for title, author, score, genres in (
            ("Marsh Lights", "Sam Lake", 96, []),
            ("The Shore (Tidewater, #1)", "Ash Green", 94, ["Horror"]),
            ("Road to Autumn", "Maya Grove", 92, []),
            ("Another Pick", "Mel Grey", 90, []),
        ):
            cid = con.execute(
                "INSERT INTO candidates(source_id,title,author,normalized_key,score,genres,status) "
                "VALUES(?,?,?,?,?,?,'recommended')",
                (source, title, author, title.casefold(), score, json.dumps(genres)),
            ).lastrowid
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted' WHERE candidate_id=?", (cid,)
            )
            ids.append(cid)

    saved = []
    values = {
        "digest_channels": "discord,webhook", "digest_minimum_score": "0",
        "digest_maximum_books": "3", "digest_webhook_format": "json",
        "digest_app_url": "https://example.invalid",
    }

    async def post_discord(config, payload):
        saved.append(("discord", payload))

    async def post_webhook(config, payload):
        raise RuntimeError("temporary failure")

    monkeypatch.setattr(digest, "_send_discord", post_discord)
    monkeypatch.setattr(digest, "_send_webhook", post_webhook)
    first = asyncio.run(digest.send_digest(values))
    assert first["status"] == "failed"
    delivery = database.row("SELECT * FROM notification_deliveries WHERE channel='webhook'")
    assert json.loads(delivery["candidate_ids"]) == ids[:3]
    assert len(saved) == 1 and saved[0][0] == "discord"
    saved.clear()

    async def post_recovered(config, payload):
        saved.append(("webhook", payload))

    monkeypatch.setattr(digest, "_send_webhook", post_recovered)
    return values, ids, delivery, saved


@pytest.mark.parametrize("block", [
    "rejected", "saved", "quality", "read", "shelf", "author", "genre", "series", "warning", "replaced",
])
def test_retry_honors_new_blocks_without_reordering_or_backfill(interrupted_digest, block):
    values, ids, delivery, sent = interrupted_digest
    if block == "author":
        database.mute_author("Ash Green")
    elif block == "genre":
        database.mute_genre("Horror")
    elif block == "series":
        database.mute_series("Tidewater", author="Ash Green")
    elif block == "warning":
        database.add_content_warning_term("Horror")
        database.set_content_warning_mode("hide")
    else:
        with database.transaction() as con:
            if block == "read":
                con.execute(
                    "INSERT INTO reads(title,author,rating,read_at,source) "
                    "VALUES('The Shore (Tidewater, #1)','Ash Green',3,'2025-03-02','manual')"
                )
            elif block == "shelf":
                con.execute(
                    "INSERT INTO goodreads_shelf_items(shelf,title,author) "
                    "VALUES('currently-reading','The Shore (Tidewater, #1)','Ash Green')"
                )
            elif block == "quality":
                con.execute(
                    "UPDATE candidate_quality SET quality_status='pending' WHERE candidate_id=?", (ids[1],)
                )
            elif block == "replaced":
                con.execute(
                    "UPDATE candidates SET title='Other Work',author='New Writer' WHERE id=?", (ids[1],)
                )
            else:
                con.execute("UPDATE candidates SET status=? WHERE id=?", (block, ids[1]))
    with database.transaction() as con:
        # Neither reversed score order nor a new top scorer should change a retry.
        con.execute("UPDATE candidates SET score=100 WHERE id=?", (ids[3],))
        con.execute("UPDATE candidates SET score=1 WHERE id=?", (ids[0],))

    for _ in range(digest.MAX_DELIVERY_ATTEMPTS):
        manual = asyncio.run(digest.retry_delivery(delivery["id"], values))
        assert manual["status"] == "failed" and "stored digest" in manual["error"]
    assert database.row(
        "SELECT attempts FROM notification_deliveries WHERE id=?", (delivery["id"],)
    )["attempts"] == delivery["attempts"]
    assert sent == []
    result = asyncio.run(digest.send_digest(values, automatic=True))
    assert result["status"] == "sent" and result["items"] == 2
    assert [channel for channel, _ in sent] == ["webhook"]
    assert digest._DELIVERY_PICKS_KEY not in sent[0][1]
    assert [book["id"] for book in sent[0][1]["body"]["books"]] == [ids[0], ids[2]]
    retry = database.row("SELECT * FROM notification_deliveries WHERE channel='webhook'")
    assert json.loads(retry["candidate_ids"]) == [ids[0], ids[2]]
    # Discord delivered all three originally. A replaced row represents
    # a new work and must stay eligible for a later digest.
    seen = [ids[0], ids[2]] if block == "replaced" else ids[:3]
    assert [item["candidate_id"] for item in database.rows(
        "SELECT candidate_id FROM digest_items ORDER BY candidate_id"
    )] == seen


def test_no_substitute_when_all_original_picks_are_blocked(interrupted_digest):
    values, ids, _, sent = interrupted_digest
    with database.transaction() as con:
        con.execute("UPDATE candidates SET status='rejected' WHERE id!=?", (ids[3],))
    result = asyncio.run(digest.send_digest(values, automatic=True))
    assert result["status"] == "skipped" and result["reason"] == "no_new_recommendations"
    assert sent == []
    assert [item["candidate_id"] for item in database.rows(
        "SELECT candidate_id FROM digest_items ORDER BY candidate_id"
    )] == ids[:3]


def test_unchanged_stored_retry_keeps_pick_fingerprints_internal(interrupted_digest):
    values, ids, delivery, sent = interrupted_digest
    stored = json.loads(delivery["payload"])
    assert len(stored.pop(digest._DELIVERY_PICKS_KEY)) == 3
    result = asyncio.run(digest.retry_delivery(delivery["id"], values))
    assert result["status"] == "sent"
    assert sent == [("webhook", stored)]
    assert [book["id"] for book in stored["body"]["books"]] == ids[:3]


def test_damaged_retry_list_does_not_generate_or_send_fresh_picks(interrupted_digest):
    values, _, delivery, sent = interrupted_digest
    with database.transaction() as con:
        con.execute("UPDATE notification_deliveries SET candidate_ids='[true]' WHERE id=?", (delivery["id"],))
    assert asyncio.run(digest.retry_delivery(delivery["id"], values))["status"] == "failed"
    assert asyncio.run(digest.send_digest(values, automatic=True))["reason"] == "invalid_delivery_items"
    assert sent == []


@pytest.mark.parametrize("positions", [[], [0, 2], [2, 1, 0], [0, 1, 1, 2]])
def test_manual_retry_requires_the_full_ordered_original_list(interrupted_digest, positions):
    values, ids, delivery, sent = interrupted_digest
    with database.transaction() as con:
        con.execute(
            "UPDATE notification_deliveries SET candidate_ids=? WHERE id=?",
            (json.dumps([ids[i] for i in positions]), delivery["id"]),
        )
    assert asyncio.run(digest.retry_delivery(delivery["id"], values))["status"] == "failed"
    assert sent == []
    assert database.row(
        "SELECT attempts FROM notification_deliveries WHERE id=?", (delivery["id"],)
    )["attempts"] == delivery["attempts"]
