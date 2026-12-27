from __future__ import annotations

import json

from fastapi.testclient import TestClient

from afterword_engine import database as db_module
from afterword_engine.database import (
    CONTRIBUTOR_ENTITY_NOTES_MIGRATION_VERSION,
    MIGRATIONS,
    connect,
    initialize,
)
from afterword_engine.main import app
from auth_helpers import authenticated_headers


def _insert_source(con, name: str = "Feed A") -> int:
    cur = con.execute(
        "INSERT INTO sources(name, url, enabled) VALUES (?, ?, 1)",
        (name, f"https://example.com/{name.lower().replace(' ', '-')}.xml"),
    )
    return int(cur.lastrowid)


def _insert_candidate(
    con,
    *,
    source_id: int,
    title: str,
    author: str,
    status: str = "recommended",
    narrator: str | None = None,
    translator: str | None = None,
    release_date: str | None = "2024-05-01",
    date_kind: str = "publication",
    score: float = 82.0,
) -> int:
    normalized_key = f"{title.lower()}::{author.lower()}"
    cur = con.execute(
        "INSERT INTO candidates("
        "source_id, title, author, description, genres, explanation, "
        "release_date, date_kind, score, status, normalized_key, narrator, translator"
        ") VALUES (?, ?, ?, '', ?, '[]', ?, ?, ?, ?, ?, ?, ?)",
        (
            source_id,
            title,
            author,
            json.dumps(["Science Fiction"]),
            release_date,
            date_kind,
            score,
            status,
            normalized_key,
            narrator,
            translator,
        ),
    )
    candidate_id = int(cur.lastrowid)
    con.execute(
        "INSERT OR REPLACE INTO candidate_quality(candidate_id, quality_status, flags_json) "
        "VALUES (?, 'accepted', '[]')",
        (candidate_id,),
    )
    return candidate_id


def test_migration_100_rebuilds_entity_notes_preserving_existing_rows(monkeypatch):
    """Upgrading to v100 keeps existing author/series notes and allows narrator/translator."""
    full_migrations = list(MIGRATIONS)
    pre_100 = [
        item
        for item in full_migrations
        if item[0] < CONTRIBUTOR_ENTITY_NOTES_MIGRATION_VERSION
    ]
    monkeypatch.setattr(db_module, "MIGRATIONS", pre_100)
    initialize(seed_demo=False)

    with connect() as con:
        con.execute(
            "INSERT INTO entity_notes(entity_type, entity_key, display_name, note) "
            "VALUES ('author', 'tamsyn muir', 'Tamsyn Muir', 'Locked Tomb notes')"
        )
        con.execute(
            "INSERT INTO entity_notes(entity_type, entity_key, display_name, note) "
            "VALUES ('series', 'locked tomb', 'The Locked Tomb', 'Start with Gideon')"
        )
        con.commit()

    monkeypatch.setattr(db_module, "MIGRATIONS", full_migrations)
    initialize(seed_demo=False)

    with connect() as con:
        existing = con.execute(
            "SELECT entity_type, entity_key, display_name, note "
            "FROM entity_notes ORDER BY entity_type, entity_key"
        ).fetchall()
        assert [(r["entity_type"], r["entity_key"], r["note"]) for r in existing] == [
            ("author", "tamsyn muir", "Locked Tomb notes"),
            ("series", "locked tomb", "Start with Gideon"),
        ]

        # New contributor entity types succeed against the rebuilt CHECK constraint.
        con.execute(
            "INSERT INTO entity_notes(entity_type, entity_key, display_name, note) "
            "VALUES ('narrator', 'moira quirk', 'Moira Quirk', 'Great comedic timing')"
        )
        con.execute(
            "INSERT INTO entity_notes(entity_type, entity_key, display_name, note) "
            "VALUES ('translator', 'emily wilson', 'Emily Wilson', 'Crisp iambic pentameter')"
        )
        con.commit()

        indexes = {
            row["name"]
            for row in con.execute("PRAGMA index_list(entity_notes)").fetchall()
        }
        assert "idx_entity_notes_type_key" in indexes


