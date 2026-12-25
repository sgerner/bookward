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

    async def fake_email(_config, subject, body, _html=None):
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


def test_source_filtered_digest_includes_secondary_source_candidates_and_matches_discover(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "digest-secondary-source.db"))
    ids = _seed_test_catalog()
    mercy_id = ids["The Mercy of Gods"]
    scifi_id = ids["scifi_source_id"]
    lit_id = ids["lit_source_id"]

    with transaction() as con:
        con.execute("UPDATE sources SET weight=2.0 WHERE id=?", (scifi_id,))
        con.execute("UPDATE sources SET weight=1.0 WHERE id=?", (lit_id,))
        con.execute(
            "UPDATE candidates SET source_url=?, explanation=? WHERE id=?",
            (
                "https://example.com/scifi/mercy",
                json.dumps(["From Sci-Fi Feed"]),
                mercy_id,
            ),
        )
        con.execute(
            "INSERT OR IGNORE INTO candidate_sources(candidate_id, source_id, source_url) "
            "VALUES(?, ?, ?)",
            (mercy_id, scifi_id, "https://example.com/scifi/mercy"),
        )
        con.execute(
            "INSERT OR IGNORE INTO candidate_sources(candidate_id, source_id, source_url) "
            "VALUES(?, ?, ?)",
            (mercy_id, lit_id, "https://example.com/lit/mercy"),
        )

    lit_preset, _, _ = mutate_saved_filter_presets(
        "add",
        name="Literary Feed picks",
        view="discover",
        filters={"source_id": lit_id},
    )
    assert lit_preset is not None

    base_values = {
        **private_settings(),
        "digest_minimum_score": "80",
        "digest_maximum_books": "10",
        "digest_only_new": "1",
        "digest_channels": "discord,webhook",
        "digest_webhook_format": "json",
        "digest_app_url": "https://books.example.com",
    }

    # Without a source_id filter, the higher-priority primary source remains attributed.
    unfiltered_preview = digest.digest_preview(base_values)
    unfiltered_mercy = next(
        item for item in unfiltered_preview["items"] if int(item["id"]) == mercy_id
    )
    assert int(unfiltered_mercy["source_id"]) == scifi_id
    assert unfiltered_mercy["source_name"] == "Sci-Fi Feed"

    # With a saved view scoped to the secondary source, the shared candidate is included
    # with the secondary source's attribution.
    scoped_values = {
        **base_values,
        "digest_filter_preset_id": str(lit_preset["id"]),
    }
    preview = digest.digest_preview(scoped_values)
    preview_titles = [item["title"] for item in preview["items"]]
    assert preview_titles == [
        "Lantern of Ash",
        "The Mercy of Gods",
        "Harbor of Glass",
    ]
    preview_mercy = next(
        item for item in preview["items"] if int(item["id"]) == mercy_id
    )
    assert int(preview_mercy["source_id"]) == lit_id
    assert preview_mercy["source_name"] == "Literary Feed"
    assert preview_mercy["source_url"] == "https://example.com/lit/mercy"
    assert "From Literary Feed" in preview_mercy["explanation"]
    assert "From Sci-Fi Feed" not in preview_mercy["explanation"]

    # Parity with Discover (/api/recommendations?source_id=...).
    with TestClient(main.app) as client:
        res = client.get(
            f"/api/recommendations?source_id={lit_id}",
            headers=authenticated_headers(),
        )
        assert res.status_code == 200
        discover_items = res.json()
    assert [item["title"] for item in discover_items] == preview_titles
    discover_mercy = next(
        item for item in discover_items if int(item["id"]) == mercy_id
    )
    assert int(discover_mercy["source_id"]) == lit_id
    assert discover_mercy["source_name"] == "Literary Feed"
    assert discover_mercy["source_url"] == "https://example.com/lit/mercy"

    # Outbound digest deliveries preserve secondary source attribution.
    sent_discord: list[dict] = []
    sent_webhooks: list[dict] = []

    async def fake_discord(_config, payload):
        sent_discord.append(payload)

    async def fake_webhook(_config, payload):
        sent_webhooks.append(payload)

    monkeypatch.setattr(digest, "_send_discord", fake_discord)
    monkeypatch.setattr(digest, "_send_webhook", fake_webhook)

    result = asyncio.run(digest.send_digest(scoped_values))
    assert result["status"] == "sent"
    assert result["items"] == 3
    assert "The Mercy of Gods" in sent_discord[0]["content"]
    assert "From Literary Feed" in sent_discord[0]["content"]
    assert "From Sci-Fi Feed" not in sent_discord[0]["content"]

    webhook_books = {b["title"]: b for b in sent_webhooks[0]["body"]["books"]}
    assert webhook_books["The Mercy of Gods"]["source_name"] == "Literary Feed"
    assert webhook_books["The Mercy of Gods"]["reason"] == "From Literary Feed"


