from __future__ import annotations

import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from auth_helpers import authenticated_headers

from afterword_engine.book_components import (
    create_book_component,
    list_book_components,
    normalize_component_completed_at,
    normalize_component_rating,
    normalize_component_type,
)
from afterword_engine.book_link_transfers import transfer_book_links_in_connection
from afterword_engine.database import (
    BOOK_COMPONENTS_MIGRATION_VERSION,
    MIGRATIONS,
    connect,
    initialize,
    transaction,
)
from afterword_engine.library_export import export_library_json
from afterword_engine.main import app
from afterword_engine.reading_history_duplicates import merge_reading_history_entries
from afterword_engine.scoring import score_all


@pytest.fixture
def database():
    initialize(seed_demo=False)


def _seed_source_and_candidate(
    title: str = "Stories of Your Life and Others",
    author: str = "Ted Chiang",
    status: str = "saved",
    description: str = "Speculative short fiction anthology exploring linguistics and time.",
    genres: str = '["Science fiction", "Short stories"]',
) -> tuple[int, int]:
    with transaction() as con:
        existing_source = con.execute(
            "SELECT id FROM sources WHERE url='https://components.example.test/feed.xml'"
        ).fetchone()
        if existing_source is not None:
            source_id = int(existing_source["id"])
        else:
            source_id = int(
                con.execute(
                    "INSERT INTO sources(name, url, kind, enabled, is_default) "
                    "VALUES('Components Test Feed', 'https://components.example.test/feed.xml', 'rss', 1, 0)"
                ).lastrowid
            )
        slug = title.lower().replace(" ", "-")
        source_url = f"https://components.example.test/{slug}"
        candidate_id = int(
            con.execute(
                "INSERT INTO candidates(title, author, description, genres, source_url, source_id, normalized_key, status, score) "
                "VALUES(?, ?, ?, ?, ?, ?, ?, ?, 0.0)",
                (
                    title,
                    author,
                    description,
                    genres,
                    source_url,
                    source_id,
                    f"{title.lower()}::{author.lower()}",
                    status,
                ),
            ).lastrowid
        )
        con.execute(
            "INSERT OR IGNORE INTO candidate_sources(candidate_id, source_id) VALUES(?, ?)",
            (candidate_id, source_id),
        )
        return source_id, candidate_id


def _seed_read(
    title: str = "Exhalation",
    author: str = "Ted Chiang",
    rating: float | None = 5.0,
    read_at: str = "2026-01-15",
) -> int:
    with transaction() as con:
        return int(
            con.execute(
                "INSERT INTO reads(title, author, rating, read_at, source) "
                "VALUES(?, ?, ?, ?, 'manual')",
                (
                    title,
                    author,
                    rating,
                    read_at,
                ),
            ).lastrowid
        )


def test_component_upgrade_preserves_profile_on_replay(monkeypatch):
    from afterword_engine import database as db

    with monkeypatch.context() as patch:
        patch.setattr(db, "MIGRATIONS", [m for m in MIGRATIONS if m[0] < 87])
        initialize(seed_demo=False)
        rid = _seed_read(title="Existing anthology", author="Existing author")
        with transaction() as con:
            assert con.execute("SELECT max(version) FROM schema_migrations").fetchone()[0] == 86
            con.execute("INSERT INTO reading_challenges(title) VALUES ('Existing challenge')")
            con.execute("INSERT INTO book_copies(read_id, is_primary, note) VALUES (?, 1, 'Legacy')", (rid,))
    initialize(seed_demo=False)
    initialize(seed_demo=False)
    with connect() as con:
        assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert not con.execute("PRAGMA foreign_key_check").fetchall()
        assert con.execute("SELECT count(*) FROM schema_migrations WHERE version=87").fetchone()[0] == 1
        assert con.execute("SELECT title FROM reads WHERE id=?", (rid,)).fetchone()[0] == "Existing anthology"
        assert con.execute("SELECT note FROM book_copies WHERE read_id=?", (rid,)).fetchone()[0] == "Legacy"
        assert con.execute("SELECT title FROM reading_challenges").fetchone()[0] == "Existing challenge"
        assert not list_book_components(con, read_id=rid)


