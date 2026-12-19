"""Tests for scoping weekly digests to saved Discover views."""

from __future__ import annotations

import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from afterword_engine import digest, main
from afterword_engine.config import settings
from afterword_engine.database import (
    initialize,
    mutate_saved_filter_presets,
    private_settings,
    row,
    save_saved_filter_presets,
    transaction,
)
from auth_helpers import authenticated_headers


def _seed_test_catalog() -> dict[str, int]:
    """Seed two sources, two reads, and five accepted candidates covering all Discover facets."""

    initialize(seed_demo=False)
    with transaction() as con:
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM candidate_quality")
        con.execute("DELETE FROM reads")
        con.execute("DELETE FROM sources")

        cur = con.execute(
            "INSERT INTO sources(name, url, enabled) VALUES(?, ?, 1)",
            ("Sci-Fi Feed", "https://example.com/scifi.xml"),
        )
        scifi_source_id = int(cur.lastrowid)
        cur = con.execute(
            "INSERT INTO sources(name, url, enabled) VALUES(?, ?, 1)",
            ("Literary Feed", "https://example.com/lit.xml"),
        )
        lit_source_id = int(cur.lastrowid)

        # Read history: establishes read author "James S. A. Corey" and started series "Expanse".
        con.execute(
            "INSERT INTO reads(source, title, author, rating) VALUES('manual', ?, ?, ?)",
            (
                "Leviathan Wakes (The Expanse, #1)",
                "James S. A. Corey",
                5,
            ),
        )
        con.execute(
            "INSERT INTO reads(source, title, author, rating) VALUES('manual', ?, ?, ?)",
            (
                "Ancillary Justice",
                "Ann Leckie",
                5,
            ),
        )

        candidates = [
            # 1. Upcoming, read author, started series, Science Fiction, long (520 pages), 2028
            (
                scifi_source_id,
                "Caliban's War (The Expanse, #2)",
                "James S. A. Corey",
                "caliban-war::james-s-a-corey",
                95.0,
                json.dumps(["Science Fiction", "Space Opera"]),
                "2028-05-01",
                "day",
                520,
                "Epic space opera continuation.",
            ),
            # 2. Upcoming, read author, standalone, Science Fiction, medium (360 pages), 2028
            (
                scifi_source_id,
                "The Mercy of Gods",
                "James S. A. Corey",
                "mercy-of-gods::james-s-a-corey",
                92.0,
                json.dumps(["Science Fiction"]),
                "2028-08-15",
                "day",
                360,
                "Standalone alien captivity thriller.",
            ),
            # 3. Upcoming, new author, standalone, Fantasy, short (240 pages), 2028
            (
                lit_source_id,
                "Lantern of Ash",
                "Clara Newauthor",
                "lantern-of-ash::clara-newauthor",
                96.0,
                json.dumps(["Fantasy", "Horror"]),
                "2028-06-20",
                "day",
                240,
                "Atmospheric novella about a haunted lighthouse.",
            ),
            # 4. Published, read author, standalone, Science Fiction, medium (380 pages), 2022
            (
                scifi_source_id,
                "Translation State",
                "Ann Leckie",
                "translation-state::ann-leckie",
                94.0,
                json.dumps(["Science Fiction"]),
                "2022-06-06",
                "day",
                380,
                "Standalone story of identity and diplomats.",
            ),
            # 5. Published, new author, standalone, Mystery, long (540 pages), 2019
            (
                lit_source_id,
                "Harbor of Glass",
                "Devon Unread",
                "harbor-of-glass::devon-unread",
                91.0,
                json.dumps(["Mystery"]),
                "2019-03-10",
                "day",
                540,
                "Coastal detective novel.",
            ),
        ]
        candidate_ids: dict[str, int] = {}
        for (
            source_id,
            title,
            author,
            norm_key,
            score,
            genres_json,
            release_date,
            date_kind,
            page_count,
            description,
        ) in candidates:
            cur = con.execute(
                "INSERT INTO candidates("
                "source_id, title, author, normalized_key, score, status, genres, "
                "explanation, release_date, date_kind, page_count, description"
                ") VALUES(?, ?, ?, ?, ?, 'recommended', ?, '[]', ?, ?, ?, ?)",
                (
                    source_id,
                    title,
                    author,
                    norm_key,
                    score,
                    genres_json,
                    release_date,
                    date_kind,
                    page_count,
                    description,
                ),
            )
            cid = int(cur.lastrowid)
            con.execute(
                "INSERT OR REPLACE INTO candidate_quality(candidate_id, quality_status) VALUES(?, 'accepted')",
                (cid,),
            )
            candidate_ids[title] = cid

    return {
        "scifi_source_id": scifi_source_id,
        "lit_source_id": lit_source_id,
        **candidate_ids,
    }