def test_source_filtered_digest_excludes_disabled_or_filter_rejected_secondary_sources(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "digest-secondary-excluded.db"))
    ids = _seed_test_catalog()
    mercy_id = ids["The Mercy of Gods"]
    scifi_id = ids["scifi_source_id"]

    with transaction() as con:
        cur = con.execute(
            "INSERT INTO sources(name, url, enabled, weight) VALUES(?, ?, 0, 1.0)",
            ("Disabled Secondary", "https://example.com/disabled.xml"),
        )
        disabled_source_id = int(cur.lastrowid)
        cur = con.execute(
            "INSERT INTO sources(name, url, enabled, weight, filters) VALUES(?, ?, 1, 1.0, ?)",
            (
                "Mystery-Only Secondary",
                "https://example.com/mystery-only.xml",
                json.dumps({"include_genres": ["Mystery"]}),
            ),
        )
        filtered_source_id = int(cur.lastrowid)

        for sid, url in (
            (scifi_id, "https://example.com/scifi/mercy"),
            (disabled_source_id, "https://example.com/disabled/mercy"),
            (filtered_source_id, "https://example.com/mystery/mercy"),
        ):
            con.execute(
                "INSERT OR IGNORE INTO candidate_sources(candidate_id, source_id, source_url) "
                "VALUES(?, ?, ?)",
                (mercy_id, sid, url),
            )

    disabled_preset, _, _ = mutate_saved_filter_presets(
        "add",
        name="Disabled feed view",
        view="discover",
        filters={"source_id": disabled_source_id},
    )
    filtered_preset, _, _ = mutate_saved_filter_presets(
        "add",
        name="Mystery-only feed view",
        view="discover",
        filters={"source_id": filtered_source_id},
    )
    assert disabled_preset is not None
    assert filtered_preset is not None

    base_values = {
        **private_settings(),
        "digest_minimum_score": "80",
        "digest_maximum_books": "10",
        "digest_only_new": "1",
    }

    disabled_preview = digest.digest_preview(
        {**base_values, "digest_filter_preset_id": str(disabled_preset["id"])}
    )
    assert disabled_preview["items"] == []

    filtered_preview = digest.digest_preview(
        {**base_values, "digest_filter_preset_id": str(filtered_preset["id"])}
    )
    assert filtered_preview["items"] == []

    # Boolean source_id values must be rejected rather than coerced to int(True) == 1.
    assert digest._preset_source_id({"source_id": True}) is None
    assert digest._preset_source_id({"source_id": False}) is None
    assert digest._preset_source_id({"source_id": scifi_id}) == scifi_id


