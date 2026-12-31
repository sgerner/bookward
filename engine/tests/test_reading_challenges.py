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
    BOOK_QUOTES_RESURFACE_MIGRATION_VERSION,
    FEEDBACK_CLEARED_CHALLENGE_PROMPT_IDS_MIGRATION_VERSION,
    READING_CHALLENGES_BINGO_MIGRATION_VERSION,
    READING_CHALLENGES_MIGRATION_VERSION,
    SCORING_ARCHIVE_MIGRATION_VERSION,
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

    # Bulk remove saved_cid and imported_cid from Shortlist.
    bulk_remove = client.post(
        "/api/recommendations/bulk-feedback",
        headers=headers,
        json={"ids": [saved_cid, imported_cid], "action": "restore"},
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


def test_migration_70_adds_cleared_challenge_prompt_ids_to_feedback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert FEEDBACK_CLEARED_CHALLENGE_PROMPT_IDS_MIGRATION_VERSION == 71
    assert BOOK_QUOTES_RESURFACE_MIGRATION_VERSION < FEEDBACK_CLEARED_CHALLENGE_PROMPT_IDS_MIGRATION_VERSION

    db_path = tmp_path / "upgrade-69-to-70.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    monkeypatch.setattr(settings, "backup_dir", "")

    full_migrations = list(MIGRATIONS)
    monkeypatch.setattr(
        db_module,
        "MIGRATIONS",
        [
            entry
            for entry in full_migrations
            if entry[0] <= BOOK_QUOTES_RESURFACE_MIGRATION_VERSION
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

    # 1) Bulk shortlist removal via /api/recommendations/bulk-feedback + bulk-undo
    bulk_edit_resp = client.post(
        "/api/recommendations/bulk-feedback",
        headers=headers,
        json={"ids": [c1, c2, c3], "action": "restore"},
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


def test_migration_84_upgrades_from_v83_preserving_list_challenges(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_path = tmp_path / "upgrade-83-to-84.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    monkeypatch.setattr(settings, "backup_dir", "")

    full_migrations = list(MIGRATIONS)
    monkeypatch.setattr(
        db_module,
        "MIGRATIONS",
        [entry for entry in full_migrations if entry[0] <= SCORING_ARCHIVE_MIGRATION_VERSION],
    )
    initialize(seed_demo=False)

    read_id = _insert_read("Legacy read", "Existing author")
    candidate_id = _insert_candidate("Legacy shortlist", "Existing author")
    with transaction() as con:
        assert con.execute("SELECT max(version) FROM schema_migrations").fetchone()[0] == 83
        cur = con.execute(
            "INSERT INTO reading_challenges (title, year, description, archived) "
            "VALUES ('Legacy List', '2026', 'Pre-bingo', 0)"
        )
        cid = int(cur.lastrowid or 0)
        con.execute(
            "INSERT INTO reading_challenge_prompts (challenge_id, title, position) "
            "VALUES (?, 'Legacy Prompt', 0)",
            (cid,),
        )

    monkeypatch.setattr(db_module, "MIGRATIONS", full_migrations)
    initialize(seed_demo=False)

    # Replay startup against the upgraded profile before checking retained data.
    initialize(seed_demo=False)
    with connect() as con:
        assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert not con.execute("PRAGMA foreign_key_check").fetchall()
        assert con.execute(
            "SELECT count(*) FROM schema_migrations WHERE version = 84"
        ).fetchone()[0] == 1
        assert con.execute(
            "SELECT title FROM reads WHERE id = ?", (read_id,)
        ).fetchone()[0] == "Legacy read"
        assert con.execute(
            "SELECT title FROM candidates WHERE id = ?", (candidate_id,)
        ).fetchone()[0] == "Legacy shortlist"
        assert con.execute(
            "SELECT title FROM reading_challenges WHERE id = ?", (cid,)
        ).fetchone()[0] == "Legacy List"
        assert con.execute(
            "SELECT title FROM reading_challenge_prompts WHERE challenge_id = ?", (cid,)
        ).fetchone()[0] == "Legacy Prompt"
        versions = {
            int(row["version"])
            for row in con.execute("SELECT version FROM schema_migrations").fetchall()
        }
        assert READING_CHALLENGES_BINGO_MIGRATION_VERSION in versions
        ch = con.execute(
            "SELECT layout_mode, grid_size, free_center FROM reading_challenges WHERE id = ?",
            (cid,),
        ).fetchone()
        assert ch is not None
        assert ch["layout_mode"] == "list"
        assert ch["grid_size"] is None
        assert ch["free_center"] == 0
        pr = con.execute(
            "SELECT is_free_space FROM reading_challenge_prompts WHERE challenge_id = ?",
            (cid,),
        ).fetchone()
        assert pr is not None
        assert pr["is_free_space"] == 0


def test_bingo_board_creation_sizes_free_center_and_validation(client: TestClient) -> None:
    headers = authenticated_headers()

    # 3x3 with free center and 2 initial prompts
    resp3 = client.post(
        "/api/challenges",
        headers=headers,
        json={
            "title": "3x3 Mini Bingo",
            "year": "2026",
            "layout_mode": "bingo",
            "grid_size": 3,
            "free_center": True,
            "prompts": ["Translated novel", "Debut author"],
        },
    )
    assert resp3.status_code == 201, resp3.text
    ch3 = resp3.json()["challenge"]
    assert ch3["layout_mode"] == "bingo"
    assert ch3["grid_size"] == 3
    assert ch3["free_center"] is True
    assert ch3["total_prompts"] == 9
    assert ch3["completed_prompts"] == 1
    assert ch3["prompts"][0]["title"] == "Translated novel"
    assert (ch3["prompts"][0]["row"], ch3["prompts"][0]["col"]) == (0, 0)
    assert ch3["prompts"][1]["title"] == "Debut author"
    assert (ch3["prompts"][1]["row"], ch3["prompts"][1]["col"]) == (0, 1)
    # Center square at index 4 -> (1, 1)
    center = ch3["prompts"][4]
    assert center["title"] == "Free Space"
    assert center["is_free_space"] is True
    assert center["completed"] is True
    assert center["status"] == "completed"
    assert center["read_id"] is None
    assert (center["row"], center["col"]) == (1, 1)

    # 4x4 ignores free_center (even grid has no center)
    resp4 = client.post(
        "/api/challenges",
        headers=headers,
        json={
            "title": "4x4 Seasonal Bingo",
            "layout_mode": "bingo",
            "grid_size": 4,
            "free_center": True,
        },
    )
    assert resp4.status_code == 201, resp4.text
    ch4 = resp4.json()["challenge"]
    assert ch4["grid_size"] == 4
    assert ch4["free_center"] is False
    assert ch4["total_prompts"] == 16
    assert ch4["completed_prompts"] == 0
    assert all(not p["is_free_space"] for p in ch4["prompts"])
    assert (ch4["prompts"][15]["row"], ch4["prompts"][15]["col"]) == (3, 3)

    # 5x5 with free center -> 25 squares, center at index 12 -> (2, 2)
    resp5 = client.post(
        "/api/challenges",
        headers=headers,
        json={
            "title": "2026 Speculative Bingo",
            "layout_mode": "bingo",
            "grid_size": 5,
            "free_center": True,
        },
    )
    assert resp5.status_code == 201, resp5.text
    ch5 = resp5.json()["challenge"]
    assert ch5["grid_size"] == 5
    assert ch5["free_center"] is True
    assert ch5["total_prompts"] == 25
    assert ch5["completed_prompts"] == 1
    assert ch5["prompts"][12]["is_free_space"] is True
    assert (ch5["prompts"][12]["row"], ch5["prompts"][12]["col"]) == (2, 2)

    # Validation errors
    bad_size = client.post(
        "/api/challenges",
        headers=headers,
        json={"title": "Bad Grid", "layout_mode": "bingo", "grid_size": 6},
    )
    assert bad_size.status_code == 400

    bad_mode = client.post(
        "/api/challenges",
        headers=headers,
        json={"title": "Bad Mode", "layout_mode": "kanban"},
    )
    assert bad_mode.status_code == 400

    too_many = client.post(
        "/api/challenges",
        headers=headers,
        json={
            "title": "Overflow",
            "layout_mode": "bingo",
            "grid_size": 3,
            "prompts": [f"P{i}" for i in range(10)],
        },
    )
    assert too_many.status_code == 400


def test_bingo_lines_diagonals_blackout_and_duplicate_books(client: TestClient) -> None:
    headers = authenticated_headers()
    reads = [
        _insert_read(f"Bingo Read {i}", f"Author {i}")
        for i in range(1, 10)
    ]
    cand_dup = _insert_candidate("Planned Twice", "Some Author", status="saved")

    # Create a 3x3 bingo board with center free space (pos 4 already complete)
    created = client.post(
        "/api/challenges",
        headers=headers,
        json={
            "title": "3x3 Line Test",
            "layout_mode": "bingo",
            "grid_size": 3,
            "free_center": True,
        },
    ).json()["challenge"]
    cid = created["id"]
    pids = [p["id"] for p in created["prompts"]]
    assert created["bingo"] == {
        "grid_size": 3,
        "completed_rows": [],
        "completed_cols": [],
        "main_diagonal": False,
        "anti_diagonal": False,
        "total_bingos": 0,
        "blackout": False,
    }

    # Complete row 0 (positions 0, 1, 2)
    for pos in (0, 1, 2):
        resp = client.patch(
            f"/api/challenges/{cid}/prompts/{pids[pos]}",
            headers=headers,
            json={"read_id": reads[pos]},
        )
        assert resp.status_code == 200, resp.text
    ch = client.get("/api/challenges", headers=headers).json()["challenges"][0]
    assert ch["bingo"]["completed_rows"] == [0]
    assert ch["bingo"]["completed_cols"] == []
    assert ch["bingo"]["main_diagonal"] is False
    assert ch["bingo"]["anti_diagonal"] is False
    assert ch["bingo"]["total_bingos"] == 1
    assert ch["bingo"]["blackout"] is False

    # Complete main diagonal using center free space (pos 0 already done, pos 4 free, add pos 8)
    resp = client.patch(
        f"/api/challenges/{cid}/prompts/{pids[8]}",
        headers=headers,
        json={"read_id": reads[8]},
    )
    assert resp.status_code == 200, resp.text
    ch = client.get("/api/challenges", headers=headers).json()["challenges"][0]
    assert ch["bingo"]["main_diagonal"] is True
    assert ch["bingo"]["total_bingos"] == 2

    # Complete anti-diagonal using center free space (pos 2 already done, pos 4 free, add pos 6)
    # Also deliberately reuse reads[0] on pos 6 to test non-blocking duplicate_read_ids!
    resp = client.patch(
        f"/api/challenges/{cid}/prompts/{pids[6]}",
        headers=headers,
        json={"read_id": reads[0]},
    )
    assert resp.status_code == 200, resp.text
    ch = client.get("/api/challenges", headers=headers).json()["challenges"][0]
    assert ch["bingo"]["anti_diagonal"] is True
    assert ch["bingo"]["total_bingos"] == 3
    assert ch["duplicate_read_ids"] == [reads[0]]
    assert ch["prompts"][0]["is_duplicate_book"] is True
    assert ch["prompts"][6]["is_duplicate_book"] is True
    assert ch["prompts"][1]["is_duplicate_book"] is False

    # Plan same shortlist book on two open squares (pos 3 and pos 5) -> non-blocking duplicate_candidate_ids
    for pos in (3, 5):
        resp = client.patch(
            f"/api/challenges/{cid}/prompts/{pids[pos]}",
            headers=headers,
            json={"candidate_id": cand_dup},
        )
        assert resp.status_code == 200, resp.text
    ch = client.get("/api/challenges", headers=headers).json()["challenges"][0]
    assert ch["duplicate_candidate_ids"] == [cand_dup]
    assert ch["prompts"][3]["is_duplicate_book"] is True
    assert ch["prompts"][5]["is_duplicate_book"] is True

    # Complete remaining squares (pos 3, 5, 7) -> col 0, col 1, col 2, row 1, row 2 + blackout
    for pos in (3, 5, 7):
        resp = client.patch(
            f"/api/challenges/{cid}/prompts/{pids[pos]}",
            headers=headers,
            json={"read_id": reads[pos]},
        )
        assert resp.status_code == 200, resp.text

    ch = client.get("/api/challenges", headers=headers).json()["challenges"][0]
    assert ch["completed_prompts"] == 9
    assert ch["bingo"] == {
        "grid_size": 3,
        "completed_rows": [0, 1, 2],
        "completed_cols": [0, 1, 2],
        "main_diagonal": True,
        "anti_diagonal": True,
        "total_bingos": 8,
        "blackout": True,
    }

    # Verify JSON export includes bingo layout metadata, free-space flags, and bingo summary
    export_resp = client.get("/api/export/library?format=json", headers=headers)
    assert export_resp.status_code == 200, export_resp.text
    exported_ch = export_resp.json()["challenges"][0]
    assert exported_ch["layout_mode"] == "bingo"
    assert exported_ch["grid_size"] == 3
    assert exported_ch["free_center"] is True
    assert exported_ch["bingo"]["total_bingos"] == 8
    assert exported_ch["bingo"]["blackout"] is True
    assert exported_ch["prompts"][4]["is_free_space"] is True
    assert (exported_ch["prompts"][4]["row"], exported_ch["prompts"][4]["col"]) == (1, 1)


def test_bingo_squares_preserve_shortlist_promotion_and_undo(client: TestClient) -> None:
    headers = authenticated_headers()
    cand_id = _insert_candidate("The Left Hand of Darkness", "Ursula K. Le Guin", status="saved")

    created = client.post(
        "/api/challenges",
        headers=headers,
        json={
            "title": "3x3 Promotion Bingo",
            "layout_mode": "bingo",
            "grid_size": 3,
            "free_center": True,
        },
    ).json()["challenge"]
    cid = created["id"]
    p0_id = created["prompts"][0]["id"]

    # Plan candidate on square 0
    plan_resp = client.patch(
        f"/api/challenges/{cid}/prompts/{p0_id}",
        headers=headers,
        json={"candidate_id": cand_id},
    )
    assert plan_resp.status_code == 200, plan_resp.text

    # Unshortlist and undo restores square 0
    rem = client.post(
        f"/api/recommendations/{cand_id}/feedback",
        headers=headers,
        json={"action": "restore"},
    )
    assert rem.status_code == 200, rem.text
    decision_id = rem.json()["decision_id"]
    ch_after_rem = client.get("/api/challenges", headers=headers).json()["challenges"][0]
    assert ch_after_rem["prompts"][0]["candidate_id"] is None

    undo = client.post(
        f"/api/recommendations/{cand_id}/undo",
        headers=headers,
        json={"decision_id": decision_id},
    )
    assert undo.status_code == 200, undo.text
    ch_after_undo = client.get("/api/challenges", headers=headers).json()["challenges"][0]
    assert ch_after_undo["prompts"][0]["candidate_id"] == cand_id

    # Mark read promotes square 0 to completed
    read_id = _insert_read("The Left Hand of Darkness", "Ursula K. Le Guin")
    with transaction() as con:
        promoted = promote_shortlist_prompts_to_read(con, [cand_id], read_id)
    assert promoted == 1
    ch_after_promo = client.get("/api/challenges", headers=headers).json()["challenges"][0]
    assert ch_after_promo["prompts"][0]["read_id"] == read_id
    assert ch_after_promo["prompts"][0]["candidate_id"] is None
    assert ch_after_promo["prompts"][0]["completed"] is True


def test_shortlist_recommendations_challenge_filter_and_prompt_enrichment(
    client: TestClient,
) -> None:
    headers = authenticated_headers()
    cand_multi = _insert_candidate("The Glass Archipelago", "Nadia Vance", status="saved")
    cand_archived_only = _insert_candidate("The Salt Observatory", "Maren Lind", status="saved")
    cand_unassigned = _insert_candidate("The Amber Almanac", "Toby Chen", status="saved")
    with transaction() as con:
        cur = con.execute(
            "INSERT INTO sources(name, url, enabled) VALUES(?, ?, 1)",
            ("Challenge Test Source", "https://example.com/challenge-test.xml"),
        )
        src_id = int(cur.lastrowid or 0)
        con.execute(
            "UPDATE candidates SET source_id = ?, score = 90.0, "
            "genres = '[\"Fantasy\"]', "
            "description = 'A memorable speculative novel with rich atmosphere.', "
            "page_count = 272, "
            "source_url = 'https://example.com/book', "
            "explanation = '[\"Great fit\"]' "
            "WHERE id IN (?, ?, ?)",
            (src_id, cand_multi, cand_archived_only, cand_unassigned),
        )

    active_a = client.post(
        "/api/challenges",
        headers=headers,
        json={
            "title": "2026 Bingo",
            "year": "2026",
            "prompts": ["Labyrinth setting", "Translated fiction"],
        },
    ).json()["challenge"]
    active_b = client.post(
        "/api/challenges",
        headers=headers,
        json={
            "title": "Summer List",
            "year": "2026",
            "prompts": ["Under 300 pages"],
        },
    ).json()["challenge"]
    archived_c = client.post(
        "/api/challenges",
        headers=headers,
        json={
            "title": "2024 Archive",
            "year": "2024",
            "prompts": ["Desert planet"],
        },
    ).json()["challenge"]

    # Assign cand_multi to prompts in both active_a and active_b
    for ch, prompt in (
        (active_a, active_a["prompts"][0]),
        (active_b, active_b["prompts"][0]),
    ):
        resp = client.patch(
            f"/api/challenges/{ch['id']}/prompts/{prompt['id']}",
            headers=headers,
            json={"candidate_id": cand_multi},
        )
        assert resp.status_code == 200, resp.text

    # Assign cand_archived_only to archived_c and then archive archived_c
    resp = client.patch(
        f"/api/challenges/{archived_c['id']}/prompts/{archived_c['prompts'][0]['id']}",
        headers=headers,
        json={"candidate_id": cand_archived_only},
    )
    assert resp.status_code == 200, resp.text
    arch_resp = client.patch(
        f"/api/challenges/{archived_c['id']}",
        headers=headers,
        json={"archived": True},
    )
    assert arch_resp.status_code == 200, arch_resp.text

    # Unfiltered shortlist enriches active prompts only and excludes archived challenges
    all_saved = client.get("/api/recommendations?status=saved", headers=headers)
    assert all_saved.status_code == 200, all_saved.text
    by_id = {int(item["id"]): item for item in all_saved.json()}
    assert by_id[cand_multi]["challenge_prompts"] == [
        {
            "challenge_id": active_a["id"],
            "challenge_title": "2026 Bingo",
            "prompt_id": active_a["prompts"][0]["id"],
            "prompt_title": "Labyrinth setting",
        },
        {
            "challenge_id": active_b["id"],
            "challenge_title": "Summer List",
            "prompt_id": active_b["prompts"][0]["id"],
            "prompt_title": "Under 300 pages",
        },
    ]
    assert by_id[cand_archived_only]["challenge_prompts"] == []
    assert by_id[cand_unassigned]["challenge_prompts"] == []

    # challenge=any returns only books assigned to active challenges
    any_res = client.get("/api/recommendations?status=saved&challenge=any", headers=headers)
    assert any_res.status_code == 200
    assert [int(item["id"]) for item in any_res.json()] == [cand_multi]

    # challenge=none returns unassigned books plus books only in archived challenges
    none_res = client.get("/api/recommendations?status=saved&challenge=none", headers=headers)
    assert none_res.status_code == 200
    assert {int(item["id"]) for item in none_res.json()} == {
        cand_archived_only,
        cand_unassigned,
    }

    # challenge=<active_id> matches only books in that active challenge
    specific_res = client.get(
        f"/api/recommendations?status=saved&challenge={active_b['id']}",
        headers=headers,
    )
    assert specific_res.status_code == 200
    assert [int(item["id"]) for item in specific_res.json()] == [cand_multi]

    # challenge=<archived_id> matches nothing because archived challenges are excluded
    archived_res = client.get(
        f"/api/recommendations?status=saved&challenge={archived_c['id']}",
        headers=headers,
    )
    assert archived_res.status_code == 200
    assert archived_res.json() == []

    # Invalid challenge query param returns 400
    bad_res = client.get(
        "/api/recommendations?status=saved&challenge=not-valid",
        headers=headers,
    )
    assert bad_res.status_code == 400

    # Saved Shortlist filter preset persists challenge_filter and forwards it to Atom feed kwargs
    from afterword_engine.atom_feed import saved_view_query_kwargs
    from afterword_engine.database import validate_saved_filter_preset

    preset = validate_saved_filter_preset(
        {
            "id": "bingo-shortlist",
            "name": "2026 Bingo Shortlist",
            "view": "saved",
            "filters": {"challenge_filter": str(active_a["id"])},
        }
    )
    assert preset["filters"]["challenge_filter"] == str(active_a["id"])
    preset_kwargs = saved_view_query_kwargs(preset, limit=25)[0]
    assert preset_kwargs["challenge"] == str(active_a["id"])

    empty_preset = validate_saved_filter_preset(
        {
            "id": "plain-shortlist",
            "name": "All Shortlist",
            "view": "saved",
            "filters": {"challenge_filter": ""},
        }
    )
    assert "challenge_filter" not in empty_preset["filters"]
    empty_kwargs = saved_view_query_kwargs(empty_preset, limit=25)[0]
    assert "challenge" not in empty_kwargs

    # The filter survives the settings API round trip and narrows the Atom feed
    saved = client.post(
        "/api/settings/filter-presets",
        headers=headers,
        json={
            "operation": "add",
            "name": "Bingo Feed",
            "view": "saved",
            "filters": {"challenge_filter": str(active_a["id"])},
        },
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["preset"]["filters"]["challenge_filter"] == str(active_a["id"])
    preset_id = saved.json()["preset"]["id"]

    token = client.post(
        "/api/settings/feed-tokens", headers=headers, json={"name": "Reader"}
    ).json()["token"]
    feed = client.get(f"/feeds/{token}/views/{preset_id}.atom")
    assert feed.status_code == 200, feed.text
    assert "The Glass Archipelago" in feed.text
    assert "The Amber Almanac" not in feed.text
    assert "The Salt Observatory" not in feed.text


def test_migration_108_upgrades_checklist_schema_and_preserves_existing_challenges(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from afterword_engine.database import (
        OPENLIBRARY_AUTHOR_BACKLIST_CACHE_MIGRATION_VERSION,
        READING_CHALLENGES_CHECKLIST_MIGRATION_VERSION,
    )

    db_path = tmp_path / "upgrade-107-to-108.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    monkeypatch.setattr(settings, "backup_dir", "")

    full_migrations = list(MIGRATIONS)
    monkeypatch.setattr(
        db_module,
        "MIGRATIONS",
        [
            entry
            for entry in full_migrations
            if entry[0] <= OPENLIBRARY_AUTHOR_BACKLIST_CACHE_MIGRATION_VERSION
        ],
    )
    initialize(seed_demo=False)

    with transaction() as con:
        cur = con.execute(
            "INSERT INTO reading_challenges (title, year, layout_mode) "
            "VALUES ('Existing List', '2026', 'list')"
        )
        list_id = int(cur.lastrowid or 0)
        con.execute(
            "INSERT INTO reading_challenge_prompts (challenge_id, title, position) "
            "VALUES (?, 'A debut novel', 0)",
            (list_id,),
        )
        cur2 = con.execute(
            "INSERT INTO reading_challenges (title, layout_mode, grid_size, free_center) "
            "VALUES ('Existing Bingo', 'bingo', 3, 1)"
        )
        bingo_id = int(cur2.lastrowid or 0)
        con.execute(
            "INSERT INTO reading_challenge_prompts "
            "(challenge_id, title, position, is_free_space) "
            "VALUES (?, 'Free Space', 4, 1)",
            (bingo_id,),
        )

    monkeypatch.setattr(db_module, "MIGRATIONS", full_migrations)
    initialize(seed_demo=False)

    with connect() as upgraded:
        versions = {
            int(row["version"])
            for row in upgraded.execute("SELECT version FROM schema_migrations").fetchall()
        }
        assert READING_CHALLENGES_CHECKLIST_MIGRATION_VERSION in versions
        assert upgraded.execute("PRAGMA foreign_key_check").fetchall() == []

        challenges = upgraded.execute(
            "SELECT id, title, layout_mode FROM reading_challenges ORDER BY id ASC"
        ).fetchall()
        assert [(int(r["id"]), r["title"], r["layout_mode"]) for r in challenges] == [
            (list_id, "Existing List", "list"),
            (bingo_id, "Existing Bingo", "bingo"),
        ]
        prompts = upgraded.execute(
            "SELECT challenge_id, title, target_title, target_author, target_isbn, target_work_id "
            "FROM reading_challenge_prompts ORDER BY id ASC"
        ).fetchall()
        assert len(prompts) == 2
        assert prompts[0]["title"] == "A debut novel"
        assert prompts[0]["target_title"] is None

        upgraded.execute(
            "INSERT INTO reading_challenges (title, layout_mode) "
            "VALUES ('Canon Checklist', 'checklist')"
        )
        upgraded.commit()


def test_checklist_line_parsing_and_structured_prompts(client: TestClient) -> None:
    from afterword_engine.reading_challenges import parse_checklist_book_line

    assert parse_checklist_book_line("The Left Hand of Darkness | Ursula K. Le Guin") == (
        "The Left Hand of Darkness",
        "Ursula K. Le Guin",
    )
    assert parse_checklist_book_line("The Three-Body Problem - Cixin Liu") == (
        "The Three-Body Problem",
        "Cixin Liu",
    )
    assert parse_checklist_book_line("Hyperion — Dan Simmons") == (
        "Hyperion",
        "Dan Simmons",
    )
    assert parse_checklist_book_line("A Memory Called Empire by Arkady Martine") == (
        "A Memory Called Empire",
        "Arkady Martine",
    )
    assert parse_checklist_book_line("Stand by Me BY Stephen King") == (
        "Stand by Me",
        "Stephen King",
    )
    assert parse_checklist_book_line("Part I - The Beginning — Ursula K. Le Guin") == (
        "Part I - The Beginning",
        "Ursula K. Le Guin",
    )
    assert parse_checklist_book_line("İstanbul by Orhan Pamuk") == (
        "İstanbul",
        "Orhan Pamuk",
    )
    assert parse_checklist_book_line("- Leading Dash") == ("- Leading Dash", None)
    assert parse_checklist_book_line("Trailing Dash -") == ("Trailing Dash -", None)
    assert parse_checklist_book_line("\t" * 20000 + "Dune") == ("Dune", None)
    assert parse_checklist_book_line("Dune") == ("Dune", None)

    headers = authenticated_headers()
    resp = client.post(
        "/api/challenges",
        headers=headers,
        json={
            "title": "Hugo Essentials",
            "layout_mode": "checklist",
            "prompts": [
                "The Left Hand of Darkness | Ursula K. Le Guin",
                "The Three-Body Problem - Cixin Liu",
                "Hyperion by Dan Simmons",
                {
                    "title": "Ancillary Justice",
                    "target_title": "Ancillary Justice",
                    "target_author": "Ann Leckie",
                    "target_isbn": "978-0-316-24662-0",
                    "target_work_id": "OL16813499W",
                },
            ],
        },
    )
    assert resp.status_code == 201, resp.text
    ch = resp.json()["challenge"]
    assert ch["layout_mode"] == "checklist"
    assert ch["total_prompts"] == 4
    assert ch["missing_prompts"] == 4
    assert [(p["title"], p["target_title"], p["target_author"]) for p in ch["prompts"]] == [
        ("The Left Hand of Darkness", "The Left Hand of Darkness", "Ursula K. Le Guin"),
        ("The Three-Body Problem", "The Three-Body Problem", "Cixin Liu"),
        ("Hyperion", "Hyperion", "Dan Simmons"),
        ("Ancillary Justice", "Ancillary Justice", "Ann Leckie"),
    ]
    assert ch["prompts"][3]["target_isbn"] == "9780316246620"
    assert ch["prompts"][3]["target_work_id"] == "/works/OL16813499W"

    # Inline add via Title - Author parses target_title and target_author
    add_resp = client.post(
        f"/api/challenges/{ch['id']}/prompts",
        headers=headers,
        json={"title": "The Stone Sky - N. K. Jemisin"},
    )
    assert add_resp.status_code == 201, add_resp.text
    added = add_resp.json()["prompt"]
    assert added["title"] == "The Stone Sky"
    assert added["target_title"] == "The Stone Sky"
    assert added["target_author"] == "N. K. Jemisin"
    assert added["status"] == "missing"

    # Inline edit parses updated Title - Author
    patch_resp = client.patch(
        f"/api/challenges/{ch['id']}/prompts/{added['id']}",
        headers=headers,
        json={"title": "The Obelisk Gate | N. K. Jemisin"},
    )
    assert patch_resp.status_code == 200, patch_resp.text
    edited = patch_resp.json()["prompt"]
    assert edited["title"] == "The Obelisk Gate"
    assert edited["target_title"] == "The Obelisk Gate"
    assert edited["target_author"] == "N. K. Jemisin"


def test_checklist_auto_matching_owned_and_manual_override(client: TestClient) -> None:
    headers = authenticated_headers()

    # Read #1: matches by title + author, owned via reads.owned = 1
    r1 = _insert_read("The Left Hand of Darkness", "Ursula K. Le Guin", rating=5.0)
    with transaction() as con:
        con.execute("UPDATE reads SET owned = 1 WHERE id = ?", (r1,))

    # Read #2: matches by read_metadata.verified_work_id, owned via active book_copies
    from afterword_engine.identity import read_metadata_identity_hash

    r2 = _insert_read("Different Edition Title", "Frank Herbert", rating=4.5)
    r2_hash = read_metadata_identity_hash(
        {
            "title": "Different Edition Title",
            "author": "Frank Herbert",
            "isbn": "",
            "openlibrary_work_id": "",
        }
    )
    with transaction() as con:
        con.execute(
            "INSERT INTO read_metadata "
            "(read_id, verified_work_id, identity_provider, identity_provider_id, identity_hash) "
            "VALUES (?, ?, 'openlibrary', ?, ?)",
            (r2, "/works/OL893415W", "/works/OL893415W", r2_hash),
        )
        con.execute(
            "INSERT INTO book_copies (read_id, is_primary, book_format) VALUES (?, 1, 'print')",
            (r2,),
        )

    # Read #3: matches by title + author, only has a deaccessioned copy (should NOT count as owned)
    r3 = _insert_read("Neuromancer", "William Gibson", rating=4.0)
    with transaction() as con:
        con.execute(
            "INSERT INTO book_copies (read_id, is_primary, disposition_status) "
            "VALUES (?, 1, 'donated')",
            (r3,),
        )

    # Shortlisted candidate: owned via candidates.owned = 1
    c1 = _insert_candidate("The Dispossessed", "Ursula K. Le Guin", status="saved")
    with transaction() as con:
        con.execute("UPDATE candidates SET owned = 1 WHERE id = ?", (c1,))

    # Another read for manual override of a translated edition
    translated_read = _insert_read("Le Problème à trois corps", "Cixin Liu", rating=5.0)

    create_resp = client.post(
        "/api/challenges",
        headers=headers,
        json={
            "title": "Hugo Canon",
            "layout_mode": "checklist",
            "prompts": [
                "The Left Hand of Darkness | Ursula K. Le Guin",
                {
                    "title": "Dune",
                    "target_title": "Dune",
                    "target_author": "Frank Herbert",
                    "target_work_id": "/works/OL893415W",
                },
                "Neuromancer - William Gibson",
                "The Dispossessed - Ursula K. Le Guin",
                "The Three-Body Problem - Cixin Liu",
                "Hyperion - Dan Simmons",
            ],
        },
    )
    assert create_resp.status_code == 201, create_resp.text
    ch = create_resp.json()["challenge"]

    assert ch["total_prompts"] == 6
    assert ch["completed_prompts"] == 3
    assert ch["planned_prompts"] == 1
    assert ch["missing_prompts"] == 2
    assert ch["owned_prompts"] == 3

    by_title = {p["target_title"]: p for p in ch["prompts"]}
    assert by_title["The Left Hand of Darkness"]["status"] == "completed"
    assert by_title["The Left Hand of Darkness"]["owned"] is True
    assert by_title["The Left Hand of Darkness"]["match_source"] == "auto"
    assert by_title["The Left Hand of Darkness"]["completed_book"]["id"] == r1

    assert by_title["Dune"]["status"] == "completed"
    assert by_title["Dune"]["owned"] is True
    assert by_title["Dune"]["completed_book"]["id"] == r2

    assert by_title["Neuromancer"]["status"] == "completed"
    assert by_title["Neuromancer"]["owned"] is False

    assert by_title["The Dispossessed"]["status"] == "planned"
    assert by_title["The Dispossessed"]["owned"] is True
    assert by_title["The Dispossessed"]["planned_book"]["id"] == c1

    assert by_title["The Three-Body Problem"]["status"] == "missing"
    assert by_title["Hyperion"]["status"] == "missing"

    # Manual override: link translated_read to "The Three-Body Problem"
    tbp_id = by_title["The Three-Body Problem"]["id"]
    override_resp = client.patch(
        f"/api/challenges/{ch['id']}/prompts/{tbp_id}",
        headers=headers,
        json={"read_id": translated_read},
    )
    assert override_resp.status_code == 200, override_resp.text
    updated_prompt = override_resp.json()["prompt"]
    assert updated_prompt["status"] == "completed"
    assert updated_prompt["match_source"] == "manual"
    assert updated_prompt["read_id"] == translated_read
    assert updated_prompt["completed_book"]["title"] == "Le Problème à trois corps"

    # Manual override: linking candidate_id on an auto-matched read overrides auto-match
    neuro_id = by_title["Neuromancer"]["id"]
    cand_override = client.patch(
        f"/api/challenges/{ch['id']}/prompts/{neuro_id}",
        headers=headers,
        json={"candidate_id": c1},
    )
    assert cand_override.status_code == 200, cand_override.text
    overridden = cand_override.json()["prompt"]
    assert overridden["status"] == "planned"
    assert overridden["completed"] is False
    assert overridden["match_source"] == "manual"
    assert overridden["candidate_id"] == c1


def test_checklist_one_click_shortlist_deduplication_and_export(
    client: TestClient,
) -> None:
    from afterword_engine.reading_challenges import build_challenges_export_payload

    headers = authenticated_headers()

    _insert_read("Dune", "Frank Herbert", rating=5.0)
    existing_rec = _insert_candidate("A Memory Called Empire", "Arkady Martine", status="recommended")

    ch = client.post(
        "/api/challenges",
        headers=headers,
        json={
            "title": "Sci-Fi Checklist",
            "layout_mode": "checklist",
            "prompts": [
                "Dune - Frank Herbert",
                "Hyperion - Dan Simmons",
                "A Memory Called Empire - Arkady Martine",
            ],
        },
    ).json()["challenge"]
    by_title = {p["target_title"]: p for p in ch["prompts"]}

    # 1. Shortlist missing book -> creates candidate, saves to shortlist, binds candidate_id
    hyp_id = by_title["Hyperion"]["id"]
    s1 = client.post(
        f"/api/challenges/{ch['id']}/prompts/{hyp_id}/shortlist",
        headers=headers,
    )
    assert s1.status_code == 200, s1.text
    body1 = s1.json()
    assert body1["already_shortlisted"] is False
    assert body1["prompt"]["status"] == "planned"
    assert body1["prompt"]["candidate_id"] == body1["candidate_id"]
    assert body1["challenges"][0]["planned_prompts"] == 1
    assert body1["challenges"][0]["missing_prompts"] == 1

    # Calling shortlist again on the same prompt reuses the candidate without duplicating
    s1_again = client.post(
        f"/api/challenges/{ch['id']}/prompts/{hyp_id}/shortlist",
        headers=headers,
    )
    assert s1_again.status_code == 200, s1_again.text
    assert s1_again.json()["candidate_id"] == body1["candidate_id"]
    assert s1_again.json()["already_shortlisted"] is True

    with connect() as con:
        hyp_count = con.execute(
            "SELECT COUNT(*) AS cnt FROM candidates WHERE title = 'Hyperion'"
        ).fetchone()["cnt"]
        assert int(hyp_count) == 1

    # 2. Shortlist missing book that already exists as a 'recommended' candidate -> reuses row
    amce_id = by_title["A Memory Called Empire"]["id"]
    s2 = client.post(
        f"/api/challenges/{ch['id']}/prompts/{amce_id}/shortlist",
        headers=headers,
    )
    assert s2.status_code == 200, s2.text
    assert s2.json()["candidate_id"] == existing_rec
    assert s2.json()["prompt"]["status"] == "planned"
    with connect() as con:
        amce_count = con.execute(
            "SELECT COUNT(*) AS cnt FROM candidates WHERE title = 'A Memory Called Empire'"
        ).fetchone()["cnt"]
        assert int(amce_count) == 1

    # 3. Shortlist book already in Reading History -> 409 Conflict
    dune_id = by_title["Dune"]["id"]
    s3 = client.post(
        f"/api/challenges/{ch['id']}/prompts/{dune_id}/shortlist",
        headers=headers,
    )
    assert s3.status_code == 409

    # 4. Export serialization includes target work metadata and checklist counts
    with connect() as con:
        exported = build_challenges_export_payload(con)
    assert len(exported) == 1
    exp_ch = exported[0]
    assert exp_ch["layout_mode"] == "checklist"
    assert exp_ch["completed_prompts"] == 1
    assert exp_ch["planned_prompts"] == 2
    assert exp_ch["missing_prompts"] == 0
    assert exp_ch["owned_prompts"] == 0
    exp_hyp = next(p for p in exp_ch["prompts"] if p["target_title"] == "Hyperion")
    assert exp_hyp["target_author"] == "Dan Simmons"
    assert exp_hyp["status"] == "planned"
    assert exp_hyp["owned"] is False
    assert exp_hyp["planned_book"]["title"] == "Hyperion"


def test_checklist_ignores_stale_read_metadata_and_quarantined_quality_work_ids(
    client: TestClient,
) -> None:
    headers = authenticated_headers()

    # Read with a stale read_metadata.identity_hash pointing to Dune's work ID
    stale_read_id = _insert_read("Completely Unrelated Read", "Someone Else", rating=4.0)
    with transaction() as con:
        con.execute(
            "INSERT INTO read_metadata "
            "(read_id, verified_work_id, identity_provider, identity_provider_id, identity_hash) "
            "VALUES (?, '/works/OL893415W', 'openlibrary', '/works/OL893415W', 'stale-hash')",
            (stale_read_id,),
        )

    # Shortlisted candidate with a quarantined candidate_quality work ID pointing to Hyperion
    quarantined_cand_id = _insert_candidate(
        "Unrelated Shortlist Entry",
        "Another Author",
        status="saved",
    )
    # Shortlisted candidate with an accepted candidate_quality work ID pointing to Neuromancer
    accepted_cand_id = _insert_candidate(
        "Neuromancer Collector Edition",
        "W. Gibson",
        status="saved",
    )
    with transaction() as con:
        con.execute(
            "INSERT OR REPLACE INTO candidate_quality "
            "(candidate_id, quality_status, openlibrary_work_id, work_id, provider, provider_id) "
            "VALUES (?, 'quarantine', '/works/OL1963268W', '/works/OL1963268W', "
            "'openlibrary', '/works/OL1963268W')",
            (quarantined_cand_id,),
        )
        con.execute(
            "INSERT OR REPLACE INTO candidate_quality "
            "(candidate_id, quality_status, openlibrary_work_id, work_id, provider, provider_id) "
            "VALUES (?, 'accepted', '/works/OL27258W', '/works/OL27258W', "
            "'openlibrary', '/works/OL27258W')",
            (accepted_cand_id,),
        )

    create_resp = client.post(
        "/api/challenges",
        headers=headers,
        json={
            "title": "Identity Hygiene Checklist",
            "layout_mode": "checklist",
            "prompts": [
                {
                    "title": "Dune",
                    "target_title": "Dune",
                    "target_author": "Frank Herbert",
                    "target_work_id": "/works/OL893415W",
                },
                {
                    "title": "Hyperion",
                    "target_title": "Hyperion",
                    "target_author": "Dan Simmons",
                    "target_work_id": "/works/OL1963268W",
                },
                {
                    "title": "Neuromancer",
                    "target_title": "Neuromancer",
                    "target_author": "William Gibson",
                    "target_work_id": "/works/OL27258W",
                },
            ],
        },
    )
    assert create_resp.status_code == 201, create_resp.text
    ch = create_resp.json()["challenge"]
    by_title = {p["target_title"]: p for p in ch["prompts"]}

    assert by_title["Dune"]["status"] == "missing"
    assert by_title["Dune"]["completed"] is False
    assert by_title["Dune"]["completed_book"] is None

    assert by_title["Hyperion"]["status"] == "missing"
    assert by_title["Hyperion"]["planned_book"] is None

    assert by_title["Neuromancer"]["status"] == "planned"
    assert by_title["Neuromancer"]["match_source"] == "auto"
    assert by_title["Neuromancer"]["planned_book"]["id"] == accepted_cand_id


def test_checklist_and_manual_prompts_treat_snoozed_shortlist_as_planned(
    client: TestClient,
) -> None:
    headers = authenticated_headers()

    snoozed_auto_id = _insert_candidate("The Dispossessed", "Ursula K. Le Guin", status="saved")
    snoozed_manual_id = _insert_candidate("Solaris", "Stanislaw Lem", status="saved")
    non_shortlist_deferred_id = _insert_candidate(
        "Rendezvous with Rama",
        "Arthur C. Clarke",
        status="recommended",
    )

    with transaction() as con:
        con.execute(
            "UPDATE candidates SET status = 'maybe_later', defer_return_status = 'saved' "
            "WHERE id = ?",
            (snoozed_auto_id,),
        )
        con.execute(
            "UPDATE candidates SET status = 'maybe_later', defer_return_status = 'recommended' "
            "WHERE id = ?",
            (non_shortlist_deferred_id,),
        )

    create_resp = client.post(
        "/api/challenges",
        headers=headers,
        json={
            "title": "Snoozed Shortlist Checklist",
            "layout_mode": "checklist",
            "prompts": [
                "The Dispossessed - Ursula K. Le Guin",
                "Solaris - Stanislaw Lem",
                "Rendezvous with Rama - Arthur C. Clarke",
            ],
        },
    )
    assert create_resp.status_code == 201, create_resp.text
    ch = create_resp.json()["challenge"]
    by_title = {p["target_title"]: p for p in ch["prompts"]}

    # Auto-matched snoozed shortlist book reports as planned
    assert by_title["The Dispossessed"]["status"] == "planned"
    assert by_title["The Dispossessed"]["match_source"] == "auto"
    assert by_title["The Dispossessed"]["planned_book"]["id"] == snoozed_auto_id
    assert by_title["The Dispossessed"]["planned_book"]["status"] == "maybe_later"

    # Non-shortlist deferred book (defer_return_status='recommended') remains missing
    assert by_title["Rendezvous with Rama"]["status"] == "missing"
    assert by_title["Rendezvous with Rama"]["planned_book"] is None

    # Manually link Solaris while active on shortlist, then snooze it off the shortlist
    solaris_prompt_id = by_title["Solaris"]["id"]
    link_resp = client.patch(
        f"/api/challenges/{ch['id']}/prompts/{solaris_prompt_id}",
        headers=headers,
        json={"candidate_id": snoozed_manual_id},
    )
    assert link_resp.status_code == 200, link_resp.text

    with transaction() as con:
        con.execute(
            "UPDATE candidates SET status = 'maybe_later', defer_return_status = 'saved' "
            "WHERE id = ?",
            (snoozed_manual_id,),
        )

    # list_reading_challenges preserves planned status for manually linked snoozed shortlist book
    list_resp = client.get("/api/challenges", headers=headers)
    assert list_resp.status_code == 200, list_resp.text
    listed = next(item for item in list_resp.json()["challenges"] if item["id"] == ch["id"])
    assert listed["planned_prompts"] == 2
    assert listed["missing_prompts"] == 1
    listed_solaris = next(p for p in listed["prompts"] if p["id"] == solaris_prompt_id)
    assert listed_solaris["status"] == "planned"
    assert listed_solaris["match_source"] == "manual"
    assert listed_solaris["candidate_id"] == snoozed_manual_id
    assert listed_solaris["planned_book"]["id"] == snoozed_manual_id
    assert listed_solaris["planned_book"]["status"] == "maybe_later"

    # Single-prompt read via _get_prompt_by_id (exercised by PATCH) also reports planned
    patch_resp = client.patch(
        f"/api/challenges/{ch['id']}/prompts/{solaris_prompt_id}",
        headers=headers,
        json={"title": "Solaris"},
    )
    assert patch_resp.status_code == 200, patch_resp.text
    patched_solaris = patch_resp.json()["prompt"]
    assert patched_solaris["status"] == "planned"
    assert patched_solaris["match_source"] == "manual"
    assert patched_solaris["candidate_id"] == snoozed_manual_id
    assert patched_solaris["planned_book"]["id"] == snoozed_manual_id
    assert patched_solaris["planned_book"]["status"] == "maybe_later"


@pytest.mark.parametrize("initial_quality_status", ["quarantine", "rejected"])
def test_checklist_shortlist_promotes_exact_key_quarantined_or_rejected_candidate(
    client: TestClient,
    initial_quality_status: str,
) -> None:
    from afterword_engine.identity import normalize_key

    headers = authenticated_headers()
    title = "The Stars My Destination"
    author = "Alfred Bester"
    cand_id = _insert_candidate(
        title,
        author,
        status="recommended",
        normalized_key=normalize_key(title, author),
    )
    with transaction() as con:
        con.execute(
            "INSERT OR REPLACE INTO candidate_quality("
            "candidate_id, quality_status, flags_json, openlibrary_work_id, "
            "metadata_provider, metadata_provider_id"
            ") VALUES (?, ?, '[\"low_confidence\"]', '', '', '')",
            (cand_id, initial_quality_status),
        )

    ch = client.post(
        "/api/challenges",
        headers=headers,
        json={
            "title": "Classic Sci-Fi",
            "layout_mode": "checklist",
            "prompts": [
                {
                    "title": f"{title} - {author}",
                    "target_title": title,
                    "target_author": author,
                    "target_isbn": "0-441-17271-7",
                    "target_work_id": "/works/OL45678W",
                }
            ],
        },
    ).json()["challenge"]
    prompt_id = ch["prompts"][0]["id"]

    res = client.post(
        f"/api/challenges/{ch['id']}/prompts/{prompt_id}/shortlist",
        headers=headers,
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["already_shortlisted"] is False
    assert body["candidate_id"] == cand_id
    assert body["prompt"]["candidate_id"] == cand_id
    assert body["prompt"]["status"] == "planned"

    with connect() as con:
        cand_row = con.execute(
            "SELECT status, isbn13, isbn10 FROM candidates WHERE id = ?",
            (cand_id,),
        ).fetchone()
        # Challenge creation canonicalizes target_isbn to ISBN-13 before shortlisting.
        assert dict(cand_row) == {
            "status": "saved",
            "isbn13": "9780441172719",
            "isbn10": "",
        }
        qual_row = con.execute(
            "SELECT quality_status, flags_json, openlibrary_work_id, "
            "metadata_provider, metadata_provider_id FROM candidate_quality WHERE candidate_id = ?",
            (cand_id,),
        ).fetchone()
        assert dict(qual_row) == {
            "quality_status": "accepted",
            "flags_json": "[]",
            "openlibrary_work_id": "/works/OL45678W",
            "metadata_provider": "openlibrary",
            "metadata_provider_id": "/works/OL45678W",
        }


def test_checklist_shortlist_persists_and_backfills_target_isbns(
    client: TestClient,
) -> None:
    from afterword_engine.identity import normalize_key

    headers = authenticated_headers()
    reused_blank_id = _insert_candidate(
        "The Left Hand of Darkness",
        "Ursula K. Le Guin",
        status="recommended",
        normalized_key=normalize_key("The Left Hand of Darkness", "Ursula K. Le Guin"),
    )
    reused_existing_id = _insert_candidate(
        "The Dispossessed",
        "Ursula K. Le Guin",
        status="recommended",
        isbn13="9780553283686",
        normalized_key=normalize_key("The Dispossessed", "Ursula K. Le Guin"),
    )

    ch = client.post(
        "/api/challenges",
        headers=headers,
        json={
            "title": "ISBN Persistence Checklist",
            "layout_mode": "checklist",
            "prompts": [
                {
                    "title": "A Desolation Called Peace - Arkady Martine",
                    "target_title": "A Desolation Called Peace",
                    "target_author": "Arkady Martine",
                    "target_isbn": "978-0-316-24662-0",
                },
                {
                    "title": "The Left Hand of Darkness - Ursula K. Le Guin",
                    "target_title": "The Left Hand of Darkness",
                    "target_author": "Ursula K. Le Guin",
                    "target_isbn": "0-441-17271-7",
                },
                {
                    "title": "The Dispossessed - Ursula K. Le Guin",
                    "target_title": "The Dispossessed",
                    "target_author": "Ursula K. Le Guin",
                    "target_isbn": "978-0-06-112008-4",
                },
            ],
        },
    ).json()["challenge"]
    by_title = {p["target_title"]: p for p in ch["prompts"]}

    # 1. New insert persists ISBN-13
    r_new = client.post(
        f"/api/challenges/{ch['id']}/prompts/{by_title['A Desolation Called Peace']['id']}/shortlist",
        headers=headers,
    )
    assert r_new.status_code == 200, r_new.text
    new_cand_id = r_new.json()["candidate_id"]

    # 2. Reuse backfills blank ISBN-13 (canonicalized from ISBN-10 target_isbn)
    r_blank = client.post(
        f"/api/challenges/{ch['id']}/prompts/{by_title['The Left Hand of Darkness']['id']}/shortlist",
        headers=headers,
    )
    assert r_blank.status_code == 200, r_blank.text
    assert r_blank.json()["candidate_id"] == reused_blank_id

    # 3. Reuse preserves existing non-empty ISBN-13 without overwriting it
    r_existing = client.post(
        f"/api/challenges/{ch['id']}/prompts/{by_title['The Dispossessed']['id']}/shortlist",
        headers=headers,
    )
    assert r_existing.status_code == 200, r_existing.text
    assert r_existing.json()["candidate_id"] == reused_existing_id

    with connect() as con:
        assert dict(
            con.execute(
                "SELECT isbn13, isbn10 FROM candidates WHERE id = ?", (new_cand_id,)
            ).fetchone()
        ) == {"isbn13": "9780316246620", "isbn10": ""}
        assert dict(
            con.execute(
                "SELECT isbn13, isbn10 FROM candidates WHERE id = ?", (reused_blank_id,)
            ).fetchone()
        ) == {"isbn13": "9780441172719", "isbn10": ""}
        assert dict(
            con.execute(
                "SELECT isbn13, isbn10 FROM candidates WHERE id = ?", (reused_existing_id,)
            ).fetchone()
        ) == {"isbn13": "9780553283686", "isbn10": ""}
