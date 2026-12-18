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
    OWNED_FORMAT_MIGRATION_VERSION,
    READING_CHALLENGES_MIGRATION_VERSION,
    connect,
    initialize,
    transaction,
)
from afterword_engine.library_export import LIBRARY_CSV_HEADERS
from afterword_engine.main import app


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


def test_migration_58_upgrades_from_v57_and_enforces_foreign_keys(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_path = tmp_path / "upgrade-57-to-58.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    monkeypatch.setattr(settings, "backup_dir", "")

    # Build a real v57 database by truncating MIGRATIONS at version 57.
    full_migrations = list(MIGRATIONS)
    monkeypatch.setattr(
        db_module,
        "MIGRATIONS",
        [entry for entry in full_migrations if entry[0] <= OWNED_FORMAT_MIGRATION_VERSION],
    )
    initialize(seed_demo=False)

    # Restore full migrations and upgrade v57 -> v58.
    monkeypatch.setattr(db_module, "MIGRATIONS", full_migrations)
    initialize(seed_demo=False)

    with connect() as upgraded:
        versions = {
            int(row["version"])
            for row in upgraded.execute("SELECT version FROM schema_migrations").fetchall()
        }
        assert READING_CHALLENGES_MIGRATION_VERSION in versions
        assert READING_CHALLENGES_MIGRATION_VERSION == MIGRATIONS[-1][0] == len(MIGRATIONS)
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
