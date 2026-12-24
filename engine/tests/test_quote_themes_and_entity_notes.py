"""Tests for quote theme tags, themed quote resurfacing, and author/series entity notes."""

from __future__ import annotations

import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

from afterword_engine import database, main, profiles
from afterword_engine.database import (
    LANGUAGE_COUNTRY_MIGRATION_VERSION,
    MIGRATIONS,
    QUOTE_TAGS_AND_ENTITY_NOTES_MIGRATION_VERSION,
    _LEGACY_PERSONAL_TABLES,
    connect,
    initialize,
    serialize_book_quote,
)
from auth_helpers import authenticated_headers


def _insert_read(title: str, author: str, *, rating: float | None = 5.0) -> int:
    with connect() as con:
        cursor = con.execute(
            "INSERT INTO reads (title, author, rating, source) VALUES (?, ?, ?, 'manual')",
            (title, author, rating),
        )
        con.commit()
        return int(cursor.lastrowid or 0)


def test_additive_migration_79_preserves_existing_quotes_and_creates_entity_notes(
    monkeypatch,
):
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "upgrade.db"
        monkeypatch.setattr(database.settings, "db", str(db_path))

        full_migrations = list(MIGRATIONS)
        pre_79_migrations = [
            (version, sql)
            for version, sql in full_migrations
            if version <= LANGUAGE_COUNTRY_MIGRATION_VERSION
        ]
        monkeypatch.setattr(database, "MIGRATIONS", pre_79_migrations)
        initialize(seed_demo=False)

        with connect() as con:
            cursor = con.execute(
                "INSERT INTO reads (title, author, rating, source) VALUES (?, ?, ?, 'manual')",
                ("The Left Hand of Darkness", "Ursula K. Le Guin", 5.0),
            )
            read_id = int(cursor.lastrowid or 0)
            con.execute(
                "INSERT INTO book_quotes (read_id, quote_text, note) VALUES (?, ?, ?)",
                (read_id, "Light is the left hand of darkness.", "Opening line"),
            )
            con.commit()

        monkeypatch.setattr(database, "MIGRATIONS", full_migrations)
        initialize(seed_demo=False)

        with connect() as upgraded:
            versions = [
                int(row["version"])
                for row in upgraded.execute(
                    "SELECT version FROM schema_migrations ORDER BY version"
                ).fetchall()
            ]
            assert QUOTE_TAGS_AND_ENTITY_NOTES_MIGRATION_VERSION in versions
            quote_row = dict(
                upgraded.execute(
                    "SELECT id, read_id, quote_text, location_type, location_value, "
                    "note, tags, created_at, updated_at, last_surfaced_at "
                    "FROM book_quotes LIMIT 1"
                ).fetchone()
            )
            serialized = serialize_book_quote(quote_row)
            assert serialized["quote_text"] == "Light is the left hand of darkness."
            assert serialized["tags"] == []

            table_names = {
                row["name"]
                for row in upgraded.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            assert "entity_notes" in table_names
            assert database.BOOK_COPIES_MIGRATION_VERSION in versions
            assert database.SETTING_FACETS_MIGRATION_VERSION in versions
            assert "book_copies" in table_names
            assert upgraded.execute("SELECT COUNT(*) FROM book_copies").fetchone()[0] == 0
            for table in ("read_metadata", "candidate_quality"):
                columns = {row["name"] for row in upgraded.execute(f"PRAGMA table_info({table})")}
                assert {"setting_places", "setting_periods"} <= columns
            assert upgraded.execute("PRAGMA foreign_key_check").fetchall() == []

        assert "entity_notes" in _LEGACY_PERSONAL_TABLES
        assert _LEGACY_PERSONAL_TABLES.index("entity_notes") < _LEGACY_PERSONAL_TABLES.index(
            "reads"
        )


def test_quote_theme_tags_crud_search_tags_endpoint_and_themed_resurface():
    initialize(seed_demo=False)
    read_a = _insert_read("The Left Hand of Darkness", "Ursula K. Le Guin")
    read_b = _insert_read("Gideon the Ninth (The Locked Tomb, #1)", "Tamsyn Muir")
    headers = authenticated_headers()

    with TestClient(main.app) as client:
        # Create quote with mixed-case, whitespace, and duplicate theme tags.
        create_res = client.post(
            f"/api/reading-history/{read_a}/quotes",
            json={
                "quote_text": "Light is the left hand of darkness.",
                "note": "Foundational epigraph",
                "tags": [" Craft ", "GRIEF", "craft", "  writing  craft ", ""],
            },
            headers=headers,
        )
        assert create_res.status_code == 201
        created = create_res.json()["quote"]
        assert created["tags"] == ["craft", "grief", "writing craft"]
        quote_1_id = created["id"]

        # Create a second quote with overlapping 'craft' and 'heart' (to check no 'art' substring match).
        create_res_2 = client.post(
            f"/api/reading-history/{read_b}/quotes",
            json={
                "quote_text": "One flesh, one end.",
                "tags": ["Craft", "heart"],
            },
            headers=headers,
        )
        assert create_res_2.status_code == 201
        quote_2_id = create_res_2.json()["quote"]["id"]

        # Create a third untagged quote.
        create_res_3 = client.post(
            f"/api/reading-history/{read_b}/quotes",
            json={
                "quote_text": "We do bones, motherfucker.",
            },
            headers=headers,
        )
        assert create_res_3.status_code == 201
        quote_3_id = create_res_3.json()["quote"]["id"]
        assert create_res_3.json()["quote"]["tags"] == []

        # Validate GET /api/quotes/tags counts and ordering.
        tags_res = client.get("/api/quotes/tags", headers=headers)
        assert tags_res.status_code == 200
        tags_payload = tags_res.json()
        assert tags_payload["tags"] == [
            {"tag": "craft", "count": 2},
            {"tag": "grief", "count": 1},
            {"tag": "heart", "count": 1},
            {"tag": "writing craft", "count": 1},
        ]
        assert tags_payload["total"] == 4

        # Filter GET /api/quotes?tag=CRAFT (case-insensitive)
        craft_res = client.get("/api/quotes?tag=CRAFT", headers=headers)
        assert craft_res.status_code == 200
        craft_ids = {q["id"] for q in craft_res.json()["quotes"]}
        assert craft_ids == {quote_1_id, quote_2_id}
        assert craft_res.json()["total"] == 2

        # Exact tag match only: 'art' must NOT match 'heart'.
        art_res = client.get("/api/quotes?tag=art", headers=headers)
        assert art_res.status_code == 200
        assert art_res.json()["quotes"] == []
        assert art_res.json()["total"] == 0

        # Combine tag + keyword + read_id filters.
        combo_res = client.get(
            f"/api/quotes?tag=craft&q=flesh&read_id={read_b}", headers=headers
        )
        assert combo_res.status_code == 200
        assert [q["id"] for q in combo_res.json()["quotes"]] == [quote_2_id]

        # Themed resurface preview (GET) does not mutate last_surfaced_at.
        preview_res = client.get("/api/quotes/resurface?tag=craft", headers=headers)
        assert preview_res.status_code == 200
        preview_quote = preview_res.json()["quote"]
        assert preview_quote["id"] == quote_1_id
        assert preview_quote["last_surfaced_at"] is None
        assert preview_res.json()["total"] == 2

        # Advance themed resurface via POST query param ?tag=craft -> stamps quote_1_id.
        adv_1 = client.post("/api/quotes/resurface?tag=craft", headers=headers)
        assert adv_1.status_code == 200
        assert adv_1.json()["quote"]["id"] == quote_1_id
        assert adv_1.json()["quote"]["last_surfaced_at"] is not None
        assert adv_1.json()["total"] == 2

        # Advance themed resurface via POST JSON body -> rotates to quote_2_id, never quote_3_id.
        adv_2 = client.post(
            "/api/quotes/resurface",
            json={"exclude_id": quote_1_id, "tag": "craft"},
            headers=headers,
        )
        assert adv_2.status_code == 200
        assert adv_2.json()["quote"]["id"] == quote_2_id
        assert adv_2.json()["quote"]["last_surfaced_at"] is not None
        assert adv_2.json()["total"] == 2

        # Third themed advance rotates back to quote_1_id (least recently surfaced in 'craft').
        adv_3 = client.post(
            "/api/quotes/resurface",
            json={"exclude_id": quote_2_id, "tag": "craft"},
            headers=headers,
        )
        assert adv_3.status_code == 200
        assert adv_3.json()["quote"]["id"] == quote_1_id
        assert adv_3.json()["total"] == 2

        # Global resurface (no tag) still sees all 3 quotes and picks untagged quote_3_id (never surfaced).
        global_res = client.get("/api/quotes/resurface", headers=headers)
        assert global_res.status_code == 200
        assert global_res.json()["quote"]["id"] == quote_3_id
        assert global_res.json()["total"] == 3

        # Update tags alone on quote_3_id and verify validation error on invalid tags.
        bad_tags = client.put(
            f"/api/reading-history/{read_b}/quotes/{quote_3_id}",
            json={"tags": "not-a-list"},
            headers=headers,
        )
        assert bad_tags.status_code == 400

        upd_res = client.put(
            f"/api/reading-history/{read_b}/quotes/{quote_3_id}",
            json={"tags": ["Voice", "Humor"]},
            headers=headers,
        )
        assert upd_res.status_code == 200
        assert upd_res.json()["quote"]["tags"] == ["voice", "humor"]

        # Clear tags on quote_3_id.
        clear_tags_res = client.put(
            f"/api/reading-history/{read_b}/quotes/{quote_3_id}",
            json={"tags": []},
            headers=headers,
        )
        assert clear_tags_res.status_code == 200
        assert clear_tags_res.json()["quote"]["tags"] == []


def test_entity_notes_crud_and_summary_integration():
    initialize(seed_demo=False)
    _insert_read("Gideon the Ninth (The Locked Tomb, #1)", "Tamsyn Muir")
    _insert_read("Harrow the Ninth (The Locked Tomb, #2)", "Tamsyn Muir")
    headers = authenticated_headers()

    with TestClient(main.app) as client:
        # Initially empty notes in author summary and started-series.
        summary_before = client.get(
            "/api/authors/summary?author=Tamsyn%20Muir", headers=headers
        )
        assert summary_before.status_code == 200
        assert summary_before.json()["note"] == ""
        assert summary_before.json()["note_updated_at"] is None
        author_key = summary_before.json()["canonical_key"]

        series_before = client.get(
            "/api/reading-history/started-series", headers=headers
        )
        assert series_before.status_code == 200
        assert len(series_before.json()) == 1
        series_item = series_before.json()[0]
        assert series_item["note"] == ""
        assert series_item["note_updated_at"] is None
        series_key = series_item["series_key"]

        # Save author note via PUT /api/entity-notes.
        put_author = client.put(
            "/api/entity-notes",
            json={
                "entity_type": "author",
                "entity_key": "Tamsyn Muir",
                "display_name": "Tamsyn Muir",
                "note": "Read Locked Tomb in publication order; check short stories.",
            },
            headers=headers,
        )
        assert put_author.status_code == 200
        assert put_author.json()["entity_key"] == author_key
        assert (
            put_author.json()["note"]
            == "Read Locked Tomb in publication order; check short stories."
        )
        assert put_author.json()["updated_at"] is not None

        # Save series note via PUT /api/entity-notes.
        put_series = client.put(
            "/api/entity-notes",
            json={
                "entity_type": "series",
                "entity_key": series_key,
                "display_name": series_item["display_name"],
                "note": "Waiting for Alecto the Ninth; reread Harrow first.",
            },
            headers=headers,
        )
        assert put_series.status_code == 200
        assert put_series.json()["entity_key"] == series_key
        assert (
            put_series.json()["note"]
            == "Waiting for Alecto the Ninth; reread Harrow first."
        )

        # Author summary and started-series include the saved notes without extra round-trips.
        summary_after = client.get(
            "/api/authors/summary?author=Tamsyn%20Muir", headers=headers
        )
        assert summary_after.status_code == 200
        assert (
            summary_after.json()["note"]
            == "Read Locked Tomb in publication order; check short stories."
        )
        assert summary_after.json()["note_updated_at"] is not None

        series_after = client.get(
            "/api/reading-history/started-series", headers=headers
        )
        assert series_after.status_code == 200
        assert (
            series_after.json()[0]["note"]
            == "Waiting for Alecto the Ninth; reread Harrow first."
        )
        assert series_after.json()[0]["note_updated_at"] is not None

        # List notes via GET /api/entity-notes.
        list_res = client.get("/api/entity-notes", headers=headers)
        assert list_res.status_code == 200
        assert list_res.json()["total"] == 2

        # Clear author note by saving blank string.
        clear_author = client.put(
            "/api/entity-notes",
            json={
                "entity_type": "author",
                "entity_key": author_key,
                "note": "   ",
            },
            headers=headers,
        )
        assert clear_author.status_code == 200
        assert clear_author.json()["note"] == ""
        assert clear_author.json()["updated_at"] is None

        # Clear series note via DELETE /api/entity-notes.
        del_series = client.delete(
            f"/api/entity-notes?entity_type=series&entity_key={series_key}",
            headers=headers,
        )
        assert del_series.status_code == 200
        assert del_series.json()["deleted"] is True
        assert del_series.json()["note"] == ""

        # Verify both cleared in summaries.
        assert (
            client.get("/api/authors/summary?author=Tamsyn%20Muir", headers=headers).json()[
                "note"
            ]
            == ""
        )
        assert (
            client.get("/api/reading-history/started-series", headers=headers).json()[0][
                "note"
            ]
            == ""
        )


def test_quote_tags_and_entity_notes_are_isolated_per_profile():
    initialize(seed_demo=False)
    headers_a = authenticated_headers()

    account_b = profiles.create_account(
        "reader_b",
        "ReaderB-Password-123!",
        "Reader B",
    )
    profiles.update_password(account_b["id"], "ReaderB-Password-123!")
    main._ensure_profile_database(account_b["profile_id"])
    session_token_b, _ = profiles.create_session(account_b["id"])
    headers_b = {"x-bookward-session": session_token_b}

    with TestClient(main.app) as client:
        # Save author note in profile A.
        res_a = client.put(
            "/api/entity-notes",
            json={
                "entity_type": "author",
                "entity_key": "Ursula K. Le Guin",
                "note": "Profile A private author note",
            },
            headers=headers_a,
        )
        assert res_a.status_code == 200

        # Profile B must not see profile A's note.
        res_b = client.get(
            "/api/entity-notes?entity_type=author&entity_key=Ursula%20K.%20Le%20Guin",
            headers=headers_b,
        )
        assert res_b.status_code == 200
        assert res_b.json()["note"]["note"] == ""
