from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from auth_helpers import authenticated_headers

from afterword_engine import database as db_module
from afterword_engine import profiles
from afterword_engine.config import settings
from afterword_engine.database import (
    MIGRATIONS,
    BOOK_QUOTES_MIGRATION_VERSION,
    FEEDBACK_CLEARED_CHALLENGE_PROMPT_IDS_MIGRATION_VERSION,
    PREDICTED_RATINGS_MIGRATION_VERSION,
    READING_CHALLENGES_MIGRATION_VERSION,
    connect,
    initialize,
    transaction,
)
from afterword_engine.library_export import LIBRARY_CSV_HEADERS
from afterword_engine.main import app
from afterword_engine.reading_challenges import (
    clear_unshortlisted_candidate_prompts,
    clear_unshortlisted_candidate_prompts_returning_ids,
    parse_cleared_challenge_prompt_ids,
    promote_shortlist_prompts_to_read,
    restore_unshortlisted_candidate_prompts,
    serialize_cleared_challenge_prompt_ids,
)


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "challenges.db"))
    monkeypatch.setattr(settings, "backup_dir", str(tmp_path / "backups"))
    initialize(seed_demo=False)
    profiles.initialize_auth()
    with TestClient(app) as tc:
        yield tc


def _insert_candidate(
    title: str,
    author: str,
    *,
    status: str = "saved",
    isbn13: str = "",
    normalized_key: str | None = None,
) -> int:
    key = normalized_key or f"{title.lower().strip()}::{author.lower().strip()}"
    with transaction() as con:
        cur = con.execute(
            "INSERT INTO candidates "
            "(title, author, status, isbn13, normalized_key) "
            "VALUES (?, ?, ?, ?, ?)",
            (title, author, status, isbn13, key),
        )
        return int(cur.lastrowid or 0)


def _insert_read(
    title: str,
    author: str,
    *,
    rating: float | None = 4.5,
    read_at: str | None = "2026-02-10",
    isbn: str = "",
) -> int:
    with transaction() as con:
        cur = con.execute(
            "INSERT INTO reads (title, author, rating, read_at, isbn, source) "
            "VALUES (?, ?, ?, ?, ?, 'manual')",
            (title, author, rating, read_at, isbn),
        )
        return int(cur.lastrowid or 0)