def test_contributor_summary_validation_errors():
    initialize(seed_demo=False)
    with TestClient(app) as client:
        headers = authenticated_headers()

        # Invalid role
        assert (
            client.get(
                "/api/authors/summary",
                params={"role": "editor", "author": "Moira Quirk"},
                headers=headers,
            ).status_code
            == 400
        )

        # Missing or blank name/key
        assert (
            client.get(
                "/api/authors/summary",
                params={"role": "narrator"},
                headers=headers,
            ).status_code
            == 400
        )
        assert (
            client.get(
                "/api/authors/summary",
                params={"role": "translator", "author": "   "},
                headers=headers,
            ).status_code
            == 400
        )

        # Over-length (> 256 chars)
        assert (
            client.get(
                "/api/authors/summary",
                params={"role": "narrator", "author": "A" * 257},
                headers=headers,
            ).status_code
            == 400
        )
        assert (
            client.get(
                "/api/authors/summary",
                params={"role": "translator", "key": "k" * 257},
                headers=headers,
            ).status_code
            == 400
        )


def test_contributor_summary_aggregates_cross_bucket_with_folding_and_notes():
    initialize(seed_demo=False)
    with connect() as con:
        source_id = _insert_source(con, "Audio Feed")

        # Reads with casing and diacritic variations for narrator and translator
        con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source, narrator, translator) "
            "VALUES (?, ?, ?, ?, 'manual', ?, ?)",
            ("Gideon the Ninth", "Tamsyn Muir", 5, "2024-01-10", "Moira Quirk", None),
        )
        con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source, narrator, translator) "
            "VALUES (?, ?, ?, ?, 'manual', ?, ?)",
            ("Harrow the Ninth", "Tamsyn Muir", 4, "2024-03-15", "moira quirk", None),
        )
        con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source, narrator, translator) "
            "VALUES (?, ?, ?, ?, 'manual', ?, ?)",
            ("Unrated Audio", "Some Author", None, "2024-04-01", "Moira Quirk", None),
        )
        con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source, narrator, translator) "
            "VALUES (?, ?, ?, ?, 'manual', ?, ?)",
            ("The Odyssey", "Homer", 5, "2024-02-01", None, "Éléonore Dupont"),
        )
        con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source, narrator, translator) "
            "VALUES (?, ?, ?, ?, 'manual', ?, ?)",
            ("The Iliad", "Homer", 4, "2024-05-01", None, "eleonore dupont"),
        )

        # Candidates across shortlist, discover, past_decisions
        _insert_candidate(
            con,
            source_id=source_id,
            title="Nona the Ninth",
            author="Tamsyn Muir",
            status="saved",
            narrator="Moira Quirk",
        )
        _insert_candidate(
            con,
            source_id=source_id,
            title="Alecto the Ninth",
            author="Tamsyn Muir",
            status="recommended",
            narrator="MOIRA QUIRK",
        )
        rejected_id = _insert_candidate(
            con,
            source_id=source_id,
            title="Passed Audio",
            author="Other Author",
            status="rejected",
            narrator="Moira Quirk",
        )
        con.execute(
            "INSERT INTO feedback(candidate_id, action) VALUES (?, 'reject')",
            (rejected_id,),
        )
        _insert_candidate(
            con,
            source_id=source_id,
            title="Translated Shortlist",
            author="Classic Author",
            status="saved",
            translator="Éléonore Dupont",
        )
        # Unrelated contributor should not appear
        _insert_candidate(
            con,
            source_id=source_id,
            title="Other Narrator Book",
            author="Joe Abercrombie",
            status="recommended",
            narrator="Steven Pacey",
        )
        con.commit()

    with TestClient(app) as client:
        headers = authenticated_headers()

        # Save narrator and translator notes via PUT /api/entity-notes
        put_narrator = client.put(
            "/api/entity-notes",
            json={
                "entity_type": "narrator",
                "entity_key": "Moira Quirk",
                "display_name": "Moira Quirk",
                "note": "Distinct character voices.",
            },
            headers=headers,
        )
        assert put_narrator.status_code == 200
        assert put_narrator.json()["entity_type"] == "narrator"
        assert put_narrator.json()["entity_key"] == "moira quirk"
        assert put_narrator.json()["note"] == "Distinct character voices."

        put_translator = client.put(
            "/api/entity-notes",
            json={
                "entity_type": "translator",
                "entity_key": "Éléonore Dupont",
                "display_name": "Éléonore Dupont",
                "note": "Fluid modern phrasing.",
            },
            headers=headers,
        )
        assert put_translator.status_code == 200
        assert put_translator.json()["entity_type"] == "translator"
        assert put_translator.json()["entity_key"] == "eleonore dupont"

        # Unfiltered GET /api/entity-notes returns narrator and translator notes
        listed = client.get("/api/entity-notes", headers=headers)
        assert listed.status_code == 200
        listed_types = {item["entity_type"] for item in listed.json()["notes"]}
        assert {"narrator", "translator"}.issubset(listed_types)

        # GET /api/authors/summary for narrator
        narrator_res = client.get(
            "/api/authors/summary",
            params={"role": "narrator", "author": "moira quirk"},
            headers=headers,
        )
        assert narrator_res.status_code == 200
        narrator_body = narrator_res.json()
        assert narrator_body["role"] == "narrator"
        assert narrator_body["canonical_key"] == "moira quirk"
        assert narrator_body["display_name"] == "Moira Quirk"
        assert narrator_body["read_count"] == 3
        assert narrator_body["average_rating"] == 4.5
        assert narrator_body["counts"] == {
            "read": 3,
            "shortlist": 1,
            "discover": 1,
            "past_decisions": 1,
        }
        assert narrator_body["note"] == "Distinct character voices."
        assert narrator_body["note_updated_at"] is not None
        assert [item["title"] for item in narrator_body["shortlist"]] == ["Nona the Ninth"]
        assert [item["title"] for item in narrator_body["discover"]] == ["Alecto the Ninth"]
        assert [item["title"] for item in narrator_body["past_decisions"]] == ["Passed Audio"]

        # GET /api/authors/summary for translator with diacritic-folded query
        translator_res = client.get(
            "/api/authors/summary",
            params={"role": "translator", "author": "Eleonore Dupont"},
            headers=headers,
        )
        assert translator_res.status_code == 200
        translator_body = translator_res.json()
        assert translator_body["role"] == "translator"
        assert translator_body["canonical_key"] == "eleonore dupont"
        assert translator_body["read_count"] == 2
        assert translator_body["average_rating"] == 4.5
        assert translator_body["counts"] == {
            "read": 2,
            "shortlist": 1,
            "discover": 0,
            "past_decisions": 0,
        }
        assert translator_body["note"] == "Fluid modern phrasing."

        # DELETE /api/entity-notes clears narrator note
        delete_res = client.delete(
            "/api/entity-notes",
            params={"entity_type": "narrator", "entity_key": "Moira Quirk"},
            headers=headers,
        )
        assert delete_res.status_code == 200
        assert delete_res.json()["deleted"] is True

        narrator_after = client.get(
            "/api/authors/summary",
            params={"role": "narrator", "author": "Moira Quirk"},
            headers=headers,
        ).json()
        assert narrator_after["note"] == ""
        assert narrator_after["note_updated_at"] is None


def test_every_name_in_a_shared_credit_has_a_profile():
    initialize(seed_demo=False)
    with connect() as con:
        for title, credit in (
            ("Joint", "Kate Reading & Michael Kramer"),
            ("Tagged", "Kate Reading (narrator), Michael Kramer"),
        ):
            con.execute(
                "INSERT INTO reads(title, author, source, narrator) "
                "VALUES (?, 'Robert Jordan', 'manual', ?)",
                (title, credit),
            )
        con.commit()
    with TestClient(app) as client:
        headers = authenticated_headers()
        for person in ("Kate Reading", "Michael Kramer"):
            body = client.get(
                "/api/authors/summary",
                params={"role": "narrator", "author": person},
                headers=headers,
            ).json()
            assert body["display_name"] == person
            assert body["read_count"] == 2
            assert body["followed"] is False