def test_source_filtered_digest_multi_channel_retry_preserves_secondary_attribution_and_fallback(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "digest-secondary-retry.db"))
    ids = _seed_test_catalog()
    mercy_id = ids["The Mercy of Gods"]
    scifi_id = ids["scifi_source_id"]
    lit_id = ids["lit_source_id"]

    with transaction() as con:
        con.execute("UPDATE sources SET weight=2.0 WHERE id=?", (scifi_id,))
        con.execute("UPDATE sources SET weight=1.0 WHERE id=?", (lit_id,))
        con.execute(
            "UPDATE candidates SET source_url=?, explanation=? WHERE id=?",
            (
                "https://example.com/scifi/mercy",
                json.dumps(["From Sci-Fi Feed"]),
                mercy_id,
            ),
        )
        con.execute(
            "INSERT OR IGNORE INTO candidate_sources(candidate_id, source_id, source_url) "
            "VALUES(?, ?, ?)",
            (mercy_id, scifi_id, "https://example.com/scifi/mercy"),
        )
        con.execute(
            "INSERT OR IGNORE INTO candidate_sources(candidate_id, source_id, source_url) "
            "VALUES(?, ?, ?)",
            (mercy_id, lit_id, "https://example.com/lit/mercy"),
        )

    preset, _, _ = mutate_saved_filter_presets(
        "add",
        name="Literary Sci-Fi crossover",
        view="discover",
        filters={"source_id": lit_id, "genre": "Science Fiction"},
    )
    assert preset is not None

    values = {
        **private_settings(),
        "digest_minimum_score": "80",
        "digest_maximum_books": "5",
        "digest_only_new": "1",
        "digest_filter_preset_id": str(preset["id"]),
        "digest_channels": "discord,webhook",
        "digest_webhook_format": "json",
        "digest_app_url": "https://books.example.com",
    }

    sent_discord: list[dict] = []
    sent_webhooks: list[dict] = []
    webhook_should_fail = True

    async def fake_discord(_config, payload):
        sent_discord.append(payload)

    async def fake_webhook(_config, payload):
        if webhook_should_fail:
            raise RuntimeError("temporary webhook outage")
        sent_webhooks.append(payload)

    monkeypatch.setattr(digest, "_send_discord", fake_discord)
    monkeypatch.setattr(digest, "_send_webhook", fake_webhook)

    # First attempt: Discord succeeds, webhook fails.
    first_result = asyncio.run(digest.send_digest(values))
    assert first_result["status"] == "failed"
    assert len(sent_discord) == 1
    assert len(sent_webhooks) == 0
    assert "From Literary Feed" in sent_discord[0]["content"]

    # Retry: only webhook runs, and it preserves secondary source attribution.
    webhook_should_fail = False
    retry_result = asyncio.run(digest.send_digest(values))
    assert retry_result["status"] == "sent"
    assert len(sent_discord) == 1
    assert len(sent_webhooks) == 1
    retried_book = sent_webhooks[0]["body"]["books"][0]
    assert retried_book["title"] == "The Mercy of Gods"
    assert retried_book["source_name"] == "Literary Feed"
    assert retried_book["reason"] == "From Literary Feed"

    # Fallback edge case: if the preset source is disabled after the first channel
    # succeeded, retrying the remaining channel still delivers the reloaded candidate.
    with transaction() as con:
        con.execute("DELETE FROM notification_deliveries")
        con.execute("DELETE FROM digest_items")

    sent_discord.clear()
    sent_webhooks.clear()
    webhook_should_fail = True
    partial = asyncio.run(digest.send_digest(values))
    assert partial["status"] == "failed"
    assert len(sent_discord) == 1

    with transaction() as con:
        con.execute("UPDATE sources SET enabled=0 WHERE id=?", (lit_id,))

    webhook_should_fail = False
    fallback_retry = asyncio.run(digest.send_digest(values))
    assert fallback_retry["status"] == "sent"
    assert fallback_retry["items"] == 1
    assert len(sent_webhooks) == 1
    assert sent_webhooks[0]["body"]["books"][0]["title"] == "The Mercy of Gods"