def test_digest_filter_preset_validation_and_persistence(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "digest-presets.db"))
    _seed_test_catalog()

    discover_preset, _, _ = mutate_saved_filter_presets(
        "add",
        name="Upcoming by read authors",
        view="discover",
        filters={
            "release_status": "upcoming",
            "author_familiarity": "read_authors",
        },
    )
    saved_preset, _, _ = mutate_saved_filter_presets(
        "add",
        name="Shortlist favorites",
        view="saved",
        filters={"tag": "weekend"},
    )
    assert discover_preset is not None
    assert saved_preset is not None

    with TestClient(main.app) as client:
        headers = authenticated_headers()

        # Empty string means all recommendations.
        res = client.put(
            "/api/digest/settings",
            headers=headers,
            json={
                "enabled": False,
                "channels": [],
                "day": 2,
                "time": "09:00",
                "timezone": "UTC",
                "minimum_score": 80,
                "maximum_books": 5,
                "only_new": True,
                "filter_preset_id": "",
                "app_url": "https://books.example.com",
            },
        )
        assert res.status_code == 200
        body = res.json()["digest"]
        assert body["filter_preset_id"] == ""
        assert body["filter_preset_name"] is None
        assert body["filter_preset_missing"] is False

        # Valid Discover preset succeeds and resolves preset name.
        res = client.put(
            "/api/digest/settings",
            headers=headers,
            json={
                "enabled": False,
                "channels": [],
                "day": 2,
                "time": "09:00",
                "timezone": "UTC",
                "minimum_score": 80,
                "maximum_books": 5,
                "only_new": True,
                "filter_preset_id": discover_preset["id"],
                "app_url": "https://books.example.com",
            },
        )
        assert res.status_code == 200
        body = res.json()["digest"]
        assert body["filter_preset_id"] == discover_preset["id"]
        assert body["filter_preset_name"] == "Upcoming by read authors"
        assert body["filter_preset_missing"] is False

        # Shortlist ("saved") preset is rejected.
        res = client.put(
            "/api/digest/settings",
            headers=headers,
            json={
                "enabled": False,
                "channels": [],
                "day": 2,
                "time": "09:00",
                "timezone": "UTC",
                "minimum_score": 80,
                "maximum_books": 5,
                "only_new": True,
                "filter_preset_id": saved_preset["id"],
                "app_url": "https://books.example.com",
            },
        )
        assert res.status_code == 400
        assert "Discover saved view" in res.json()["detail"]

        # Unknown preset ID is rejected.
        res = client.put(
            "/api/digest/settings",
            headers=headers,
            json={
                "enabled": False,
                "channels": [],
                "day": 2,
                "time": "09:00",
                "timezone": "UTC",
                "minimum_score": 80,
                "maximum_books": 5,
                "only_new": True,
                "filter_preset_id": "does-not-exist",
                "app_url": "https://books.example.com",
            },
        )
        assert res.status_code == 400