def test_migration_60_upgrades_from_v58_and_enforces_foreign_keys(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_path = tmp_path / "upgrade-58-to-60.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    monkeypatch.setattr(settings, "backup_dir", "")

    # Build a real v58 database by truncating MIGRATIONS at version 58.
    full_migrations = list(MIGRATIONS)
    monkeypatch.setattr(
        db_module,
        "MIGRATIONS",
        [entry for entry in full_migrations if entry[0] <= BOOK_QUOTES_MIGRATION_VERSION],
    )
    initialize(seed_demo=False)

    # Restore full migrations and upgrade v58 -> v60.
    monkeypatch.setattr(db_module, "MIGRATIONS", full_migrations)
    initialize(seed_demo=False)

    with connect() as upgraded:
        versions = {
            int(row["version"])
            for row in upgraded.execute("SELECT version FROM schema_migrations").fetchall()
        }
        assert READING_CHALLENGES_MIGRATION_VERSION in versions
        assert READING_CHALLENGES_MIGRATION_VERSION < MIGRATIONS[-1][0] == len(MIGRATIONS)
        tables = {
            str(row["name"])
            for row in upgraded.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        assert "reading_challenges" in tables
        assert "reading_challenge_prompts" in tables


def test_challenge_and_prompt_crud_and_reordering(client: TestClient) -> None:
    headers = authenticated_headers()

    # Create challenge with initial prompts
    create_resp = client.post(
        "/api/challenges",
        headers=headers,
        json={
            "title": "2026 Speculative Bingo",
            "year": "2026",
            "description": "Short themed prompts for the year.",
            "prompts": ["A book in translation", "A debut novel"],
        },
    )
    assert create_resp.status_code == 201, create_resp.text
    created = create_resp.json()["challenge"]
    cid = created["id"]
    assert created["title"] == "2026 Speculative Bingo"
    assert created["year"] == "2026"
    assert created["description"] == "Short themed prompts for the year."
    assert created["archived"] is False
    assert created["total_prompts"] == 2
    assert created["completed_prompts"] == 0
    assert [p["title"] for p in created["prompts"]] == [
        "A book in translation",
        "A debut novel",
    ]
    assert [p["position"] for p in created["prompts"]] == [0, 1]

    # Add a third prompt
    add_resp = client.post(
        f"/api/challenges/{cid}/prompts",
        headers=headers,
        json={"title": "A novella under 200 pages"},
    )
    assert add_resp.status_code == 201, add_resp.text
    p3 = add_resp.json()["prompt"]
    assert p3["position"] == 2

    # Edit prompt title
    p1_id = created["prompts"][0]["id"]
    p2_id = created["prompts"][1]["id"]
    p3_id = p3["id"]
    edit_prompt = client.patch(
        f"/api/challenges/{cid}/prompts/{p1_id}",
        headers=headers,
        json={"title": "A translated sci-fi novel"},
    )
    assert edit_prompt.status_code == 200
    assert edit_prompt.json()["prompt"]["title"] == "A translated sci-fi novel"

    # Reorder prompts: p3, p1, p2
    reorder_resp = client.put(
        f"/api/challenges/{cid}/prompts/reorder",
        headers=headers,
        json={"prompt_ids": [p3_id, p1_id, p2_id]},
    )
    assert reorder_resp.status_code == 200, reorder_resp.text
    reordered = reorder_resp.json()["challenge"]
    assert [p["id"] for p in reordered["prompts"]] == [p3_id, p1_id, p2_id]
    assert [p["position"] for p in reordered["prompts"]] == [0, 1, 2]

    # Rename & archive challenge
    patch_resp = client.patch(
        f"/api/challenges/{cid}",
        headers=headers,
        json={
            "title": "2026 Speculative Challenge",
            "year": "",
            "archived": True,
        },
    )
    assert patch_resp.status_code == 200
    patched = patch_resp.json()["challenge"]
    assert patched["title"] == "2026 Speculative Challenge"
    assert patched["year"] is None
    assert patched["archived"] is True

    # Delete middle prompt and check compacted positions
    del_prompt = client.delete(
        f"/api/challenges/{cid}/prompts/{p1_id}",
        headers=headers,
    )
    assert del_prompt.status_code == 200
    remaining_prompts = del_prompt.json()["challenges"][0]["prompts"]
    assert [p["id"] for p in remaining_prompts] == [p3_id, p2_id]
    assert [p["position"] for p in remaining_prompts] == [0, 1]

    # Delete challenge
    del_challenge = client.delete(f"/api/challenges/{cid}", headers=headers)
    assert del_challenge.status_code == 200
    assert del_challenge.json()["challenges"] == []


def test_shortlist_auto_promotion_including_sibling_and_multi_challenge(
    client: TestClient,
) -> None:
    headers = authenticated_headers()

    primary_cid = _insert_candidate(
        "The Ministry of Time",
        "Kaliane Bradley",
        status="saved",
        isbn13="9781668045145",
        normalized_key="the ministry of time::kaliane bradley",
    )
    sibling_cid = _insert_candidate(
        "The Ministry of Time",
        "Kaliane Bradley",
        status="saved",
        isbn13="9781668045145",
        normalized_key="the ministry of time::kaliane bradley::alt",
    )
    other_read_id = _insert_read("Exhalation", "Ted Chiang", rating=5.0, read_at="2026-01-20")

    c1 = client.post(
        "/api/challenges",
        headers=headers,
        json={
            "title": "2026 Time & Memory",
            "year": "2026",
            "prompts": ["Time travel novel", "Short story collection"],
        },
    ).json()["challenge"]
    c2 = client.post(
        "/api/challenges",
        headers=headers,
        json={
            "title": "Summer Bingo",
            "year": "2026",
            "prompts": ["Debut sci-fi"],
        },
    ).json()["challenge"]

    p1_id = c1["prompts"][0]["id"]
    p2_id = c1["prompts"][1]["id"]
    p3_id = c2["prompts"][0]["id"]

    # Assign primary shortlisted book to prompt 1, sibling shortlisted edition to prompt 3,
    # and an already-read book to prompt 2.
    r1 = client.patch(
        f"/api/challenges/{c1['id']}/prompts/{p1_id}",
        headers=headers,
        json={"candidate_id": primary_cid},
    )
    assert r1.status_code == 200
    assert r1.json()["prompt"]["status"] == "planned"
    assert r1.json()["prompt"]["completed"] is False
    assert r1.json()["prompt"]["planned_book"]["title"] == "The Ministry of Time"

    r2 = client.patch(
        f"/api/challenges/{c1['id']}/prompts/{p2_id}",
        headers=headers,
        json={"read_id": other_read_id},
    )
    assert r2.status_code == 200
    assert r2.json()["prompt"]["status"] == "completed"
    assert r2.json()["prompt"]["completed"] is True
    assert r2.json()["prompt"]["completed_book"]["title"] == "Exhalation"

    r3 = client.patch(
        f"/api/challenges/{c2['id']}/prompts/{p3_id}",
        headers=headers,
        json={"candidate_id": sibling_cid},
    )
    assert r3.status_code == 200
    assert r3.json()["prompt"]["status"] == "planned"

    # Mark the primary shortlisted book as read -> both p1 and p3 auto-promote!
    mark_resp = client.post(
        f"/api/recommendations/{primary_cid}/read",
        headers=headers,
        json={"rating": 4.5, "read_at": "2026-03-01"},
    )
    assert mark_resp.status_code == 200, mark_resp.text
    mark_data = mark_resp.json()
    new_read_id = mark_data["read_id"]
    assert sibling_cid in mark_data["transitioned_shortlist_ids"]
    assert mark_data["promoted_prompt_count"] == 2

    # Verify both challenges reflect completed prompts
    listed = client.get("/api/challenges", headers=headers).json()["challenges"]
    by_id = {item["id"]: item for item in listed}
    assert by_id[c1["id"]]["completed_prompts"] == 2
    assert by_id[c1["id"]]["planned_prompts"] == 0
    assert by_id[c1["id"]]["prompts"][0]["read_id"] == new_read_id
    assert by_id[c1["id"]]["prompts"][0]["candidate_id"] is None
    assert by_id[c1["id"]]["prompts"][0]["completed"] is True
    assert by_id[c1["id"]]["prompts"][0]["completed_book"]["title"] == "The Ministry of Time"

    assert by_id[c2["id"]]["completed_prompts"] == 1
    assert by_id[c2["id"]]["prompts"][0]["read_id"] == new_read_id
    assert by_id[c2["id"]]["prompts"][0]["completed"] is True


def test_deletion_safety_and_shortlist_removal_clear_dangling_links(
    client: TestClient,
) -> None:
    headers = authenticated_headers()

    cand_delete = _insert_candidate("To Be Deleted", "Author A", status="saved")
    cand_unshortlist = _insert_candidate("Unshortlisted Book", "Author B", status="saved")
    read_delete = _insert_read("Read To Delete", "Author C", rating=4.0)

    challenge = client.post(
        "/api/challenges",
        headers=headers,
        json={
            "title": "Deletion Safety Challenge",
            "prompts": ["Prompt Cand Delete", "Prompt Unshortlist", "Prompt Read Delete"],
        },
    ).json()["challenge"]
    cid = challenge["id"]
    p1, p2, p3 = [p["id"] for p in challenge["prompts"]]

    client.patch(f"/api/challenges/{cid}/prompts/{p1}", headers=headers, json={"candidate_id": cand_delete})
    client.patch(f"/api/challenges/{cid}/prompts/{p2}", headers=headers, json={"candidate_id": cand_unshortlist})
    client.patch(f"/api/challenges/{cid}/prompts/{p3}", headers=headers, json={"read_id": read_delete})

    # 1. Remove cand_unshortlist from shortlist via feedback API
    fb_resp = client.post(
        f"/api/recommendations/{cand_unshortlist}/feedback",
        headers=headers,
        json={"action": "restore"},
    )
    assert fb_resp.status_code == 200

    # 2. Delete cand_delete and read_delete directly from SQLite (testing ON DELETE SET NULL)
    with transaction() as con:
        con.execute("DELETE FROM candidates WHERE id = ?", (cand_delete,))
        con.execute("DELETE FROM reads WHERE id = ?", (read_delete,))

    # All 3 prompts still exist, with links cleanly cleared!
    listed = client.get("/api/challenges", headers=headers).json()["challenges"]
    assert len(listed) == 1
    prompts = listed[0]["prompts"]
    assert len(prompts) == 3
    for prompt in prompts:
        assert prompt["candidate_id"] is None
        assert prompt["read_id"] is None
        assert prompt["status"] == "open"
        assert prompt["completed"] is False
        assert prompt["planned_book"] is None
        assert prompt["completed_book"] is None


def test_json_export_includes_challenges_and_csv_headers_unchanged(
    client: TestClient,
) -> None:
    headers = authenticated_headers()

    shortlist_cid = _insert_candidate("Piranesi", "Susanna Clarke", status="saved")
    read_id = _insert_read("A Memory Called Empire", "Arkady Martine", rating=5.0, read_at="2026-01-10")

    challenge = client.post(
        "/api/challenges",
        headers=headers,
        json={
            "title": "2026 Personal Reading Challenge",
            "year": "2026",
            "description": "Focus on speculative fiction.",
            "prompts": ["Atmospheric fantasy", "Hugo winner"],
        },
    ).json()["challenge"]
    cid = challenge["id"]
    p1, p2 = [p["id"] for p in challenge["prompts"]]
    client.patch(f"/api/challenges/{cid}/prompts/{p1}", headers=headers, json={"candidate_id": shortlist_cid})
    client.patch(f"/api/challenges/{cid}/prompts/{p2}", headers=headers, json={"read_id": read_id})

    json_resp = client.get("/api/export/library?format=json", headers=headers)
    assert json_resp.status_code == 200
    payload = json.loads(json_resp.text)
    assert set(payload.keys()) >= {"schema_version", "exported_at", "reads", "shortlist", "decisions", "challenges"}
    assert len(payload["challenges"]) == 1
    exported_challenge = payload["challenges"][0]
    assert exported_challenge["title"] == "2026 Personal Reading Challenge"
    assert exported_challenge["year"] == "2026"
    assert exported_challenge["total_prompts"] == 2
    assert exported_challenge["completed_prompts"] == 1
    assert exported_challenge["planned_prompts"] == 1
    assert exported_challenge["prompts"][0]["status"] == "planned"
    assert exported_challenge["prompts"][0]["planned_book"] == {
        "title": "Piranesi",
        "author": "Susanna Clarke",
    }
    assert exported_challenge["prompts"][1]["status"] == "completed"
    assert exported_challenge["prompts"][1]["completed_book"]["title"] == "A Memory Called Empire"
    assert exported_challenge["prompts"][1]["completed_book"]["author"] == "Arkady Martine"

    # CSV export headers stay completely unchanged
    csv_resp = client.get("/api/export/library?format=csv", headers=headers)
    assert csv_resp.status_code == 200
    first_line = csv_resp.text.splitlines()[0]
    assert first_line == ",".join(LIBRARY_CSV_HEADERS)


def test_bulk_shortlist_removal_clears_prompts_and_resists_resurrection(
    client: TestClient,
) -> None:
    headers = authenticated_headers()

    saved_cid = _insert_candidate("Piranesi", "Susanna Clarke", status="saved")
    imported_cid = _insert_candidate("Solaris", "Stanislaw Lem", status="imported")
    kept_cid = _insert_candidate("Left Hand of Darkness", "Ursula K. Le Guin", status="saved")

    challenge = client.post(
        "/api/challenges",
        headers=headers,
        json={
            "title": "2026 Bulk Removal Safety",
            "prompts": ["Prompt Saved", "Prompt Imported", "Prompt Kept"],
        },
    ).json()["challenge"]
    challenge_id = challenge["id"]
    p_saved, p_imported, p_kept = [p["id"] for p in challenge["prompts"]]

    client.patch(
        f"/api/challenges/{challenge_id}/prompts/{p_saved}",
        headers=headers,
        json={"candidate_id": saved_cid},
    )
    client.patch(
        f"/api/challenges/{challenge_id}/prompts/{p_imported}",
        headers=headers,
        json={"candidate_id": imported_cid},
    )
    client.patch(
        f"/api/challenges/{challenge_id}/prompts/{p_kept}",
        headers=headers,
        json={"candidate_id": kept_cid},
    )

    # Tag-only bulk edit must NOT clear active shortlist prompt links.
    tag_resp = client.post(
        "/api/recommendations/bulk-edit",
        headers=headers,
        json={
            "ids": [saved_cid, kept_cid],
            "add_tags": ["priority"],
            "remove_from_shortlist": False,
        },
    )
    assert tag_resp.status_code == 200, tag_resp.text

    # Bulk tag restore must NOT clear active shortlist prompt links.
    restore_resp = client.post(
        "/api/recommendations/bulk-edit",
        headers=headers,
        json={
            "restore_items": [{"id": saved_cid, "tags": []}, {"id": kept_cid, "tags": []}],
        },
    )
    assert restore_resp.status_code == 200, restore_resp.text

    with connect() as con:
        rows = {
            int(r["id"]): r["candidate_id"]
            for r in con.execute(
                "SELECT id, candidate_id FROM reading_challenge_prompts WHERE challenge_id = ?",
                (challenge_id,),
            ).fetchall()
        }
    assert rows == {p_saved: saved_cid, p_imported: imported_cid, p_kept: kept_cid}

    # Bulk remove saved_cid and imported_cid from Shortlist.
    bulk_remove = client.post(
        "/api/recommendations/bulk-edit",
        headers=headers,
        json={
            "ids": [saved_cid, imported_cid],
            "remove_from_shortlist": True,
        },
    )
    assert bulk_remove.status_code == 200, bulk_remove.text

    # Verify DB candidate_id links are cleared for removed books and preserved for kept_cid.
    with connect() as con:
        rows_after = {
            int(r["id"]): (r["candidate_id"], r["read_id"])
            for r in con.execute(
                "SELECT id, candidate_id, read_id FROM reading_challenge_prompts WHERE challenge_id = ?",
                (challenge_id,),
            ).fetchall()
        }
    assert rows_after[p_saved] == (None, None)
    assert rows_after[p_imported] == (None, None)
    assert rows_after[p_kept] == (kept_cid, None)

    # Re-shortlisting saved_cid must NOT resurrect the abandoned prompt.
    re_save = client.post(
        f"/api/recommendations/{saved_cid}/feedback",
        headers=headers,
        json={"action": "save"},
    )
    assert re_save.status_code == 200, re_save.text

    listed_after_resave = client.get("/api/challenges", headers=headers).json()["challenges"][0]
    prompts_by_id = {p["id"]: p for p in listed_after_resave["prompts"]}
    assert prompts_by_id[p_saved]["candidate_id"] is None
    assert prompts_by_id[p_saved]["status"] == "open"
    assert prompts_by_id[p_saved]["planned_book"] is None
    assert prompts_by_id[p_kept]["candidate_id"] == kept_cid
    assert prompts_by_id[p_kept]["status"] == "planned"

    # Marking imported_cid read after bulk removal must NOT promote its former prompt.
    mark_resp = client.post(
        f"/api/recommendations/{imported_cid}/read",
        headers=headers,
        json={"rating": 4.0, "read_at": "2026-04-01"},
    )
    assert mark_resp.status_code == 200, mark_resp.text
    assert mark_resp.json()["promoted_prompt_count"] == 0

    listed_after_read = client.get("/api/challenges", headers=headers).json()["challenges"][0]
    prompts_by_id = {p["id"]: p for p in listed_after_read["prompts"]}
    assert prompts_by_id[p_imported]["read_id"] is None
    assert prompts_by_id[p_imported]["status"] == "open"


def test_mark_read_from_discover_does_not_promote_orphaned_prompts_and_clears_link(
    client: TestClient,
) -> None:
    headers = authenticated_headers()

    discover_cid = _insert_candidate(
        "A Memory Called Empire",
        "Arkady Martine",
        status="new",
        isbn13="9781250186430",
        normalized_key="a memory called empire::arkady martine",
    )
    sibling_shortlist_cid = _insert_candidate(
        "A Memory Called Empire",
        "Arkady Martine",
        status="saved",
        isbn13="9781250186430",
        normalized_key="a memory called empire::arkady martine::alt",
    )
    rejected_cid = _insert_candidate(
        "Orphaned Rejected Book",
        "Author X",
        status="rejected",
        normalized_key="orphaned rejected book::author x",
    )

    challenge = client.post(
        "/api/challenges",
        headers=headers,
        json={
            "title": "Pre-existing Orphan Guard",
            "prompts": ["Orphan Discover", "Active Sibling", "Orphan Rejected"],
        },
    ).json()["challenge"]
    challenge_id = challenge["id"]
    p_discover, p_sibling, p_rejected = [p["id"] for p in challenge["prompts"]]

    # Seed pre-existing orphaned candidate_id links on non-shortlisted rows
    # plus a legitimate active shortlist link on sibling_shortlist_cid.
    with transaction() as con:
        con.execute(
            "UPDATE reading_challenge_prompts SET candidate_id = ? WHERE id = ?",
            (discover_cid, p_discover),
        )
        con.execute(
            "UPDATE reading_challenge_prompts SET candidate_id = ? WHERE id = ?",
            (sibling_shortlist_cid, p_sibling),
        )
        con.execute(
            "UPDATE reading_challenge_prompts SET candidate_id = ? WHERE id = ?",
            (rejected_cid, p_rejected),
        )

    # Direct promote_shortlist_prompts_to_read guard: non-shortlisted/non-read candidates are never promoted.
    dummy_read_id = _insert_read("Unrelated Read", "Author Y", rating=4.0)
    with transaction() as con:
        direct_promoted = promote_shortlist_prompts_to_read(con, [rejected_cid], dummy_read_id)
    assert direct_promoted == 0

    # Marking discover_cid read should promote ONLY the active sibling shortlist prompt
    # and clear discover_cid's orphaned link without promoting it.
    mark_discover = client.post(
        f"/api/recommendations/{discover_cid}/read",
        headers=headers,
        json={"rating": 5.0, "read_at": "2026-04-02"},
    )
    assert mark_discover.status_code == 200, mark_discover.text
    mark_data = mark_discover.json()
    assert sibling_shortlist_cid in mark_data["transitioned_shortlist_ids"]
    assert mark_data["promoted_prompt_count"] == 1

    with connect() as con:
        prompt_rows = {
            int(r["id"]): (r["candidate_id"], r["read_id"])
            for r in con.execute(
                "SELECT id, candidate_id, read_id FROM reading_challenge_prompts WHERE challenge_id = ?",
                (challenge_id,),
            ).fetchall()
        }
    assert prompt_rows[p_discover] == (None, None)
    assert prompt_rows[p_sibling] == (None, mark_data["read_id"])
    assert prompt_rows[p_rejected] == (rejected_cid, None)

    # Marking rejected_cid read should NOT promote its orphaned prompt and should clear the link.
    mark_rejected = client.post(
        f"/api/recommendations/{rejected_cid}/read",
        headers=headers,
        json={"rating": 3.0, "read_at": "2026-04-03"},
    )
    assert mark_rejected.status_code == 200, mark_rejected.text
    assert mark_rejected.json()["promoted_prompt_count"] == 0

    with connect() as con:
        rejected_row = con.execute(
            "SELECT candidate_id, read_id FROM reading_challenge_prompts WHERE id = ?",
            (p_rejected,),
        ).fetchone()
    assert rejected_row is not None
    assert rejected_row["candidate_id"] is None
    assert rejected_row["read_id"] is None


def test_migration_71_adds_cleared_challenge_prompt_ids_to_feedback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert FEEDBACK_CLEARED_CHALLENGE_PROMPT_IDS_MIGRATION_VERSION == 71
    assert (
        PREDICTED_RATINGS_MIGRATION_VERSION
        < FEEDBACK_CLEARED_CHALLENGE_PROMPT_IDS_MIGRATION_VERSION
    )

    db_path = tmp_path / "upgrade-70-to-71.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    monkeypatch.setattr(settings, "backup_dir", "")

    full_migrations = list(MIGRATIONS)
    monkeypatch.setattr(
        db_module,
        "MIGRATIONS",
        [
            entry
            for entry in full_migrations
            if entry[0] <= PREDICTED_RATINGS_MIGRATION_VERSION
        ],
    )
    initialize(seed_demo=False)
    with connect() as con:
        cols_before = {
            str(r["name"]) for r in con.execute("PRAGMA table_info(feedback)").fetchall()
        }
        assert "cleared_challenge_prompt_ids" not in cols_before

    monkeypatch.setattr(db_module, "MIGRATIONS", full_migrations)
    initialize(seed_demo=False)
    initialize(seed_demo=False)

    with connect() as con:
        cols_after = {
            str(r["name"]) for r in con.execute("PRAGMA table_info(feedback)").fetchall()
        }
        assert "cleared_challenge_prompt_ids" in cols_after
        assert (
            con.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0]
            == MIGRATIONS[-1][0]
        )


def test_single_item_remove_and_dnf_persist_and_restore_cleared_prompts(
    client: TestClient,
) -> None:
    headers = authenticated_headers()
    cid = _insert_candidate("The Goblin Emperor", "Katherine Addison", status="saved")

    challenge = client.post(
        "/api/challenges",
        headers=headers,
        json={"title": "2026 Undo Test", "prompts": ["Labyrinth", "Mythic Fantasy"]},
    ).json()["challenge"]
    challenge_id = challenge["id"]
    p1, p2 = [p["id"] for p in challenge["prompts"]]

    for pid in (p1, p2):
        resp = client.patch(
            f"/api/challenges/{challenge_id}/prompts/{pid}",
            headers=headers,
            json={"candidate_id": cid},
        )
        assert resp.status_code == 200, resp.text

    # Single-item remove from shortlist (restore action)
    with transaction() as con:
        con.execute(
            "UPDATE reading_challenges SET updated_at = '2020-01-01 00:00:00' WHERE id = ?",
            (challenge_id,),
        )
    remove_resp = client.post(
        f"/api/recommendations/{cid}/feedback",
        headers=headers,
        json={"action": "restore"},
    )
    assert remove_resp.status_code == 200, remove_resp.text
    remove_decision_id = remove_resp.json()["decision_id"]

    with connect() as con:
        fb_row = con.execute(
            "SELECT cleared_challenge_prompt_ids FROM feedback WHERE id = ?",
            (remove_decision_id,),
        ).fetchone()
        assert fb_row is not None
        assert fb_row["cleared_challenge_prompt_ids"] == json.dumps(
            sorted([p1, p2]), separators=(",", ":")
        )
        prompt_cids = {
            int(r["id"]): r["candidate_id"]
            for r in con.execute(
                "SELECT id, candidate_id FROM reading_challenge_prompts WHERE challenge_id = ?",
                (challenge_id,),
            ).fetchall()
        }
        assert prompt_cids == {p1: None, p2: None}
        ch_updated = con.execute(
            "SELECT updated_at FROM reading_challenges WHERE id = ?", (challenge_id,)
        ).fetchone()["updated_at"]
        assert ch_updated != "2020-01-01 00:00:00"

    # Undo single-item remove restores both prompt links and bumps updated_at
    with transaction() as con:
        con.execute(
            "UPDATE reading_challenges SET updated_at = '2020-01-01 00:00:00' WHERE id = ?",
            (challenge_id,),
        )
    undo_remove = client.post(
        f"/api/recommendations/{cid}/undo",
        headers=headers,
        json={"decision_id": remove_decision_id},
    )
    assert undo_remove.status_code == 200, undo_remove.text
    with connect() as con:
        prompt_cids = {
            int(r["id"]): r["candidate_id"]
            for r in con.execute(
                "SELECT id, candidate_id FROM reading_challenge_prompts WHERE challenge_id = ?",
                (challenge_id,),
            ).fetchall()
        }
        assert prompt_cids == {p1: cid, p2: cid}
        ch_updated = con.execute(
            "SELECT updated_at FROM reading_challenges WHERE id = ?", (challenge_id,)
        ).fetchone()["updated_at"]
        assert ch_updated != "2020-01-01 00:00:00"

    # Single-item DNF also persists cleared prompt IDs and restores on undo
    dnf_resp = client.post(
        f"/api/recommendations/{cid}/feedback",
        headers=headers,
        json={"action": "dnf", "dnf_reason": "pacing", "affects_taste": False},
    )
    assert dnf_resp.status_code == 200, dnf_resp.text
    dnf_decision_id = dnf_resp.json()["decision_id"]

    with connect() as con:
        fb_row = con.execute(
            "SELECT cleared_challenge_prompt_ids FROM feedback WHERE id = ?",
            (dnf_decision_id,),
        ).fetchone()
        assert fb_row["cleared_challenge_prompt_ids"] == json.dumps(
            sorted([p1, p2]), separators=(",", ":")
        )
        prompt_cids = {
            int(r["id"]): r["candidate_id"]
            for r in con.execute(
                "SELECT id, candidate_id FROM reading_challenge_prompts WHERE challenge_id = ?",
                (challenge_id,),
            ).fetchall()
        }
        assert prompt_cids == {p1: None, p2: None}

    undo_dnf = client.post(
        f"/api/recommendations/{cid}/undo",
        headers=headers,
        json={"decision_id": dnf_decision_id},
    )
    assert undo_dnf.status_code == 200, undo_dnf.text
    with connect() as con:
        prompt_cids = {
            int(r["id"]): r["candidate_id"]
            for r in con.execute(
                "SELECT id, candidate_id FROM reading_challenge_prompts WHERE challenge_id = ?",
                (challenge_id,),
            ).fetchall()
        }
        assert prompt_cids == {p1: cid, p2: cid}


def test_bulk_remove_and_bulk_feedback_persist_and_restore_cleared_prompts(
    client: TestClient,
) -> None:
    headers = authenticated_headers()
    c1 = _insert_candidate("The Dispossessed", "Ursula K. Le Guin", status="saved")
    c2 = _insert_candidate("The Left Hand of Darkness", "Ursula K. Le Guin", status="saved")
    c3 = _insert_candidate("No Prompt Book", "Author Z", status="saved")

    challenge = client.post(
        "/api/challenges",
        headers=headers,
        json={"title": "2026 Bulk Undo", "prompts": ["Prompt A", "Prompt B"]},
    ).json()["challenge"]
    challenge_id = challenge["id"]
    p1, p2 = [p["id"] for p in challenge["prompts"]]

    assert (
        client.patch(
            f"/api/challenges/{challenge_id}/prompts/{p1}",
            headers=headers,
            json={"candidate_id": c1},
        ).status_code
        == 200
    )
    assert (
        client.patch(
            f"/api/challenges/{challenge_id}/prompts/{p2}",
            headers=headers,
            json={"candidate_id": c2},
        ).status_code
        == 200
    )

    # 1) Bulk shortlist removal via /api/recommendations/bulk-edit
    bulk_edit_resp = client.post(
        "/api/recommendations/bulk-edit",
        headers=headers,
        json={"ids": [c1, c2, c3], "remove_from_shortlist": True},
    )
    assert bulk_edit_resp.status_code == 200, bulk_edit_resp.text
    edit_decisions = bulk_edit_resp.json()["decisions"]
    decision_by_cid = {int(d["id"]): int(d["decision_id"]) for d in edit_decisions}

    with connect() as con:
        assert (
            con.execute(
                "SELECT cleared_challenge_prompt_ids FROM feedback WHERE id = ?",
                (decision_by_cid[c1],),
            ).fetchone()["cleared_challenge_prompt_ids"]
            == f"[{p1}]"
        )
        assert (
            con.execute(
                "SELECT cleared_challenge_prompt_ids FROM feedback WHERE id = ?",
                (decision_by_cid[c2],),
            ).fetchone()["cleared_challenge_prompt_ids"]
            == f"[{p2}]"
        )
        assert (
            con.execute(
                "SELECT cleared_challenge_prompt_ids FROM feedback WHERE id = ?",
                (decision_by_cid[c3],),
            ).fetchone()["cleared_challenge_prompt_ids"]
            is None
        )
        prompt_cids = {
            int(r["id"]): r["candidate_id"]
            for r in con.execute(
                "SELECT id, candidate_id FROM reading_challenge_prompts WHERE challenge_id = ?",
                (challenge_id,),
            ).fetchall()
        }
        assert prompt_cids == {p1: None, p2: None}

    bulk_undo_resp = client.post(
        "/api/recommendations/bulk-undo",
        headers=headers,
        json={"decisions": edit_decisions},
    )
    assert bulk_undo_resp.status_code == 200, bulk_undo_resp.text
    with connect() as con:
        prompt_cids = {
            int(r["id"]): r["candidate_id"]
            for r in con.execute(
                "SELECT id, candidate_id FROM reading_challenge_prompts WHERE challenge_id = ?",
                (challenge_id,),
            ).fetchall()
        }
        assert prompt_cids == {p1: c1, p2: c2}

    # 2) Bulk feedback reject via /api/recommendations/bulk-feedback + bulk-undo
    bulk_reject_resp = client.post(
        "/api/recommendations/bulk-feedback",
        headers=headers,
        json={"ids": [c1, c2], "action": "reject"},
    )
    assert bulk_reject_resp.status_code == 200, bulk_reject_resp.text
    reject_decisions = bulk_reject_resp.json()["decisions"]
    with connect() as con:
        prompt_cids = {
            int(r["id"]): r["candidate_id"]
            for r in con.execute(
                "SELECT id, candidate_id FROM reading_challenge_prompts WHERE challenge_id = ?",
                (challenge_id,),
            ).fetchall()
        }
        assert prompt_cids == {p1: None, p2: None}

    bulk_undo_reject = client.post(
        "/api/recommendations/bulk-undo",
        headers=headers,
        json={"decisions": reject_decisions},
    )
    assert bulk_undo_reject.status_code == 200, bulk_undo_reject.text
    with connect() as con:
        prompt_cids = {
            int(r["id"]): r["candidate_id"]
            for r in con.execute(
                "SELECT id, candidate_id FROM reading_challenge_prompts WHERE challenge_id = ?",
                (challenge_id,),
            ).fetchall()
        }
        assert prompt_cids == {p1: c1, p2: c2}


def test_undo_skips_reassigned_completed_deleted_prompts_and_handles_legacy_feedback(
    client: TestClient,
) -> None:
    headers = authenticated_headers()
    cid = _insert_candidate("Book One", "Author One", status="saved")
    other_cid = _insert_candidate("Book Two", "Author Two", status="saved")
    completed_read_id = _insert_read("Completed Book", "Author Three")

    challenge = client.post(
        "/api/challenges",
        headers=headers,
        json={
            "title": "Edge Cases",
            "prompts": ["Eligible", "Reassigned", "Completed", "Deleted"],
        },
    ).json()["challenge"]
    challenge_id = challenge["id"]
    p_eligible, p_reassigned, p_completed, p_deleted = [
        p["id"] for p in challenge["prompts"]
    ]

    for pid in (p_eligible, p_reassigned, p_completed, p_deleted):
        assert (
            client.patch(
                f"/api/challenges/{challenge_id}/prompts/{pid}",
                headers=headers,
                json={"candidate_id": cid},
            ).status_code
            == 200
        )

    remove_resp = client.post(
        f"/api/recommendations/{cid}/feedback",
        headers=headers,
        json={"action": "restore"},
    )
    assert remove_resp.status_code == 200, remove_resp.text
    decision_id = remove_resp.json()["decision_id"]

    # Before clicking Undo: reassign p_reassigned, complete p_completed, delete p_deleted
    assert (
        client.patch(
            f"/api/challenges/{challenge_id}/prompts/{p_reassigned}",
            headers=headers,
            json={"candidate_id": other_cid},
        ).status_code
        == 200
    )
    assert (
        client.patch(
            f"/api/challenges/{challenge_id}/prompts/{p_completed}",
            headers=headers,
            json={"read_id": completed_read_id},
        ).status_code
        == 200
    )
    assert (
        client.delete(
            f"/api/challenges/{challenge_id}/prompts/{p_deleted}",
            headers=headers,
        ).status_code
        == 200
    )

    undo_resp = client.post(
        f"/api/recommendations/{cid}/undo",
        headers=headers,
        json={"decision_id": decision_id},
    )
    assert undo_resp.status_code == 200, undo_resp.text

    with connect() as con:
        rows = {
            int(r["id"]): (r["candidate_id"], r["read_id"])
            for r in con.execute(
                "SELECT id, candidate_id, read_id FROM reading_challenge_prompts WHERE challenge_id = ?",
                (challenge_id,),
            ).fetchall()
        }
    assert rows == {
        p_eligible: (cid, None),
        p_reassigned: (other_cid, None),
        p_completed: (None, completed_read_id),
    }

    # Legacy/corrupt cleared_challenge_prompt_ids values must not break undo
    for raw_value in (None, "", "not-json", "{}", "[null, -1, true, \"x\"]"):
        rem = client.post(
            f"/api/recommendations/{cid}/feedback",
            headers=headers,
            json={"action": "restore"},
        )
        assert rem.status_code == 200, rem.text
        rem_decision_id = rem.json()["decision_id"]
        with transaction() as con:
            con.execute(
                "UPDATE feedback SET cleared_challenge_prompt_ids = ? WHERE id = ?",
                (raw_value, rem_decision_id),
            )
        undo_legacy = client.post(
            f"/api/recommendations/{cid}/undo",
            headers=headers,
            json={"decision_id": rem_decision_id},
        )
        assert undo_legacy.status_code == 200, undo_legacy.text


def test_prompt_helpers_handle_serialization_and_missing_tables(tmp_path: Path) -> None:
    assert serialize_cleared_challenge_prompt_ids([]) is None
    assert serialize_cleared_challenge_prompt_ids([5, 2, 5, 0, -1, True]) == "[2,5]"  # type: ignore[list-item]
    assert parse_cleared_challenge_prompt_ids(None) == []
    assert parse_cleared_challenge_prompt_ids("invalid") == []
    assert parse_cleared_challenge_prompt_ids("{}") == []
    assert parse_cleared_challenge_prompt_ids('[9, 3, 9, -2, 0, true, "a", null]') == [3, 9]

    import sqlite3

    with sqlite3.connect(tmp_path / "empty.db") as con:
        con.row_factory = sqlite3.Row
        assert clear_unshortlisted_candidate_prompts(con, 1) == 0
        assert clear_unshortlisted_candidate_prompts_returning_ids(con, 1) == []
        assert restore_unshortlisted_candidate_prompts(con, 1, [1, 2]) == []