def test_digest_release_asc_sorts_before_maximum_books_truncation(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "digest-release-asc.db"))
    ids = _seed_test_catalog()

    # Add an imminent release with a lower score (85) and a far-future release with the
    # highest score (99), plus an undated high-scoring book (98) and a duplicate of the
    # imminent release with a higher score (88) so deduplication keeps the highest-scored
    # duplicate before sorting by release date.
    with transaction() as con:
        extra_candidates = [
            (
                ids["scifi_source_id"],
                "Far Future Flagship",
                "Zara Future",
                "far-future-flagship::zara-future",
                99.0,
                json.dumps(["Science Fiction"]),
                "2031-11-15",
                "day",
                410,
                "High-scoring far-future release.",
            ),
            (
                ids["lit_source_id"],
                "Undated High Score",
                "Noel Undated",
                "undated-high-score::noel-undated",
                98.0,
                json.dumps(["Fantasy"]),
                "",
                "source",
                320,
                "High-scoring undated book.",
            ),
            (
                ids["scifi_source_id"],
                "Soonest Arrival",
                "Avery Early",
                "soonest-arrival-1::avery-early",
                85.0,
                json.dumps(["Science Fiction"]),
                "2027-02-10",
                "day",
                300,
                "Lower-scoring duplicate of imminent release.",
            ),
            (
                ids["lit_source_id"],
                "Soonest Arrival",
                "Avery Early",
                "soonest-arrival-2::avery-early",
                88.0,
                json.dumps(["Science Fiction"]),
                "2027-02-10",
                "day",
                300,
                "Higher-scoring duplicate of imminent release.",
            ),
            (
                ids["lit_source_id"],
                "Spring Release",
                "Morgan Spring",
                "spring-release::morgan-spring",
                86.0,
                json.dumps(["Fantasy"]),
                "2027-04",
                "month",
                290,
                "Month-only upcoming release.",
            ),
        ]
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
        ) in extra_candidates:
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
            con.execute(
                "INSERT OR REPLACE INTO candidate_quality(candidate_id, quality_status) VALUES(?, 'accepted')",
                (int(cur.lastrowid),),
            )

    preset, _, _ = mutate_saved_filter_presets(
        "add",
        name="Soonest upcoming",
        view="discover",
        filters={
            "release_status": "upcoming",
            "sort": "release_asc",
        },
    )
    assert preset is not None

    values = {
        **private_settings(),
        "digest_minimum_score": "80",
        "digest_maximum_books": "3",
        "digest_only_new": "1",
        "digest_filter_preset_id": str(preset["id"]),
        "digest_channels": "discord,email,webhook",
        "digest_webhook_format": "json",
        "digest_email_to": "reader@example.com",
        "digest_app_url": "https://books.example.com",
    }

    expected_titles = [
        "Soonest Arrival",
        "Spring Release",
        "Caliban's War (The Expanse, #2)",
    ]

    preview = digest.digest_preview(values)
    assert [item["title"] for item in preview["items"]] == expected_titles
    # Highest-scored duplicate won deduplication before release_asc sorting.
    assert preview["items"][0]["score"] == 88.0

    sent_discord: list[dict] = []
    sent_emails: list[tuple[str, str]] = []
    sent_webhooks: list[dict] = []

    async def fake_discord(_config, payload):
        sent_discord.append(payload)

    async def fake_email(_config, subject, body, _html=None):
        sent_emails.append((subject, body))

    async def fake_webhook(_config, payload):
        sent_webhooks.append(payload)

    monkeypatch.setattr(digest, "_send_discord", fake_discord)
    monkeypatch.setattr(digest, "_send_email", fake_email)
    monkeypatch.setattr(digest, "_send_webhook", fake_webhook)

    result = asyncio.run(digest.send_digest(values))
    assert result["status"] == "sent"
    assert result["items"] == 3

    assert [b["title"] for b in sent_webhooks[0]["body"]["books"]] == expected_titles
    discord_content = sent_discord[0]["content"]
    assert (
        discord_content.index(expected_titles[0])
        < discord_content.index(expected_titles[1])
        < discord_content.index(expected_titles[2])
    )
    email_body = sent_emails[0][1]
    assert (
        email_body.index(expected_titles[0])
        < email_body.index(expected_titles[1])
        < email_body.index(expected_titles[2])
    )
    assert "Far Future Flagship" not in discord_content
    assert "Undated High Score" not in discord_content