def test_digest_preview_and_send_apply_discover_facets_before_maximum_books(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "digest-facets.db"))
    ids = _seed_test_catalog()

    # Preset: upcoming + read_authors + standalone + Science Fiction + medium length + scifi source
    preset, _, _ = mutate_saved_filter_presets(
        "add",
        name="Upcoming standalone sci-fi",
        view="discover",
        filters={
            "release_status": "upcoming",
            "author_familiarity": "read_authors",
            "series_mode": "standalone",
            "genre": "Science Fiction",
            "exclude_genres": ["Horror"],
            "length": "medium",
            "published_after": 2025,
            "published_before": 2030,
            "source_id": ids["scifi_source_id"],
            "q": "captivity",
        },
    )
    assert preset is not None

    # Set maximum_books=1 even though higher-scoring candidates exist (Lantern of Ash=96,
    # Caliban's War=95, Translation State=94). Only "The Mercy of Gods" (score 92) passes all facets,
    # proving facets are applied BEFORE enforcing maximum_books.
    values = {
        **private_settings(),
        "digest_minimum_score": "80",
        "digest_maximum_books": "1",
        "digest_only_new": "1",
        "digest_filter_preset_id": str(preset["id"]),
        "digest_channels": "discord,email,webhook",
        "digest_webhook_format": "json",
        "digest_email_to": "reader@example.com",
        "digest_app_url": "https://books.example.com",
    }

    preview = digest.digest_preview(values)
    assert preview["filter_preset_id"] == preset["id"]
    assert preview["filter_preset_name"] == "Upcoming standalone sci-fi"
    assert preview["filter_preset_missing"] is False
    assert [item["title"] for item in preview["items"]] == ["The Mercy of Gods"]

    sent_discord: list[dict] = []
    sent_emails: list[tuple[str, str]] = []
    sent_webhooks: list[dict] = []

    async def fake_discord(_config, payload):
        sent_discord.append(payload)

    async def fake_email(_config, subject, body):
        sent_emails.append((subject, body))

    async def fake_webhook(_config, payload):
        sent_webhooks.append(payload)

    monkeypatch.setattr(digest, "_send_discord", fake_discord)
    monkeypatch.setattr(digest, "_send_email", fake_email)
    monkeypatch.setattr(digest, "_send_webhook", fake_webhook)

    result = asyncio.run(digest.send_digest(values))
    assert result["status"] == "sent"
    assert result["items"] == 1

    # Outbound headers include the saved view name.
    assert "Bookward · Upcoming standalone sci-fi" in sent_discord[0]["content"]
    assert "The Mercy of Gods" in sent_discord[0]["content"]
    assert "Lantern of Ash" not in sent_discord[0]["content"]

    assert sent_emails[0][0].startswith("Bookward · Upcoming standalone sci-fi:")
    assert "Bookward · Upcoming standalone sci-fi" in sent_emails[0][1]

    assert sent_webhooks[0]["title"].startswith(
        "Bookward (Upcoming standalone sci-fi):"
    )
    assert sent_webhooks[0]["body"]["filter_preset_id"] == preset["id"]
    assert (
        sent_webhooks[0]["body"]["filter_preset_name"]
        == "Upcoming standalone sci-fi"
    )
    assert [b["title"] for b in sent_webhooks[0]["body"]["books"]] == [
        "The Mercy of Gods"
    ]