def test_migration_and_orphan_cleanup_trigger(database):
    assert MIGRATIONS[-1][0] >= BOOK_COMPONENTS_MIGRATION_VERSION
    with connect() as con:
        version = con.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0]
        assert version >= BOOK_COMPONENTS_MIGRATION_VERSION
        indexes = {
            row["name"]
            for row in con.execute(
                "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='book_components'"
            ).fetchall()
        }
        assert "idx_book_components_candidate_id" in indexes
        assert "idx_book_components_read_id" in indexes
        triggers = {
            row["name"]
            for row in con.execute(
                "SELECT name FROM sqlite_master WHERE type='trigger' AND tbl_name='book_components'"
            ).fetchall()
        }
        assert "trg_book_components_drop_orphans" in triggers

    read_id = _seed_read()
    _, candidate_id = _seed_source_and_candidate()
    with transaction() as con:
        c1 = create_book_component(
            con,
            read_id=read_id,
            title="The Merchant and the Alchemist's Gate",
            component_type="novella",
            is_read=True,
            completed_at="2026-01-10",
            rating=5.0,
            note="Brilliant time-loop structure.",
        )
        c2 = create_book_component(
            con,
            candidate_id=candidate_id,
            title="Tower of Babylon",
            component_type="story",
            is_read=False,
        )
        assert c1["read_id"] == read_id
        assert c2["candidate_id"] == candidate_id

    # Deleting parents must drop orphaned components via ON DELETE SET NULL + trigger.
    with transaction() as con:
        con.execute("DELETE FROM reads WHERE id=?", (read_id,))
        con.execute("DELETE FROM candidates WHERE id=?", (candidate_id,))
    with connect() as con:
        remaining = con.execute("SELECT COUNT(*) FROM book_components").fetchone()[0]
        assert remaining == 0


def test_validation_helpers():
    assert normalize_component_type("Story") == "story"
    assert normalize_component_type("") is None
    assert normalize_component_type(None) is None
    with pytest.raises(ValueError):
        normalize_component_type("chapter")

    assert normalize_component_completed_at("2026-02-28") == "2026-02-28"
    assert normalize_component_completed_at("") is None
    with pytest.raises(ValueError):
        normalize_component_completed_at("2026-02-30")
    with pytest.raises(ValueError):
        normalize_component_completed_at("02/28/2026")

    assert normalize_component_rating(4.5) == 4.5
    assert normalize_component_rating("3.75") == 3.75
    assert normalize_component_rating("") is None
    with pytest.raises(ValueError):
        normalize_component_rating(0)
    with pytest.raises(ValueError):
        normalize_component_rating(4.3)
    with pytest.raises(ValueError):
        normalize_component_rating(True)