def test_digest_multi_channel_retry_preserves_release_asc_candidate_order(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "digest-retry-order.db"))
    _seed_test_catalog()

    # Upcoming candidates in _seed_test_catalog():
    # - Caliban's War: 2028-05-01, score 95
    # - Lantern of Ash: 2028-06-20, score 96
    # - The Mercy of Gods: 2028-08-15, score 92
    # In release_asc order: Caliban's War (95), Lantern of Ash (96), The Mercy of Gods (92).
    # In score DESC order, Lantern of Ash (96) would come first instead.
    preset, _, _ = mutate_saved_filter_presets(
        "add",
        name="Upcoming by release date",
        view="discover",
        filters={
            "release_status": "upcoming",
            "sort": "release_asc",
        },
    )
    assert preset is not None

    values = {
        **private_settings(),
        "digest_minimum_score": "80",
        "digest_maximum_books": "3",
        "digest_only_new": "1",
        "digest_filter_preset_id": str(preset["id"]),
        "digest_channels": "discord,webhook",
        "digest_webhook_format": "json",
        "digest_app_url": "https://books.example.com",
    }

    expected_titles = [
        "Caliban's War (The Expanse, #2)",
        "Lantern of Ash",
        "The Mercy of Gods",
    ]

    sent_discord: list[dict] = []
    sent_webhooks: list[dict] = []
    webhook_should_fail = True

    async def fake_discord(_config, payload):
        sent_discord.append(payload)

    async def fake_webhook(_config, payload):
        if webhook_should_fail:
            raise RuntimeError("temporary webhook outage")
        sent_webhooks.append(payload)

    monkeypatch.setattr(digest, "_send_discord", fake_discord)
    monkeypatch.setattr(digest, "_send_webhook", fake_webhook)

    first_attempt = asyncio.run(digest.send_digest(values))
    assert first_attempt["status"] == "failed"
    assert len(sent_discord) == 1
    assert len(sent_webhooks) == 0

    discord_delivery = row(
        "SELECT candidate_ids FROM notification_deliveries WHERE channel='discord'"
    )
    assert discord_delivery is not None
    stored_ids = json.loads(discord_delivery["candidate_ids"])
    assert len(stored_ids) == 3

    # Retry now that the webhook channel is healthy; only webhook should be sent and
    # it must receive the exact candidate_ids order recorded on the initial attempt.
    webhook_should_fail = False
    retry_attempt = asyncio.run(digest.send_digest(values))
    assert retry_attempt["status"] == "sent"
    assert len(sent_discord) == 1
    assert len(sent_webhooks) == 1

    retried_books = sent_webhooks[0]["body"]["books"]
    assert [b["title"] for b in retried_books] == expected_titles
    assert [int(b["id"]) for b in retried_books] == stored_ids


def test_digest_retry_skips_missing_candidate_ids_without_error(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "digest-retry-missing.db"))
    ids = _seed_test_catalog()

    preset, _, _ = mutate_saved_filter_presets(
        "add",
        name="Upcoming by release date",
        view="discover",
        filters={
            "release_status": "upcoming",
            "sort": "release_asc",
        },
    )
    assert preset is not None

    values = {
        **private_settings(),
        "digest_minimum_score": "80",
        "digest_maximum_books": "3",
        "digest_only_new": "1",
        "digest_filter_preset_id": str(preset["id"]),
        "digest_channels": "discord,webhook",
        "digest_webhook_format": "json",
        "digest_app_url": "https://books.example.com",
    }

    sent_webhooks: list[dict] = []
    webhook_should_fail = True

    async def fake_discord(_config, _payload):
        return None

    async def fake_webhook(_config, payload):
        if webhook_should_fail:
            raise RuntimeError("temporary webhook outage")
        sent_webhooks.append(payload)

    monkeypatch.setattr(digest, "_send_discord", fake_discord)
    monkeypatch.setattr(digest, "_send_webhook", fake_webhook)

    first_attempt = asyncio.run(digest.send_digest(values))
    assert first_attempt["status"] == "failed"

    # Delete the middle candidate ("Lantern of Ash") before retrying.
    with transaction() as con:
        con.execute("DELETE FROM candidates WHERE id=?", (ids["Lantern of Ash"],))

    webhook_should_fail = False
    retry_attempt = asyncio.run(digest.send_digest(values))
    assert retry_attempt["status"] == "sent"
    assert [b["title"] for b in sent_webhooks[0]["body"]["books"]] == [
        "Caliban's War (The Expanse, #2)",
        "The Mercy of Gods",
    ]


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