def test_digest_started_series_and_new_authors_facets(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "digest-series.db"))
    _seed_test_catalog()

    started_preset, _, _ = mutate_saved_filter_presets(
        "add",
        name="Series continuations",
        view="discover",
        filters={"series_mode": "started_series"},
    )
    new_authors_preset, _, _ = mutate_saved_filter_presets(
        "add",
        name="New voices",
        view="discover",
        filters={"author_familiarity": "new_authors", "exclude_genres": ["Horror"]},
    )
    assert started_preset is not None
    assert new_authors_preset is not None

    started_preview = digest.digest_preview(
        {
            **private_settings(),
            "digest_minimum_score": "80",
            "digest_maximum_books": "5",
            "digest_filter_preset_id": str(started_preset["id"]),
        }
    )
    assert [item["title"] for item in started_preview["items"]] == [
        "Caliban's War (The Expanse, #2)"
    ]

    new_authors_preview = digest.digest_preview(
        {
            **private_settings(),
            "digest_minimum_score": "80",
            "digest_maximum_books": "5",
            "digest_filter_preset_id": str(new_authors_preset["id"]),
        }
    )
    # Lantern of Ash is excluded because it has Horror; Harbor of Glass remains.
    assert [item["title"] for item in new_authors_preview["items"]] == [
        "Harbor of Glass"
    ]


def test_deleted_preset_falls_back_safely_in_settings_preview_and_scheduler(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "digest-deleted-preset.db"))
    _seed_test_catalog()

    preset, _, _ = mutate_saved_filter_presets(
        "add",
        name="Temporary view",
        view="discover",
        filters={"genre": "Mystery"},
    )
    assert preset is not None
    preset_id = str(preset["id"])

    with transaction() as con:
        con.execute(
            "INSERT OR REPLACE INTO settings(key, value) VALUES('digest_filter_preset_id', ?)",
            (preset_id,),
        )
        con.execute(
            "INSERT OR REPLACE INTO settings(key, value) VALUES('digest_enabled', '1')"
        )
        con.execute(
            "INSERT OR REPLACE INTO settings(key, value) VALUES('digest_channels', 'discord')"
        )
        con.execute(
            "INSERT OR REPLACE INTO settings(key, value) VALUES('digest_minimum_score', '80')"
        )
        con.execute(
            "INSERT OR REPLACE INTO settings(key, value) VALUES('digest_maximum_books', '2')"
        )

    # Delete the saved preset while the digest still references it.
    _, _, changed = mutate_saved_filter_presets("delete", preset_id=preset_id)
    assert changed is True

    current = private_settings()
    safe = digest.safe_digest_settings(current)
    assert safe["filter_preset_id"] == preset_id
    assert safe["filter_preset_name"] is None
    assert safe["filter_preset_missing"] is True

    # Preview falls back safely to all recommendations (top 2 by score).
    preview = digest.digest_preview(current)
    assert preview["filter_preset_missing"] is True
    assert preview["filter_preset_name"] is None
    assert preview["count"] == 2
    assert [item["title"] for item in preview["items"]] == [
        "Lantern of Ash",
        "Caliban's War (The Expanse, #2)",
    ]

    # Scheduled automatic run succeeds safely without crashing and uses default heading.
    sent_discord: list[dict] = []

    async def fake_discord(_config, payload):
        sent_discord.append(payload)

    monkeypatch.setattr(digest, "_send_discord", fake_discord)
    result = asyncio.run(digest.send_digest(current, automatic=True))
    assert result["status"] == "sent"
    assert result["items"] == 2
    assert "Bookward · new recommendations" in sent_discord[0]["content"]
    assert row("SELECT value FROM settings WHERE key='digest_last_period'") is not None