def test_reading_history_and_candidate_component_crud_and_reorder_api(database):
    read_id = _seed_read()
    _, candidate_id = _seed_source_and_candidate()
    client = TestClient(app)
    headers = authenticated_headers()

    # Create two components on a read entry
    r1 = client.post(
        f"/api/reading-history/{read_id}/components",
        json={
            "title": "Exhalation",
            "component_type": "story",
            "is_read": True,
            "completed_at": "2026-01-11",
            "rating": 5,
            "note": "Unforgettable meditation on entropy.",
        },
        headers=headers,
    )
    assert r1.status_code == 200, r1.text
    d1 = r1.json()
    assert d1["job_id"] is None
    assert d1["component"]["position"] == 1
    assert d1["component"]["is_read"] is True
    assert d1["component"]["rating"] == 5.0
    comp1_id = d1["component"]["id"]

    r2 = client.post(
        f"/api/reading-history/{read_id}/components",
        json={
            "title": "The Lifecycle of Software Objects",
            "component_type": "novella",
            "is_read": False,
        },
        headers=headers,
    )
    assert r2.status_code == 200, r2.text
    comp2_id = r2.json()["component"]["id"]
    assert r2.json()["component"]["position"] == 2

    # List components
    listed = client.get(
        f"/api/reading-history/{read_id}/components",
        headers=headers,
    )
    assert listed.status_code == 200
    assert [c["id"] for c in listed.json()["components"]] == [comp1_id, comp2_id]

    # Reorder components
    reordered = client.put(
        f"/api/reading-history/{read_id}/components/reorder",
        json={"ordered_ids": [comp2_id, comp1_id]},
        headers=headers,
    )
    assert reordered.status_code == 200, reordered.text
    assert [c["id"] for c in reordered.json()["components"]] == [comp2_id, comp1_id]
    assert [c["position"] for c in reordered.json()["components"]] == [1, 2]

    # Invalid reorder rejected
    bad_reorder = client.put(
        f"/api/reading-history/{read_id}/components/reorder",
        json={"ordered_ids": [comp2_id]},
        headers=headers,
    )
    assert bad_reorder.status_code == 400

    # Update component
    updated = client.put(
        f"/api/reading-history/{read_id}/components/{comp2_id}",
        json={
            "title": "The Lifecycle of Software Objects",
            "component_type": "novella",
            "is_read": True,
            "completed_at": "2026-01-14",
            "rating": 4.5,
            "note": "Warm and thoughtful.",
        },
        headers=headers,
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["component"]["is_read"] is True
    assert updated.json()["component"]["rating"] == 4.5

    # Reading history list hydrates components
    history_res = client.get("/api/reading-history", headers=headers)
    assert history_res.status_code == 200
    history_item = next(
        item for item in history_res.json() if item["id"] == read_id
    )
    assert [c["id"] for c in history_item["components"]] == [comp2_id, comp1_id]

    # Delete component compacts positions
    deleted = client.delete(
        f"/api/reading-history/{read_id}/components/{comp2_id}",
        headers=headers,
    )
    assert deleted.status_code == 200
    assert len(deleted.json()["components"]) == 1
    assert deleted.json()["components"][0]["id"] == comp1_id
    assert deleted.json()["components"][0]["position"] == 1

    # Candidate / shortlist endpoints
    c_create = client.post(
        f"/api/recommendations/{candidate_id}/components",
        json={
            "title": "Story of Your Life",
            "component_type": "novella",
            "is_read": True,
            "rating": 5.0,
            "note": "Basis for Arrival.",
        },
        headers=headers,
    )
    assert c_create.status_code == 200, c_create.text
    c_comp_id = c_create.json()["component"]["id"]

    c_list = client.get(
        f"/api/recommendations/{candidate_id}/components",
        headers=headers,
    )
    assert c_list.status_code == 200
    assert len(c_list.json()["components"]) == 1
    assert c_list.json()["components"][0]["id"] == c_comp_id

    c_delete = client.delete(
        f"/api/recommendations/{candidate_id}/components/{c_comp_id}",
        headers=headers,
    )
    assert c_delete.status_code == 200
    assert c_delete.json()["components"] == []


def test_shortlist_to_read_and_reverse_transfers_components(database):
    _, candidate_id = _seed_source_and_candidate(
        title="The Paper Menagerie and Other Stories",
        author="Ken Liu",
        status="saved",
    )
    client = TestClient(app)
    headers = authenticated_headers()

    for idx, (title, is_read, rating, note) in enumerate(
        [
            ("The Bookmaking Habits of Select Species", True, 4.5, "Great opener."),
            ("The Paper Menagerie", True, 5.0, "Devastating."),
            ("Mono no Aware", False, None, ""),
        ],
        start=1,
    ):
        res = client.post(
            f"/api/recommendations/{candidate_id}/components",
            json={
                "title": title,
                "component_type": "story",
                "is_read": is_read,
                "rating": rating,
                "note": note,
            },
            headers=headers,
        )
        assert res.status_code == 200
        assert res.json()["component"]["position"] == idx

    # Mark shortlisted omnibus as read
    mark_read = client.post(
        f"/api/recommendations/{candidate_id}/read",
        json={"rating": 5.0, "read_at": "2026-02-01"},
        headers=headers,
    )
    assert mark_read.status_code == 200, mark_read.text
    read_id = mark_read.json()["read_id"]
    assert read_id is not None

    with connect() as con:
        read_comps = list_book_components(con, read_id=read_id)
        cand_comps = list_book_components(con, candidate_id=candidate_id)
    assert len(cand_comps) == 0
    assert [c["title"] for c in read_comps] == [
        "The Bookmaking Habits of Select Species",
        "The Paper Menagerie",
        "Mono no Aware",
    ]
    assert [c["is_read"] for c in read_comps] == [True, True, False]
    assert read_comps[1]["note"] == "Devastating."

    # Return read back to shortlist
    return_res = client.delete(
        f"/api/reading-history/{read_id}?action=return_to_shortlist",
        headers=headers,
    )
    assert return_res.status_code == 200, return_res.text

    with connect() as con:
        restored_comps = list_book_components(con, candidate_id=candidate_id)
        old_read_comps = list_book_components(con, read_id=read_id)
    assert len(old_read_comps) == 0
    assert [c["title"] for c in restored_comps] == [
        "The Bookmaking Habits of Select Species",
        "The Paper Menagerie",
        "Mono no Aware",
    ]
    assert restored_comps[1]["rating"] == 5.0
    assert restored_comps[1]["note"] == "Devastating."


def test_component_transfer_merges_metadata_and_retains_conflicts(database):
    _, candidate_id = _seed_source_and_candidate(
        title="Transfer Anthology", author="Transfer Author"
    )
    read_id = _seed_read(title="Transfer Anthology", author="Transfer Author")
    with transaction() as con:
        create_book_component(
            con,
            read_id=read_id,
            title="Compatible Story",
            component_type="story",
            is_read=False,
        )
        create_book_component(
            con,
            candidate_id=candidate_id,
            title="Compatible Story",
            component_type="story",
            is_read=True,
            completed_at="2026-02-14",
            rating=4.5,
            note="Completed source note.",
        )
        create_book_component(
            con,
            read_id=read_id,
            title="Conflicting Story",
            component_type="story",
            is_read=False,
            rating=3.0,
            note="Target note.",
        )
        create_book_component(
            con,
            candidate_id=candidate_id,
            title="Conflicting Story",
            component_type="story",
            is_read=True,
            completed_at="2026-02-15",
            rating=4.0,
            note="Source note.",
        )
        transfer_book_links_in_connection(
            con,
            source_kind="candidate",
            source_id=candidate_id,
            target_kind="read",
            target_id=read_id,
        )

    with connect() as con:
        components = list_book_components(con, read_id=read_id)
    compatible = next(c for c in components if c["title"] == "Compatible Story")
    assert compatible["is_read"] is True
    assert compatible["completed_at"] == "2026-02-14"
    assert compatible["rating"] == 4.5
    assert compatible["note"] == "Completed source note."

    conflicting = [c for c in components if c["title"] == "Conflicting Story"]
    assert len(conflicting) == 2
    assert {
        (c["is_read"], c["completed_at"], c["rating"], c["note"])
        for c in conflicting
    } == {
        (False, None, 3.0, "Target note."),
        (True, "2026-02-15", 4.0, "Source note."),
    }

    with transaction() as con:
        con.execute(
            "UPDATE book_components SET candidate_id=? WHERE id=?",
            (candidate_id, compatible["id"]),
        )
        transfer_book_links_in_connection(
            con, source_kind="read", source_id=read_id,
            target_kind="candidate", target_id=candidate_id,
        )
        restored = list_book_components(con, candidate_id=candidate_id)
    assert {c["id"] for c in restored} == {c["id"] for c in components}


def test_duplicate_read_merge_reparents_components(database):
    keeper_id = _seed_read(title="Ficciones", author="Jorge Luis Borges", rating=5.0)
    dup_id = _seed_read(title="Ficciones (Paperback)", author="Jorge Luis Borges", rating=4.5)
    with transaction() as con:
        create_book_component(
            con,
            read_id=keeper_id,
            title="The Library of Babel",
            component_type="story",
            is_read=False,
        )
        create_book_component(
            con,
            read_id=dup_id,
            title="The Library of Babel",
            component_type="story",
            is_read=True,
            completed_at="2026-04-01",
            rating=4.0,
            note="Completed source note.",
        )
        create_book_component(
            con,
            read_id=keeper_id,
            title="The Garden of Forking Paths",
            component_type="story",
            is_read=False,
            rating=3.0,
            note="Keeper note.",
        )
        create_book_component(
            con,
            read_id=dup_id,
            title="The Garden of Forking Paths",
            component_type="story",
            is_read=True,
            completed_at="2026-04-02",
            rating=4.0,
            note="Absorbed note.",
        )

    with transaction() as con:
        merge_reading_history_entries(con, keeper_id=keeper_id, absorbed_ids=[dup_id])

    with connect() as con:
        merged = list_book_components(con, read_id=keeper_id)
    assert [c["title"] for c in merged] == [
        "The Library of Babel",
        "The Garden of Forking Paths",
        "The Garden of Forking Paths",
    ]
    assert [c["position"] for c in merged] == [1, 2, 3]
    assert merged[0]["is_read"] is True
    assert merged[0]["completed_at"] == "2026-04-01"
    assert merged[0]["rating"] == 4.0
    assert merged[0]["note"] == "Completed source note."
    assert {
        (c["is_read"], c["completed_at"], c["rating"], c["note"])
        for c in merged[1:]
    } == {
        (False, None, 3.0, "Keeper note."),
        (True, "2026-04-02", 4.0, "Absorbed note."),
    }


def test_components_do_not_affect_book_count_or_recommendation_scoring(database):
    anthology_read_id = _seed_read(
        title="Dark Matter Anthology",
        author="Sheree R. Thomas",
        rating=5.0,
        read_at="2026-01-20",
    )
    _, rec_candidate_id = _seed_source_and_candidate(
        title="The Deep",
        author="Rivers Solomon",
        status="new",
        description="Speculative novella exploring memory and deep-sea community.",
        genres='["Science fiction", "Fantasy"]',
    )

    asyncio.run(score_all())
    with connect() as con:
        baseline_read_count = con.execute("SELECT COUNT(*) FROM reads").fetchone()[0]
        baseline_score = con.execute(
            "SELECT score FROM candidates WHERE id=?", (rec_candidate_id,)
        ).fetchone()[0]

    # Add 10 read components with varied ratings to the anthology
    with transaction() as con:
        for i in range(1, 11):
            create_book_component(
                con,
                read_id=anthology_read_id,
                title=f"Story #{i}",
                component_type="story",
                is_read=True,
                completed_at=f"2026-01-{i:02d}",
                rating=1.0 if i % 2 == 0 else 5.0,
                note=f"Note for story {i}",
            )
        # Reset candidate status to re-score cleanly
        con.execute(
            "UPDATE candidates SET status='new', score=0 WHERE id=?",
            (rec_candidate_id,),
        )

    asyncio.run(score_all())
    with connect() as con:
        after_read_count = con.execute("SELECT COUNT(*) FROM reads").fetchone()[0]
        after_score = con.execute(
            "SELECT score FROM candidates WHERE id=?", (rec_candidate_id,)
        ).fetchone()[0]

    assert after_read_count == baseline_read_count == 1
    assert after_score == pytest.approx(baseline_score)


def test_library_json_export_includes_book_components(database):
    read_id = _seed_read(title="Her Body and Other Parties", author="Carmen Maria Machado")
    _, candidate_id = _seed_source_and_candidate(
        title="Tenth of December",
        author="George Saunders",
        status="saved",
    )
    with transaction() as con:
        create_book_component(
            con,
            read_id=read_id,
            title="The Husband Stitch",
            component_type="story",
            is_read=True,
            completed_at="2026-01-12",
            rating=5.0,
            note="Haunting folklore retelling.",
        )
        create_book_component(
            con,
            candidate_id=candidate_id,
            title="Victory Lap",
            component_type="story",
            is_read=False,
            note="Recommended by friend.",
        )

    payload = json.loads(export_library_json())
    assert "book_components" in payload
    assert len(payload["book_components"]) == 2

    read_export = next(
        item for item in payload["reads"] if item["title"] == "Her Body and Other Parties"
    )
    assert len(read_export["components"]) == 1
    assert read_export["components"][0]["title"] == "The Husband Stitch"
    assert read_export["components"][0]["is_read"] is True
    assert read_export["components"][0]["rating"] == 5
    assert read_export["components"][0]["note"] == "Haunting folklore retelling."

    shortlist_export = next(
        item for item in payload["shortlist"] if item["title"] == "Tenth of December"
    )
    assert len(shortlist_export["components"]) == 1
    assert shortlist_export["components"][0]["title"] == "Victory Lap"
    assert shortlist_export["components"][0]["is_read"] is False