def test_digest_contrast_sorts_before_maximum_books_truncation(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "digest-contrast.db"))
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
            ("Biography Feed", "https://example.com/bio.xml"),
        )
        bio_source_id = int(cur.lastrowid)

        # Build a strong Science Fiction / Space Opera / 2020s / English / fast-paced reading rut.
        for idx in range(5):
            r_cur = con.execute(
                "INSERT INTO reads("
                "source, title, author, rating, read_at, moods, pace, original_language, country"
                ") VALUES('manual', ?, ?, 5, ?, ?, 'fast', 'en', 'United States')",
                (
                    f"Space Rut Book {idx + 1}",
                    f"Rut Author {idx + 1}",
                    f"2025-01-0{idx + 1}",
                    json.dumps(["adventurous", "tense"]),
                ),
            )
            read_id = int(r_cur.lastrowid)
            con.execute(
                "INSERT INTO read_metadata("
                "read_id, verified_work_id, identity_hash, genres, release_date"
                ") VALUES(?, ?, ?, ?, ?)",
                (
                    read_id,
                    f"ol:OL{read_id}W",
                    f"hash-{read_id}",
                    json.dumps(["Science Fiction", "Space Opera"]),
                    "2023-05-01",
                ),
            )

        candidates = [
            (
                scifi_source_id,
                "In-Rut Space Opera",
                "Nova Comfort",
                "in-rut-space-opera::nova-comfort",
                95.0,
                json.dumps(["Science Fiction", "Space Opera"]),
                json.dumps(["Matches your favorite genre"]),
                "2024-06-01",
                "day",
                420,
                "High-scoring comfort-zone space opera.",
                json.dumps(["adventurous", "tense"]),
                "fast",
                "en",
                "United States",
            ),
            (
                scifi_source_id,
                "Second In-Rut Space Opera",
                "Orion Comfort",
                "second-in-rut-space-opera::orion-comfort",
                94.0,
                json.dumps(["Science Fiction", "Space Opera"]),
                json.dumps(["Matches your favorite genre"]),
                "2025-02-01",
                "day",
                390,
                "Another high-scoring comfort-zone space opera.",
                json.dumps(["adventurous"]),
                "fast",
                "en",
                "United States",
            ),
            (
                bio_source_id,
                "Out-of-Rut Biography",
                "Haruki Stretch",
                "out-of-rut-biography::haruki-stretch",
                72.0,
                json.dumps(["Biography", "History"]),
                json.dumps(["Well-reviewed literary biography"]),
                "1968-09-15",
                "day",
                310,
                "Reflective 1960s biography translated from Japanese.",
                json.dumps(["reflective"]),
                "slow",
                "ja",
                "Japan",
            ),
        ]
        for (
            source_id,
            title,
            author,
            norm_key,
            score,
            genres_json,
            explanation_json,
            release_date,
            date_kind,
            page_count,
            description,
            moods_json,
            pace,
            original_language,
            country,
        ) in candidates:
            cur = con.execute(
                "INSERT INTO candidates("
                "source_id, title, author, normalized_key, score, status, genres, "
                "explanation, release_date, date_kind, page_count, description, "
                "moods, pace, original_language, country"
                ") VALUES(?, ?, ?, ?, ?, 'recommended', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    source_id,
                    title,
                    author,
                    norm_key,
                    score,
                    genres_json,
                    explanation_json,
                    release_date,
                    date_kind,
                    page_count,
                    description,
                    moods_json,
                    pace,
                    original_language,
                    country,
                ),
            )
            con.execute(
                "INSERT OR REPLACE INTO candidate_quality(candidate_id, quality_status) VALUES(?, 'accepted')",
                (int(cur.lastrowid),),
            )

    preset, _, _ = mutate_saved_filter_presets(
        "add",
        name="Outside my rut",
        view="discover",
        filters={"sort": "contrast"},
    )
    assert preset is not None

    values = {
        **private_settings(),
        "digest_minimum_score": "70",
        "digest_maximum_books": "1",
        "digest_only_new": "1",
        "digest_filter_preset_id": str(preset["id"]),
        "digest_channels": "discord,email,webhook",
        "digest_webhook_format": "json",
        "digest_email_to": "reader@example.com",
        "digest_app_url": "https://books.example.com",
    }

    discover_items, *_ = main.tracked_recommendations_page(sort="contrast", limit=1)
    assert [item["title"] for item in discover_items] == ["Out-of-Rut Biography"]

    preview = digest.digest_preview(values)
    assert [item["title"] for item in preview["items"]] == ["Out-of-Rut Biography"]
    explanations = preview["items"][0]["explanation"]
    assert isinstance(explanations, list)
    assert len(explanations) >= 2
    assert "Well-reviewed literary biography" in explanations
    # At least one contrast reason should be prepended ahead of the stored explanation.
    assert explanations[0] != "Well-reviewed literary biography"

    sent_discord: list[dict] = []
    sent_emails: list[tuple[str, str]] = []
    sent_webhooks: list[dict] = []

    async def fake_discord(_config, payload):
        sent_discord.append(payload)

    async def fake_email(_config, subject, body, _html=None):
        sent_emails.append((subject, body))

    async def fake_webhook(_config, payload):
        sent_webhooks.append(payload)

    monkeypatch.setattr(digest, "_send_discord", fake_discord)
    monkeypatch.setattr(digest, "_send_email", fake_email)
    monkeypatch.setattr(digest, "_send_webhook", fake_webhook)

    result = asyncio.run(digest.send_digest(values))
    assert result["status"] == "sent"
    assert result["items"] == 1
    assert [b["title"] for b in sent_webhooks[0]["body"]["books"]] == [
        "Out-of-Rut Biography"
    ]
    assert "Out-of-Rut Biography" in sent_discord[0]["content"]
    assert "In-Rut Space Opera" not in sent_discord[0]["content"]
    assert "Out-of-Rut Biography" in sent_emails[0][1]
    assert "In-Rut Space Opera" not in sent_emails[0][1]