def test_preset_scoped_digest_excludes_suppressed_shelf_items(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "digest-preset-suppressed.db"))
    _seed_test_catalog()

    scifi_preset, _, _ = mutate_saved_filter_presets(
        "add",
        name="Science Fiction picks",
        view="discover",
        filters={"genre": "Science Fiction"},
    )
    assert scifi_preset is not None

    with transaction() as con:
        # Caliban's War (95) -> currently-reading (suppressed)
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf, source, title, author) "
            "VALUES('currently-reading', 'goodreads_csv', ?, ?)",
            ("Caliban's War (The Expanse, #2)", "James S. A. Corey"),
        )
        # Translation State (94) -> did-not-finish (suppressed)
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf, source, title, author) "
            "VALUES('did-not-finish', 'storygraph_csv', ?, ?)",
            ("Translation State", "Ann Leckie"),
        )
        # The Mercy of Gods (92) -> to-read (eligible)
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf, source, title, author) "
            "VALUES('to-read', 'goodreads_csv', ?, ?)",
            ("The Mercy of Gods", "James S. A. Corey"),
        )

    values = {
        **private_settings(),
        "digest_minimum_score": "80",
        "digest_maximum_books": "1",
        "digest_only_new": "1",
        "digest_filter_preset_id": str(scifi_preset["id"]),
        "digest_channels": "discord",
        "digest_app_url": "https://books.example.com",
    }

    preview = digest.digest_preview(values)
    assert [item["title"] for item in preview["items"]] == ["The Mercy of Gods"]

    sent_discord: list[dict] = []

    async def fake_discord(_config, payload):
        sent_discord.append(payload)

    monkeypatch.setattr(digest, "_send_discord", fake_discord)
    result = asyncio.run(digest.send_digest(values))
    assert result["status"] == "sent"
    assert result["items"] == 1
    assert "The Mercy of Gods" in sent_discord[0]["content"]
    assert "Caliban's War" not in sent_discord[0]["content"]
    assert "Translation State" not in sent_discord[0]["content"]


def test_digest_rejects_nonempty_semantic_preset_and_keeps_literal_presets_working(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "digest-semantic-presets.db"))
    _seed_test_catalog()

    semantic_preset, _, _ = mutate_saved_filter_presets(
        "add",
        name="Semantic space thriller",
        view="discover",
        filters={
            "q": "captivity",
            "search_mode": "semantic",
            "genre": "Science Fiction",
        },
    )
    semantic_empty_q_preset, _, _ = mutate_saved_filter_presets(
        "add",
        name="Semantic empty query",
        view="discover",
        filters={
            "q": "",
            "search_mode": "semantic",
            "genre": "Mystery",
        },
    )
    literal_preset, _, _ = mutate_saved_filter_presets(
        "add",
        name="Literal captivity",
        view="discover",
        filters={
            "q": "captivity",
            "search_mode": "literal",
            "genre": "Science Fiction",
        },
    )
    assert semantic_preset is not None
    assert semantic_empty_q_preset is not None
    assert literal_preset is not None

    with TestClient(main.app) as client:
        headers = authenticated_headers()

        # Nonempty semantic preset is rejected with HTTP 400.
        res = client.put(
            "/api/digest/settings",
            headers=headers,
            json={
                "enabled": False,
                "channels": [],
                "day": 2,
                "time": "09:00",
                "timezone": "UTC",
                "minimum_score": 80,
                "maximum_books": 5,
                "only_new": True,
                "filter_preset_id": semantic_preset["id"],
                "app_url": "https://books.example.com",
            },
        )
        assert res.status_code == 400
        assert "semantic search" in res.json()["detail"].lower()

        # Semantic mode with empty q is allowed (no search query to diverge).
        res = client.put(
            "/api/digest/settings",
            headers=headers,
            json={
                "enabled": False,
                "channels": [],
                "day": 2,
                "time": "09:00",
                "timezone": "UTC",
                "minimum_score": 80,
                "maximum_books": 5,
                "only_new": True,
                "filter_preset_id": semantic_empty_q_preset["id"],
                "app_url": "https://books.example.com",
            },
        )
        assert res.status_code == 200
        assert res.json()["digest"]["filter_preset_id"] == semantic_empty_q_preset["id"]
        assert [item["title"] for item in digest.digest_preview(private_settings())["items"]] == [
            "Harbor of Glass"
        ]

        # Literal preset with nonempty q continues to work end-to-end.
        res = client.put(
            "/api/digest/settings",
            headers=headers,
            json={
                "enabled": False,
                "channels": [],
                "day": 2,
                "time": "09:00",
                "timezone": "UTC",
                "minimum_score": 80,
                "maximum_books": 5,
                "only_new": True,
                "filter_preset_id": literal_preset["id"],
                "app_url": "https://books.example.com",
            },
        )
        assert res.status_code == 200
        body = res.json()["digest"]
        assert body["filter_preset_id"] == literal_preset["id"]
        assert body["filter_preset_name"] == "Literal captivity"
        assert body["filter_preset_missing"] is False
        preview = digest.digest_preview(private_settings())
        assert [item["title"] for item in preview["items"]] == ["The Mercy of Gods"]