def test_digest_contrast_handles_empty_read_history_and_missing_read_metadata(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "digest-contrast-empty.db"))
    _seed_test_catalog()

    # Empty read history should fall back to catalog-level contrast diversity without error.
    with transaction() as con:
        con.execute("DELETE FROM reads")
        con.execute("DELETE FROM read_metadata")

    preset, _, _ = mutate_saved_filter_presets(
        "add",
        name="Contrast empty reads",
        view="discover",
        filters={"sort": "contrast"},
    )
    assert preset is not None

    values = {
        **private_settings(),
        "digest_minimum_score": "80",
        "digest_maximum_books": "2",
        "digest_only_new": "1",
        "digest_filter_preset_id": str(preset["id"]),
    }

    preview = digest.digest_preview(values)
    assert preview["count"] == 2
    assert len(preview["items"]) == 2
    assert all(isinstance(item["explanation"], list) for item in preview["items"])
    assert any(item["explanation"] for item in preview["items"])

    # Dropping read_metadata table with a read row present should also fall back cleanly.
    with transaction() as con:
        con.execute("DROP TABLE read_metadata")
        con.execute(
            "INSERT INTO reads(source, title, author, rating) VALUES('manual', ?, ?, 5)",
            ("Legacy Read", "Legacy Author"),
        )

    preview_without_metadata = digest.digest_preview(values)
    assert preview_without_metadata["count"] == 2
    assert len(preview_without_metadata["items"]) == 2