def test_edited_selected_preset_becoming_semantic_is_rejected_and_falls_back_safely(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "digest-edited-semantic.db"))
    _seed_test_catalog()

    literal_preset, _, _ = mutate_saved_filter_presets(
        "add",
        name="Space picks",
        view="discover",
        filters={
            "q": "captivity",
            "search_mode": "literal",
            "genre": "Science Fiction",
        },
    )
    assert literal_preset is not None
    preset_id = str(literal_preset["id"])

    with TestClient(main.app) as client:
        headers = authenticated_headers()
        res = client.put(
            "/api/digest/settings",
            headers=headers,
            json={
                "enabled": False,
                "channels": [],
                "day": 2,
                "time": "09:00",
                "timezone": "UTC",
                "minimum_score": 80,
                "maximum_books": 2,
                "only_new": True,
                "filter_preset_id": preset_id,
                "app_url": "https://books.example.com",
            },
        )
        assert res.status_code == 200
        assert [item["title"] for item in digest.digest_preview(private_settings())["items"]] == [
            "The Mercy of Gods"
        ]

        # Edit the already-selected preset to use semantic search with a nonempty query.
        edited = save_saved_filter_presets(
            [
                {
                    "id": preset_id,
                    "name": "Space picks",
                    "view": "discover",
                    "filters": {
                        "q": "captivity",
                        "search_mode": "semantic",
                        "genre": "Science Fiction",
                    },
                }
            ]
        )
        assert edited[0]["id"] == preset_id

        # Re-saving digest settings with the now-semantic preset is rejected.
        res = client.put(
            "/api/digest/settings",
            headers=headers,
            json={
                "enabled": False,
                "channels": [],
                "day": 3,
                "time": "09:00",
                "timezone": "UTC",
                "minimum_score": 80,
                "maximum_books": 2,
                "only_new": True,
                "filter_preset_id": preset_id,
                "app_url": "https://books.example.com",
            },
        )
        assert res.status_code == 400
        assert "semantic search" in res.json()["detail"].lower()

    # Settings, preview, and scheduled delivery never silently apply q literally.
    with transaction() as con:
        con.execute(
            "INSERT OR REPLACE INTO settings(key, value) VALUES('digest_enabled', '1')"
        )
        con.execute(
            "INSERT OR REPLACE INTO settings(key, value) VALUES('digest_channels', 'discord')"
        )

    current = private_settings()
    safe = digest.safe_digest_settings(current)
    assert safe["filter_preset_id"] == preset_id
    assert safe["filter_preset_name"] is None
    assert safe["filter_preset_missing"] is True

    preview = digest.digest_preview(current)
    assert preview["filter_preset_missing"] is True
    assert preview["filter_preset_name"] is None
    assert [item["title"] for item in preview["items"]] == [
        "Lantern of Ash",
        "Caliban's War (The Expanse, #2)",
    ]

    with pytest.raises(ValueError, match="semantic search"):
        digest._candidate_rows(digest.digest_config(current), preset=edited[0])

    sent_discord: list[dict] = []

    async def fake_discord(_config, payload):
        sent_discord.append(payload)

    monkeypatch.setattr(digest, "_send_discord", fake_discord)
    result = asyncio.run(digest.send_digest(current, automatic=True))
    assert result["status"] == "sent"
    assert result["items"] == 2
    assert "Bookward · new recommendations" in sent_discord[0]["content"]
    assert "Bookward · Space picks" not in sent_discord[0]["content"]
