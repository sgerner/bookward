from __future__ import annotations

import csv
import io
import json
import sqlite3
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from auth_helpers import authenticated_headers

from afterword_engine import custom_lists as custom_lists_module
from afterword_engine import embeddings, profiles, scoring
from afterword_engine.config import settings
from afterword_engine.custom_lists import (
    CUSTOM_LIST_NOTE_MERGE_SEPARATOR,
    MAX_CUSTOM_LIST_DESCRIPTION_LENGTH,
    MAX_CUSTOM_LIST_ITEM_NOTE_LENGTH,
    MAX_CUSTOM_LIST_NAME_LENGTH,
    add_custom_list_item_in_connection,
    create_custom_list_in_connection,
    get_custom_list_detail_in_connection,
    list_custom_lists_in_connection,
    validate_smart_list_rules,
)
from afterword_engine.database import (
    CUSTOM_LISTS_MIGRATION_VERSION,
    MIGRATIONS,
    connect,
    initialize,
    purge_demo_reads,
    reset_profile_history,
    transaction,
)
from afterword_engine.identity import read_metadata_identity_hash
from afterword_engine.library_export import build_library_export_payload
from afterword_engine.main import app
from afterword_engine.tenancy import profile_scope


@pytest.fixture()
def database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "custom-lists.db"))
    monkeypatch.setattr(settings, "backup_dir", str(tmp_path / "backups"))
    initialize(seed_demo=False)
    profiles.initialize_auth()
    return settings.db


def _seed_books() -> dict[str, int]:
    with transaction() as con:
        r1 = con.execute(
            "INSERT INTO reads (title, author, rating, read_at, source) "
            "VALUES (?, ?, ?, ?, ?)",
            ("The Left Hand of Darkness", "Ursula K. Le Guin", 5.0, "2026-01-10", "manual"),
        ).lastrowid
        r2 = con.execute(
            "INSERT INTO reads (title, author, rating, read_at, source) "
            "VALUES (?, ?, ?, ?, ?)",
            ("Piranesi", "Susanna Clarke", 4.5, "2026-02-01", "manual"),
        ).lastrowid
        c1 = con.execute(
            "INSERT INTO candidates (title, author, status, normalized_key) "
            "VALUES (?, ?, ?, ?)",
            ("The Dispossessed", "Ursula K. Le Guin", "saved", "the dispossessed::ursula k le guin"),
        ).lastrowid
        c2 = con.execute(
            "INSERT INTO candidates (title, author, status, normalized_key) "
            "VALUES (?, ?, ?, ?)",
            ("A Memory Called Empire", "Arkady Martine", "imported", "a memory called empire::arkady martine"),
        ).lastrowid
        c_dup_read = con.execute(
            "INSERT INTO candidates (title, author, status, normalized_key) "
            "VALUES (?, ?, ?, ?)",
            ("Piranesi", "Susanna Clarke", "saved", "piranesi::susanna clarke"),
        ).lastrowid
    return {
        "read_1": int(r1),
        "read_2": int(r2),
        "cand_1": int(c1),
        "cand_2": int(c2),
        "cand_dup_read": int(c_dup_read),
    }


def test_custom_lists_migration_constraints_and_cascades(database) -> None:
    assert MIGRATIONS[-1][0] >= CUSTOM_LISTS_MIGRATION_VERSION
    books = _seed_books()

    with transaction() as con:
        list_id = int(
            con.execute(
                "INSERT INTO custom_lists (name, description) VALUES (?, ?)",
                ("Favorites", "My top picks"),
            ).lastrowid
        )
        # CHECK constraint rejects both NULL
        with pytest.raises(sqlite3.IntegrityError):
            con.execute(
                "INSERT INTO custom_list_items (list_id, candidate_id, read_id, position) "
                "VALUES (?, NULL, NULL, 1)",
                (list_id,),
            )
        # CHECK constraint rejects both non-NULL
        with pytest.raises(sqlite3.IntegrityError):
            con.execute(
                "INSERT INTO custom_list_items (list_id, candidate_id, read_id, position) "
                "VALUES (?, ?, ?, 1)",
                (list_id, books["cand_1"], books["read_1"]),
            )
        # CHECK constraint rejects non-positive position
        with pytest.raises(sqlite3.IntegrityError):
            con.execute(
                "INSERT INTO custom_list_items (list_id, candidate_id, read_id, position) "
                "VALUES (?, ?, NULL, 0)",
                (list_id, books["cand_1"]),
            )
        # Insert valid candidate and read items
        con.execute(
            "INSERT INTO custom_list_items (list_id, candidate_id, read_id, position, note) "
            "VALUES (?, ?, NULL, 1, 'Next up')",
            (list_id, books["cand_1"]),
        )
        con.execute(
            "INSERT INTO custom_list_items (list_id, candidate_id, read_id, position, note) "
            "VALUES (?, NULL, ?, 2, 'Classic')",
            (list_id, books["read_1"]),
        )
        # Unique partial index rejects duplicate candidate in same list
        with pytest.raises(sqlite3.IntegrityError):
            con.execute(
                "INSERT INTO custom_list_items (list_id, candidate_id, read_id, position) "
                "VALUES (?, ?, NULL, 3)",
                (list_id, books["cand_1"]),
            )
        # Unique partial index rejects duplicate read in same list
        with pytest.raises(sqlite3.IntegrityError):
            con.execute(
                "INSERT INTO custom_list_items (list_id, candidate_id, read_id, position) "
                "VALUES (?, NULL, ?, 3)",
                (list_id, books["read_1"]),
            )

    # ON DELETE CASCADE for candidate and read
    with transaction() as con:
        con.execute("DELETE FROM candidates WHERE id=?", (books["cand_1"],))
        remaining = con.execute(
            "SELECT candidate_id, read_id FROM custom_list_items WHERE list_id=?",
            (list_id,),
        ).fetchall()
        assert len(remaining) == 1
        assert remaining[0]["read_id"] == books["read_1"]

        con.execute("DELETE FROM reads WHERE id=?", (books["read_1"],))
        remaining_after = con.execute(
            "SELECT id FROM custom_list_items WHERE list_id=?",
            (list_id,),
        ).fetchall()
        assert remaining_after == []

    # ON DELETE CASCADE for list without affecting books
    with transaction() as con:
        con.execute(
            "INSERT INTO custom_list_items (list_id, candidate_id, read_id, position) "
            "VALUES (?, ?, NULL, 1)",
            (list_id, books["cand_2"]),
        )
        con.execute("DELETE FROM custom_lists WHERE id=?", (list_id,))
        assert con.execute("SELECT COUNT(*) FROM custom_list_items").fetchone()[0] == 0
        assert (
            con.execute("SELECT id FROM candidates WHERE id=?", (books["cand_2"],)).fetchone()
            is not None
        )


def test_custom_lists_crud_validation_reordering_and_notes(database) -> None:
    headers = authenticated_headers()
    books = _seed_books()

    with TestClient(app) as client:
        # Validation errors return HTTP 400
        assert client.post("/api/lists", headers=headers, json={"name": "   "}).status_code == 400
        assert (
            client.post(
                "/api/lists",
                headers=headers,
                json={"name": "A" * (MAX_CUSTOM_LIST_NAME_LENGTH + 1)},
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/api/lists",
                headers=headers,
                json={
                    "name": "Valid Name",
                    "description": "D" * (MAX_CUSTOM_LIST_DESCRIPTION_LENGTH + 1),
                },
            ).status_code
            == 400
        )

        # Create list
        created = client.post(
            "/api/lists",
            headers=headers,
            json={"name": "  2026 Favorite   Sci-Fi ", "description": "Best reads & TBR"},
        )
        assert created.status_code == 201, created.text
        list_data = created.json()
        list_id = list_data["id"]
        assert list_data["name"] == "2026 Favorite Sci-Fi"
        assert list_data["description"] == "Best reads & TBR"
        assert list_data["items"] == []

        # Duplicate name (case-insensitive) -> 400
        dup = client.post(
            "/api/lists",
            headers=headers,
            json={"name": "2026 favorite sci-fi"},
        )
        assert dup.status_code == 400

        # Add both finished reads and shortlisted candidates to the same list
        add_r1 = client.post(
            f"/api/lists/{list_id}/items",
            headers=headers,
            json={"read_id": books["read_1"], "note": "Unforgettable worldbuilding"},
        )
        assert add_r1.status_code == 201, add_r1.text
        item_r1 = add_r1.json()["item"]
        assert item_r1["position"] == 1
        assert item_r1["book_type"] == "read"
        assert item_r1["note"] == "Unforgettable worldbuilding"

        add_c1 = client.post(
            f"/api/lists/{list_id}/items",
            headers=headers,
            json={"candidate_id": books["cand_1"], "note": "Read next"},
        )
        assert add_c1.status_code == 201, add_c1.text
        item_c1 = add_c1.json()["item"]
        assert item_c1["position"] == 2
        assert item_c1["book_type"] == "candidate"

        add_c2 = client.post(
            f"/api/lists/{list_id}/items",
            headers=headers,
            json={"candidate_id": books["cand_2"], "note": ""},
        )
        assert add_c2.status_code == 201, add_c2.text
        item_c2 = add_c2.json()["item"]
        assert item_c2["position"] == 3

        # Invalid item requests -> 400
        assert (
            client.post(
                f"/api/lists/{list_id}/items",
                headers=headers,
                json={"candidate_id": books["cand_1"], "read_id": books["read_1"]},
            ).status_code
            == 400
        )
        assert (
            client.post(
                f"/api/lists/{list_id}/items",
                headers=headers,
                json={"candidate_id": books["cand_1"]},
            ).status_code
            == 400
        )
        assert (
            client.post(
                f"/api/lists/{list_id}/items",
                headers=headers,
                json={
                    "read_id": books["read_2"],
                    "note": "N" * (MAX_CUSTOM_LIST_ITEM_NOTE_LENGTH + 1),
                },
            ).status_code
            == 400
        )

        # Reorder item 3 to position 1 (atomic compaction)
        reordered = client.put(
            f"/api/lists/{list_id}/items/{item_c2['id']}/position",
            headers=headers,
            json={"position": 1},
        )
        assert reordered.status_code == 200, reordered.text
        assert reordered.json()["position"] == 1
        assert reordered.json()["positions"] == [
            {"id": item_c2["id"], "position": 1},
            {"id": item_r1["id"], "position": 2},
            {"id": item_c1["id"], "position": 3},
        ]

        # Reorder beyond list length clamps to end
        clamped = client.put(
            f"/api/lists/{list_id}/items/{item_c2['id']}/position",
            headers=headers,
            json={"position": 99},
        )
        assert clamped.status_code == 200
        assert clamped.json()["position"] == 3

        # Update note on item
        patched = client.put(
            f"/api/lists/{list_id}/items/{item_c2['id']}",
            headers=headers,
            json={"note": "Recommended by book club"},
        )
        assert patched.status_code == 200
        assert patched.json()["item"]["note"] == "Recommended by book club"

        # Remove middle item and verify position compaction
        removed = client.delete(
            f"/api/lists/{list_id}/items/{item_c1['id']}",
            headers=headers,
        )
        assert removed.status_code == 200
        assert removed.json()["positions"] == [
            {"id": item_r1["id"], "position": 1},
            {"id": item_c2["id"], "position": 2},
        ]

        # Rename and update description
        renamed = client.put(
            f"/api/lists/{list_id}",
            headers=headers,
            json={"name": "Sci-Fi Essentials", "description": "Updated desc"},
        )
        assert renamed.status_code == 200
        assert renamed.json()["name"] == "Sci-Fi Essentials"
        assert renamed.json()["description"] == "Updated desc"

        # List all lists includes member summaries
        listed = client.get("/api/lists", headers=headers)
        assert listed.status_code == 200
        lists_body = listed.json()["lists"]
        assert len(lists_body) == 1
        assert lists_body[0]["item_count"] == 2
        assert len(lists_body[0]["members"]) == 2

        # Delete list does not delete books
        deleted = client.delete(f"/api/lists/{list_id}", headers=headers)
        assert deleted.status_code == 200
        assert client.get(f"/api/lists/{list_id}", headers=headers).status_code == 404
        with connect() as con:
            assert con.execute("SELECT COUNT(*) FROM reads").fetchone()[0] == 2
            assert con.execute("SELECT COUNT(*) FROM candidates").fetchone()[0] == 3


def test_mark_candidate_read_migrates_and_merges_custom_list_items(database) -> None:
    headers = authenticated_headers()
    books = _seed_books()

    with TestClient(app) as client:
        # List 1: cand_1 (will become a brand-new read) at position 2 with a note
        l1 = client.post(
            "/api/lists",
            headers=headers,
            json={"name": "Sci-Fi Queue"},
        ).json()
        client.post(
            f"/api/lists/{l1['id']}/items",
            headers=headers,
            json={"read_id": books["read_1"], "note": "First"},
        )
        client.post(
            f"/api/lists/{l1['id']}/items",
            headers=headers,
            json={"candidate_id": books["cand_1"], "note": "Keep this note"},
        )
        client.post(
            f"/api/lists/{l1['id']}/items",
            headers=headers,
            json={"candidate_id": books["cand_2"], "note": "Third"},
        )

        # Mark cand_1 as read via API
        mark_res = client.post(
            f"/api/recommendations/{books['cand_1']}/read",
            headers=headers,
            json={"rating": 5.0},
        )
        assert mark_res.status_code == 200, mark_res.text

        detail = client.get(f"/api/lists/{l1['id']}", headers=headers).json()
        assert len(detail["items"]) == 3
        migrated = detail["items"][1]
        assert migrated["position"] == 2
        assert migrated["book_type"] == "read"
        assert migrated["candidate_id"] is None
        assert migrated["read_id"] is not None
        assert migrated["title"] == "The Dispossessed"
        assert migrated["note"] == "Keep this note"

        # List 2: contains BOTH read_2 ("Piranesi", empty note) AND cand_dup_read ("Piranesi", with note)
        l2 = client.post(
            "/api/lists",
            headers=headers,
            json={"name": "Merge Check"},
        ).json()
        client.post(
            f"/api/lists/{l2['id']}/items",
            headers=headers,
            json={"read_id": books["read_2"], "note": ""},
        )
        client.post(
            f"/api/lists/{l2['id']}/items",
            headers=headers,
            json={"candidate_id": books["cand_dup_read"], "note": "Candidate note"},
        )
        client.post(
            f"/api/lists/{l2['id']}/items",
            headers=headers,
            json={"candidate_id": books["cand_2"], "note": "After merge"},
        )

        merge_res = client.post(
            f"/api/recommendations/{books['cand_dup_read']}/read",
            headers=headers,
            json={"rating": 5.0},
        )
        assert merge_res.status_code == 200, merge_res.text

        detail2 = client.get(f"/api/lists/{l2['id']}", headers=headers).json()
        assert len(detail2["items"]) == 2
        assert detail2["items"][0]["read_id"] == books["read_2"]
        assert detail2["items"][0]["position"] == 1
        assert detail2["items"][0]["note"] == "Candidate note"
        assert detail2["items"][1]["candidate_id"] == books["cand_2"]
        assert detail2["items"][1]["position"] == 2


def test_mark_candidate_read_preserves_distinct_and_deduplicates_identical_notes(
    database,
) -> None:
    headers = authenticated_headers()
    books = _seed_books()
    distinct_read_note = "Finished in winter; loved the architecture."
    distinct_cand_note = "Recommended by Maya for the book club."
    identical_long_note = "S" * 320  # > 250 chars so naive concatenation would exceed 500

    with TestClient(app) as client:
        distinct_list = client.post(
            "/api/lists",
            headers=headers,
            json={"name": "Distinct Notes List"},
        ).json()
        client.post(
            f"/api/lists/{distinct_list['id']}/items",
            headers=headers,
            json={"read_id": books["read_2"], "note": distinct_read_note},
        )
        client.post(
            f"/api/lists/{distinct_list['id']}/items",
            headers=headers,
            json={"candidate_id": books["cand_dup_read"], "note": distinct_cand_note},
        )
        client.post(
            f"/api/lists/{distinct_list['id']}/items",
            headers=headers,
            json={"candidate_id": books["cand_2"], "note": "Trailing item"},
        )

        identical_list = client.post(
            "/api/lists",
            headers=headers,
            json={"name": "Identical Notes List"},
        ).json()
        client.post(
            f"/api/lists/{identical_list['id']}/items",
            headers=headers,
            json={"read_id": books["read_2"], "note": identical_long_note},
        )
        client.post(
            f"/api/lists/{identical_list['id']}/items",
            headers=headers,
            json={"candidate_id": books["cand_dup_read"], "note": identical_long_note},
        )

        merge_res = client.post(
            f"/api/recommendations/{books['cand_dup_read']}/read",
            headers=headers,
            json={"rating": 5.0},
        )
        assert merge_res.status_code == 200, merge_res.text

        distinct_detail = client.get(
            f"/api/lists/{distinct_list['id']}", headers=headers
        ).json()
        assert len(distinct_detail["items"]) == 2
        assert distinct_detail["items"][0]["read_id"] == books["read_2"]
        assert distinct_detail["items"][0]["position"] == 1
        assert (
            distinct_detail["items"][0]["note"]
            == f"{distinct_read_note}{CUSTOM_LIST_NOTE_MERGE_SEPARATOR}{distinct_cand_note}"
        )
        assert distinct_detail["items"][1]["candidate_id"] == books["cand_2"]
        assert distinct_detail["items"][1]["position"] == 2

        identical_detail = client.get(
            f"/api/lists/{identical_list['id']}", headers=headers
        ).json()
        assert len(identical_detail["items"]) == 1
        assert identical_detail["items"][0]["read_id"] == books["read_2"]
        assert identical_detail["items"][0]["position"] == 1
        assert identical_detail["items"][0]["note"] == identical_long_note


def test_mark_candidate_read_over_limit_note_conflict_rolls_back_and_recovers(
    database,
) -> None:
    headers = authenticated_headers()
    books = _seed_books()
    with transaction() as con:
        con.execute(
            "UPDATE candidates SET shortlist_position=1 WHERE id=?",
            (books["cand_dup_read"],),
        )
        initial_completions_count = int(
            con.execute(
                "SELECT COUNT(*) FROM read_completions WHERE read_id=?",
                (books["read_2"],),
            ).fetchone()[0]
        )

    read_note = "R" * 300
    candidate_note = "C" * 300
    assert (
        len(f"{read_note}{CUSTOM_LIST_NOTE_MERGE_SEPARATOR}{candidate_note}")
        > MAX_CUSTOM_LIST_ITEM_NOTE_LENGTH
    )

    with TestClient(app) as client:
        # Non-conflicting list (candidate only) must also remain untouched on conflict
        clean_list = client.post(
            "/api/lists",
            headers=headers,
            json={"name": "Clean List"},
        ).json()
        client.post(
            f"/api/lists/{clean_list['id']}/items",
            headers=headers,
            json={"candidate_id": books["cand_dup_read"], "note": "Keep on rollback"},
        )

        # Conflicting list (both read and candidate have long distinct notes)
        conflict_list = client.post(
            "/api/lists",
            headers=headers,
            json={"name": "Over-Limit Notes"},
        ).json()
        client.post(
            f"/api/lists/{conflict_list['id']}/items",
            headers=headers,
            json={"read_id": books["read_2"], "note": read_note},
        )
        cand_item = client.post(
            f"/api/lists/{conflict_list['id']}/items",
            headers=headers,
            json={"candidate_id": books["cand_dup_read"], "note": candidate_note},
        ).json()["item"]

        conflict_res = client.post(
            f"/api/recommendations/{books['cand_dup_read']}/read",
            headers=headers,
            json={"rating": 5.0, "review": "Should roll back"},
        )
        assert conflict_res.status_code == 409, conflict_res.text
        detail_msg = conflict_res.json()["detail"]
        assert "Over-Limit Notes" in detail_msg
        assert str(MAX_CUSTOM_LIST_ITEM_NOTE_LENGTH) in detail_msg

        # Verify full transaction rollback: candidate, read, completions, and both lists unchanged
        with connect() as con:
            cand_row = con.execute(
                "SELECT status, shortlist_position FROM candidates WHERE id=?",
                (books["cand_dup_read"],),
            ).fetchone()
            assert cand_row["status"] == "saved"
            assert cand_row["shortlist_position"] == 1

            read_row = con.execute(
                "SELECT rating, review FROM reads WHERE id=?",
                (books["read_2"],),
            ).fetchone()
            assert read_row["rating"] == 4.5
            assert (read_row["review"] or "") == ""

            after_completions_count = int(
                con.execute(
                    "SELECT COUNT(*) FROM read_completions WHERE read_id=?",
                    (books["read_2"],),
                ).fetchone()[0]
            )
            assert after_completions_count == initial_completions_count

        clean_detail = client.get(
            f"/api/lists/{clean_list['id']}", headers=headers
        ).json()
        assert len(clean_detail["items"]) == 1
        assert clean_detail["items"][0]["candidate_id"] == books["cand_dup_read"]
        assert clean_detail["items"][0]["read_id"] is None
        assert clean_detail["items"][0]["note"] == "Keep on rollback"

        conflict_detail = client.get(
            f"/api/lists/{conflict_list['id']}", headers=headers
        ).json()
        assert len(conflict_detail["items"]) == 2
        assert conflict_detail["items"][0]["read_id"] == books["read_2"]
        assert conflict_detail["items"][0]["note"] == read_note
        assert conflict_detail["items"][1]["candidate_id"] == books["cand_dup_read"]
        assert conflict_detail["items"][1]["note"] == candidate_note

        # Recover by shortening the candidate note so combined length fits within 500 chars
        shortened_note = "C" * (
            MAX_CUSTOM_LIST_ITEM_NOTE_LENGTH
            - len(read_note)
            - len(CUSTOM_LIST_NOTE_MERGE_SEPARATOR)
        )
        patch_res = client.put(
            f"/api/lists/{conflict_list['id']}/items/{cand_item['id']}",
            headers=headers,
            json={"note": shortened_note},
        )
        assert patch_res.status_code == 200, patch_res.text

        retry_res = client.post(
            f"/api/recommendations/{books['cand_dup_read']}/read",
            headers=headers,
            json={"rating": 5.0, "review": "Recovered after shortening note"},
        )
        assert retry_res.status_code == 200, retry_res.text

        with connect() as con:
            cand_row = con.execute(
                "SELECT status, shortlist_position FROM candidates WHERE id=?",
                (books["cand_dup_read"],),
            ).fetchone()
            assert cand_row["status"] == "read"
            assert cand_row["shortlist_position"] is None

            read_row = con.execute(
                "SELECT rating, review FROM reads WHERE id=?",
                (books["read_2"],),
            ).fetchone()
            assert read_row["rating"] == 5.0
            assert read_row["review"] == "Recovered after shortening note"

        clean_after = client.get(
            f"/api/lists/{clean_list['id']}", headers=headers
        ).json()
        assert len(clean_after["items"]) == 1
        assert clean_after["items"][0]["read_id"] == books["read_2"]
        assert clean_after["items"][0]["candidate_id"] is None
        assert clean_after["items"][0]["note"] == "Keep on rollback"

        conflict_after = client.get(
            f"/api/lists/{conflict_list['id']}", headers=headers
        ).json()
        assert len(conflict_after["items"]) == 1
        assert conflict_after["items"][0]["read_id"] == books["read_2"]
        assert (
            conflict_after["items"][0]["note"]
            == f"{read_note}{CUSTOM_LIST_NOTE_MERGE_SEPARATOR}{shortened_note}"
        )
        assert len(conflict_after["items"][0]["note"]) == MAX_CUSTOM_LIST_ITEM_NOTE_LENGTH


def test_library_export_includes_custom_lists_with_formula_safe_csv(database) -> None:
    headers = authenticated_headers()
    books = _seed_books()

    with TestClient(app) as client:
        l1 = client.post(
            "/api/lists",
            headers=headers,
            json={"name": "=Evil List", "description": "Formula test list"},
        ).json()
        client.post(
            f"/api/lists/{l1['id']}/items",
            headers=headers,
            json={"read_id": books["read_1"], "note": "+SUM(A1:A2)"},
        )
        client.post(
            f"/api/lists/{l1['id']}/items",
            headers=headers,
            json={"candidate_id": books["cand_1"], "note": "Read in winter"},
        )

        json_res = client.get("/api/export/library?format=json", headers=headers)
        assert json_res.status_code == 200
        body = json.loads(json_res.text)
        assert len(body["lists"]) == 1
        exported_list = body["lists"][0]
        assert exported_list["name"] == "=Evil List"
        assert exported_list["description"] == "Formula test list"
        assert [item["position"] for item in exported_list["items"]] == [1, 2]
        assert exported_list["items"][0]["title"] == "The Left Hand of Darkness"
        assert exported_list["items"][0]["note"] == "+SUM(A1:A2)"
        assert exported_list["items"][1]["title"] == "The Dispossessed"
        assert exported_list["items"][1]["note"] == "Read in winter"

        csv_res = client.get("/api/export/library?format=csv", headers=headers)
        assert csv_res.status_code == 200
        rows = list(csv.DictReader(io.StringIO(csv_res.text)))
        by_title = {row["Title"]: row for row in rows}
        lh_row = by_title["The Left Hand of Darkness"]
        assert lh_row["Lists"].startswith("'=")
        assert "(#1)" in lh_row["Lists"]
        assert lh_row["List Notes"].startswith("'=")
        assert "+SUM(A1:A2)" in lh_row["List Notes"]

        disp_row = by_title["The Dispossessed"]
        assert disp_row["Lists"].startswith("'=")
        assert "(#2)" in disp_row["Lists"]
        assert "Read in winter" in disp_row["List Notes"]


def test_custom_lists_scoped_to_authenticated_profile(database) -> None:
    admin_headers = authenticated_headers()
    other_account = profiles.create_account("list-reader-b", "Another-Valid-Pass-99!")
    profiles.update_password(other_account["id"], "Another-Valid-Pass-99!")
    other_profile_id = other_account["profile_id"]
    with profile_scope(other_profile_id):
        initialize(seed_demo=False)
    other_session_id, _ = profiles.create_session(other_account["id"])
    other_headers = {"x-bookward-session": other_session_id}

    with TestClient(app) as client:
        res_a = client.post(
            "/api/lists",
            headers=admin_headers,
            json={"name": "Profile A Private List"},
        )
        assert res_a.status_code == 201
        list_a_id = res_a.json()["id"]

        res_b = client.get("/api/lists", headers=other_headers)
        assert res_b.status_code == 200
        assert res_b.json()["lists"] == []
        assert client.get(f"/api/lists/{list_a_id}", headers=other_headers).status_code == 404


def test_delete_reading_history_entry_compacts_custom_lists_and_updates_exports(
    database,
) -> None:
    headers = authenticated_headers()
    books = _seed_books()

    with TestClient(app) as client:
        mixed = client.post(
            "/api/lists",
            headers=headers,
            json={"name": "Mixed List", "description": "Mixed reads and shortlist"},
        ).json()
        read_only = client.post(
            "/api/lists",
            headers=headers,
            json={"name": "Read Only List", "description": "Emptied on delete"},
        ).json()

        client.post(
            f"/api/lists/{mixed['id']}/items",
            headers=headers,
            json={"read_id": books["read_1"], "note": "First read"},
        )
        client.post(
            f"/api/lists/{mixed['id']}/items",
            headers=headers,
            json={"candidate_id": books["cand_1"], "note": "Keep shortlist note 1"},
        )
        client.post(
            f"/api/lists/{mixed['id']}/items",
            headers=headers,
            json={"read_id": books["read_2"], "note": "Keep read note 2"},
        )
        client.post(
            f"/api/lists/{mixed['id']}/items",
            headers=headers,
            json={"candidate_id": books["cand_2"], "note": "Keep shortlist note 2"},
        )
        client.post(
            f"/api/lists/{read_only['id']}/items",
            headers=headers,
            json={"read_id": books["read_1"], "note": "Only item"},
        )

        with transaction() as con:
            con.execute("UPDATE custom_lists SET updated_at='2020-01-01 00:00:00'")

        del_res = client.delete(
            f"/api/reading-history/{books['read_1']}",
            headers=headers,
        )
        assert del_res.status_code == 200

        mixed_detail = client.get(f"/api/lists/{mixed['id']}", headers=headers).json()
        assert mixed_detail["name"] == "Mixed List"
        assert mixed_detail["description"] == "Mixed reads and shortlist"
        assert mixed_detail["updated_at"] != "2020-01-01 00:00:00"
        assert [item["position"] for item in mixed_detail["items"]] == [1, 2, 3]
        assert [item["note"] for item in mixed_detail["items"]] == [
            "Keep shortlist note 1",
            "Keep read note 2",
            "Keep shortlist note 2",
        ]

        empty_detail = client.get(f"/api/lists/{read_only['id']}", headers=headers).json()
        assert empty_detail["name"] == "Read Only List"
        assert empty_detail["description"] == "Emptied on delete"
        assert empty_detail["updated_at"] != "2020-01-01 00:00:00"
        assert empty_detail["item_count"] == 0
        assert empty_detail["items"] == []

        json_res = client.get("/api/export/library?format=json", headers=headers)
        assert json_res.status_code == 200
        exported_lists = {item["name"]: item for item in json.loads(json_res.text)["lists"]}
        assert [item["position"] for item in exported_lists["Mixed List"]["items"]] == [1, 2, 3]
        assert exported_lists["Read Only List"]["items"] == []

        csv_res = client.get("/api/export/library?format=csv", headers=headers)
        assert csv_res.status_code == 200
        by_title_status = {
            (row["Title"], row["Status"]): row
            for row in csv.DictReader(io.StringIO(csv_res.text))
        }
        assert "Mixed List (#1)" in by_title_status[("The Dispossessed", "saved")]["Lists"]
        assert "Mixed List (#2)" in by_title_status[("Piranesi", "read")]["Lists"]
        assert "Mixed List (#3)" in by_title_status[("A Memory Called Empire", "imported")]["Lists"]

        with transaction() as con:
            con.execute("DROP TABLE custom_list_items")

        del_no_table = client.delete(
            f"/api/reading-history/{books['read_2']}",
            headers=headers,
        )
        assert del_no_table.status_code == 200


def test_reset_profile_history_compacts_custom_lists_and_updates_exports(
    database,
) -> None:
    headers = authenticated_headers()
    books = _seed_books()

    with TestClient(app) as client:
        mixed = client.post(
            "/api/lists",
            headers=headers,
            json={"name": "Reset Mixed", "description": "Survives with shortlist"},
        ).json()
        read_only = client.post(
            "/api/lists",
            headers=headers,
            json={"name": "Reset Read Only", "description": "Becomes empty"},
        ).json()
        cand_only = client.post(
            "/api/lists",
            headers=headers,
            json={"name": "Reset Shortlist Only", "description": "Unaffected"},
        ).json()

        client.post(
            f"/api/lists/{mixed['id']}/items",
            headers=headers,
            json={"read_id": books["read_1"], "note": "Removed 1"},
        )
        client.post(
            f"/api/lists/{mixed['id']}/items",
            headers=headers,
            json={"candidate_id": books["cand_1"], "note": "Preserved 1"},
        )
        client.post(
            f"/api/lists/{mixed['id']}/items",
            headers=headers,
            json={"read_id": books["read_2"], "note": "Removed 2"},
        )
        client.post(
            f"/api/lists/{mixed['id']}/items",
            headers=headers,
            json={"candidate_id": books["cand_2"], "note": "Preserved 2"},
        )
        client.post(
            f"/api/lists/{read_only['id']}/items",
            headers=headers,
            json={"read_id": books["read_1"], "note": "Gone 1"},
        )
        client.post(
            f"/api/lists/{read_only['id']}/items",
            headers=headers,
            json={"read_id": books["read_2"], "note": "Gone 2"},
        )
        client.post(
            f"/api/lists/{cand_only['id']}/items",
            headers=headers,
            json={"candidate_id": books["cand_1"], "note": "Untouched note"},
        )

        with transaction() as con:
            con.execute("UPDATE custom_lists SET updated_at='2020-01-01 00:00:00'")

        summary = reset_profile_history()
        assert summary["reset"] is True
        assert summary["reads_removed"] == 2

        mixed_detail = client.get(f"/api/lists/{mixed['id']}", headers=headers).json()
        assert mixed_detail["updated_at"] != "2020-01-01 00:00:00"
        assert [item["position"] for item in mixed_detail["items"]] == [1, 2]
        assert [item["note"] for item in mixed_detail["items"]] == ["Preserved 1", "Preserved 2"]

        read_only_detail = client.get(f"/api/lists/{read_only['id']}", headers=headers).json()
        assert read_only_detail["updated_at"] != "2020-01-01 00:00:00"
        assert read_only_detail["item_count"] == 0
        assert read_only_detail["items"] == []

        cand_only_detail = client.get(f"/api/lists/{cand_only['id']}", headers=headers).json()
        assert cand_only_detail["updated_at"] == "2020-01-01 00:00:00"
        assert [item["position"] for item in cand_only_detail["items"]] == [1]
        assert cand_only_detail["items"][0]["note"] == "Untouched note"

        json_res = client.get("/api/export/library?format=json", headers=headers)
        assert json_res.status_code == 200
        exported_lists = {item["name"]: item for item in json.loads(json_res.text)["lists"]}
        assert [item["position"] for item in exported_lists["Reset Mixed"]["items"]] == [1, 2]
        assert exported_lists["Reset Read Only"]["items"] == []

        csv_res = client.get("/api/export/library?format=csv", headers=headers)
        assert csv_res.status_code == 200
        by_title = {row["Title"]: row for row in csv.DictReader(io.StringIO(csv_res.text))}
        assert "Reset Mixed (#1)" in by_title["The Dispossessed"]["Lists"]
        assert "Reset Mixed (#2)" in by_title["A Memory Called Empire"]["Lists"]

    with transaction() as con:
        con.execute("DROP TABLE custom_list_items")

    summary_no_table = reset_profile_history()
    assert summary_no_table["reset"] is True


def test_purge_demo_reads_compacts_affected_custom_lists_and_updates_timestamp(
    database,
) -> None:
    headers = authenticated_headers()
    books = _seed_books()

    with transaction() as con:
        demo_read_1 = int(
            con.execute(
                "INSERT INTO reads (title, author, rating, read_at, source) "
                "VALUES (?, ?, ?, ?, ?)",
                ("Demo Book One", "Demo Author One", 5.0, "2026-01-05", "demo"),
            ).lastrowid
        )
        demo_read_2 = int(
            con.execute(
                "INSERT INTO reads (title, author, rating, read_at, source) "
                "VALUES (?, ?, ?, ?, ?)",
                ("Demo Book Two", "Demo Author Two", 4.5, "2026-01-06", "demo"),
            ).lastrowid
        )

    with TestClient(app) as client:
        mixed = client.post(
            "/api/lists",
            headers=headers,
            json={"name": "Demo Mixed", "description": "Contains demo and real books"},
        ).json()
        demo_only = client.post(
            "/api/lists",
            headers=headers,
            json={"name": "Demo Only", "description": "Becomes empty after purge"},
        ).json()
        unaffected = client.post(
            "/api/lists",
            headers=headers,
            json={"name": "Unaffected List", "description": "Only real reads and candidates"},
        ).json()

        client.post(
            f"/api/lists/{mixed['id']}/items",
            headers=headers,
            json={"read_id": demo_read_1, "note": "Demo removed 1"},
        )
        client.post(
            f"/api/lists/{mixed['id']}/items",
            headers=headers,
            json={"read_id": books["read_1"], "note": "Real preserved 1"},
        )
        client.post(
            f"/api/lists/{mixed['id']}/items",
            headers=headers,
            json={"read_id": demo_read_2, "note": "Demo removed 2"},
        )
        client.post(
            f"/api/lists/{mixed['id']}/items",
            headers=headers,
            json={"candidate_id": books["cand_1"], "note": "Candidate preserved 2"},
        )
        client.post(
            f"/api/lists/{demo_only['id']}/items",
            headers=headers,
            json={"read_id": demo_read_1, "note": "Only demo item"},
        )
        client.post(
            f"/api/lists/{unaffected['id']}/items",
            headers=headers,
            json={"read_id": books["read_2"], "note": "Real untouched"},
        )
        client.post(
            f"/api/lists/{unaffected['id']}/items",
            headers=headers,
            json={"candidate_id": books["cand_2"], "note": "Candidate untouched"},
        )

        with transaction() as con:
            con.execute("UPDATE custom_lists SET updated_at='2020-01-01 00:00:00'")
            purged = purge_demo_reads(con)
            assert purged == 2

        mixed_detail = client.get(f"/api/lists/{mixed['id']}", headers=headers).json()
        assert mixed_detail["updated_at"] != "2020-01-01 00:00:00"
        assert [item["position"] for item in mixed_detail["items"]] == [1, 2]
        assert [item["note"] for item in mixed_detail["items"]] == [
            "Real preserved 1",
            "Candidate preserved 2",
        ]

        demo_only_detail = client.get(f"/api/lists/{demo_only['id']}", headers=headers).json()
        assert demo_only_detail["updated_at"] != "2020-01-01 00:00:00"
        assert demo_only_detail["item_count"] == 0
        assert demo_only_detail["items"] == []

        unaffected_detail = client.get(f"/api/lists/{unaffected['id']}", headers=headers).json()
        assert unaffected_detail["updated_at"] == "2020-01-01 00:00:00"
        assert [item["position"] for item in unaffected_detail["items"]] == [1, 2]
        assert [item["note"] for item in unaffected_detail["items"]] == [
            "Real untouched",
            "Candidate untouched",
        ]

    with transaction() as con:
        con.execute("DROP TABLE custom_list_items")
        con.execute(
            "INSERT INTO reads (title, author, rating, read_at, source) "
            "VALUES ('Demo Without Custom Lists Table', 'Demo Author', 4.0, '2026-01-15', 'demo')"
        )
        assert purge_demo_reads(con) == 1


def test_custom_list_detail_projects_isbns_and_book_formats(database) -> None:
    with transaction() as con:
        r_isbn13 = int(
            con.execute(
                "INSERT INTO reads (title, author, rating, read_at, isbn, book_format, source) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    "The Left Hand of Darkness",
                    "Ursula K. Le Guin",
                    5.0,
                    "2026-01-10",
                    "978-0-441-47812-5",
                    "print",
                    "manual",
                ),
            ).lastrowid
        )
        r_isbn10 = int(
            con.execute(
                "INSERT INTO reads (title, author, rating, read_at, isbn, book_format, source) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    "Piranesi",
                    "Susanna Clarke",
                    4.5,
                    "2026-02-01",
                    "163557563X",
                    "ebook",
                    "manual",
                ),
            ).lastrowid
        )
        c_both = int(
            con.execute(
                "INSERT INTO candidates (title, author, status, normalized_key, isbn13, isbn10, book_format) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    "The Dispossessed",
                    "Ursula K. Le Guin",
                    "saved",
                    "the dispossessed::ursula k le guin",
                    "9780061054884",
                    "0061054887",
                    "print",
                ),
            ).lastrowid
        )
        c_none = int(
            con.execute(
                "INSERT INTO candidates (title, author, status, normalized_key) "
                "VALUES (?, ?, ?, ?)",
                (
                    "A Memory Called Empire",
                    "Arkady Martine",
                    "saved",
                    "a memory called empire::arkady martine",
                ),
            ).lastrowid
        )

    with TestClient(app) as client:
        headers = authenticated_headers()
        created = client.post(
            "/api/lists",
            headers=headers,
            json={"name": "Bookstore Trip", "description": "Paperbacks to look up"},
        ).json()
        list_id = created["id"]

        client.post(
            f"/api/lists/{list_id}/items",
            headers=headers,
            json={"candidate_id": c_both, "note": "Check trade paperback"},
        )
        client.post(
            f"/api/lists/{list_id}/items",
            headers=headers,
            json={"read_id": r_isbn13, "note": "Gift copy"},
        )
        client.post(
            f"/api/lists/{list_id}/items",
            headers=headers,
            json={"read_id": r_isbn10},
        )
        client.post(
            f"/api/lists/{list_id}/items",
            headers=headers,
            json={"candidate_id": c_none},
        )

        res = client.get(f"/api/lists/{list_id}", headers=headers)
        assert res.status_code == 200
        items = res.json()["items"]
        assert [item["position"] for item in items] == [1, 2, 3, 4]

        assert items[0]["title"] == "The Dispossessed"
        assert items[0]["isbn13"] == "9780061054884"
        assert items[0]["isbn10"] == "0061054887"
        assert items[0]["isbn"] == "9780061054884"
        assert items[0]["book_format"] == "print"

        assert items[1]["title"] == "The Left Hand of Darkness"
        assert items[1]["isbn13"] == "9780441478125"
        assert items[1]["isbn"] == "9780441478125"
        assert items[1]["book_format"] == "print"

        assert items[2]["title"] == "Piranesi"
        assert items[2]["isbn10"] == "163557563X"
        assert items[2]["isbn"] == "9781635575637"
        assert items[2]["book_format"] == "ebook"

        assert items[3]["title"] == "A Memory Called Empire"
        assert items[3]["isbn13"] is None
        assert items[3]["isbn10"] is None
        assert items[3]["isbn"] is None
        assert items[3]["book_format"] is None


def test_smart_custom_list_validation_and_mutation_rejection(database) -> None:
    headers = authenticated_headers()
    books = _seed_books()

    with TestClient(app) as client:
        # Invalid list_kind -> 400
        assert (
            client.post(
                "/api/lists",
                headers=headers,
                json={"name": "Bad Kind", "list_kind": "dynamic"},
            ).status_code
            == 400
        )
        # Rules on manual list -> 400
        assert (
            client.post(
                "/api/lists",
                headers=headers,
                json={"name": "Manual With Rules", "list_kind": "manual", "rules": {"scope": "all"}},
            ).status_code
            == 400
        )
        # Unknown rule key -> 400
        assert (
            client.post(
                "/api/lists",
                headers=headers,
                json={"name": "Unknown Key", "list_kind": "smart", "rules": {"sql": "1=1"}},
            ).status_code
            == 400
        )
        # Invalid scope, format, owned, min_rating, year bounds, sort -> 400
        for bad_rules in (
            {"scope": "discover"},
            {"book_format": "hardcover"},
            {"owned": "yes"},
            {"min_rating": 6.0},
            {"min_rating": True},
            {"year_min": 2025, "year_max": 2020},
            {"year_min": 900},
            {"sort": "random"},
            {"include_tags": "sci-fi"},
        ):
            res = client.post(
                "/api/lists",
                headers=headers,
                json={"name": f"Bad {bad_rules}", "list_kind": "smart", "rules": bad_rules},
            )
            assert res.status_code == 400, (bad_rules, res.text)

        # Create valid smart list
        created = client.post(
            "/api/lists",
            headers=headers,
            json={
                "name": "Unread Owned Ebooks",
                "description": "Owned ebooks waiting on my shortlist",
                "list_kind": "smart",
                "rules": {
                    "scope": "shortlist",
                    "book_format": "ebook",
                    "owned": True,
                    "sort": "score_high",
                },
            },
        )
        assert created.status_code == 201, created.text
        smart = created.json()
        smart_id = smart["id"]
        assert smart["list_kind"] == "smart"
        assert smart["rules"]["scope"] == "shortlist"
        assert smart["rules"]["book_format"] == "ebook"
        assert smart["rules"]["owned"] is True
        assert smart["rules"]["sort"] == "score_high"

        # All manual item mutations on a smart list must return HTTP 400 and leave custom_list_items empty
        add_res = client.post(
            f"/api/lists/{smart_id}/items",
            headers=headers,
            json={"candidate_id": books["cand_1"]},
        )
        assert add_res.status_code == 400
        assert "automatically" in add_res.json()["detail"].lower()

        upd_res = client.put(
            f"/api/lists/{smart_id}/items/1",
            headers=headers,
            json={"note": "Not allowed"},
        )
        assert upd_res.status_code == 400

        pos_res = client.put(
            f"/api/lists/{smart_id}/items/1/position",
            headers=headers,
            json={"position": 1},
        )
        assert pos_res.status_code == 400

        del_res = client.delete(
            f"/api/lists/{smart_id}/items/1",
            headers=headers,
        )
        assert del_res.status_code == 400

        with connect() as con:
            assert (
                con.execute(
                    "SELECT COUNT(*) FROM custom_list_items WHERE list_id=?",
                    (smart_id,),
                ).fetchone()[0]
                == 0
            )


def test_smart_custom_list_cross_table_evaluation_and_live_updates(database) -> None:
    headers = authenticated_headers()
    with transaction() as con:
        r_autumn_high = int(
            con.execute(
                "INSERT INTO reads (title, author, rating, read_at, source, tags, owned, book_format, isbn) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    "Piranesi",
                    "Susanna Clarke",
                    5.0,
                    "2026-02-15",
                    "manual",
                    json.dumps(["autumn", "favorites"]),
                    1,
                    "ebook",
                    "9781635575637",
                ),
            ).lastrowid
        )
        r_autumn_low = int(
            con.execute(
                "INSERT INTO reads (title, author, rating, read_at, source, tags, owned, book_format) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    "Gormenghast",
                    "Mervyn Peake",
                    3.0,
                    "2025-10-01",
                    "manual",
                    json.dumps(["autumn", "spooky"]),
                    0,
                    "print",
                ),
            ).lastrowid
        )
        c_owned_ebook = int(
            con.execute(
                "INSERT INTO candidates (title, author, status, normalized_key, tags, owned, book_format, score, release_date, date_kind, isbn13) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    "The Left Hand of Darkness",
                    "Ursula K. Le Guin",
                    "saved",
                    "the left hand of darkness::ursula k le guin",
                    json.dumps(["autumn", "sci-fi"]),
                    1,
                    "ebook",
                    0.94,
                    "1969-03-01",
                    "publication",
                    "9780441478125",
                ),
            ).lastrowid
        )
        c_unowned_ebook = int(
            con.execute(
                "INSERT INTO candidates (title, author, status, normalized_key, tags, owned, book_format, score, release_date, date_kind) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    "A Memory Called Empire",
                    "Arkady Martine",
                    "imported",
                    "a memory called empire::arkady martine",
                    json.dumps(["sci-fi"]),
                    0,
                    "ebook",
                    0.82,
                    "2019-03-26",
                    "publication",
                ),
            ).lastrowid
        )
        # Rejected candidate must never appear in shortlist or all-books smart lists
        con.execute(
            "INSERT INTO candidates (title, author, status, normalized_key, tags, owned, book_format, score, release_date, date_kind) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "Rejected Ebook",
                "Someone",
                "rejected",
                "rejected ebook::someone",
                json.dumps(["autumn"]),
                1,
                "ebook",
                0.99,
                "2020-01-01",
                "publication",
            ),
        )

    with TestClient(app) as client:
        # 1. Cross-table smart list combining shortlist + reading history for tag "autumn", excluding "spooky"
        autumn_res = client.post(
            "/api/lists",
            headers=headers,
            json={
                "name": "Autumn Reads",
                "description": "Cozy autumn shortlist and reads",
                "list_kind": "smart",
                "rules": {
                    "scope": "all",
                    "include_tags": ["Autumn"],
                    "exclude_tags": ["spooky"],
                    "sort": "title",
                },
            },
        )
        assert autumn_res.status_code == 201, autumn_res.text
        autumn = autumn_res.json()
        autumn_id = autumn["id"]
        assert autumn["item_count"] == 2
        assert [item["title"] for item in autumn["items"]] == [
            "Piranesi",
            "The Left Hand of Darkness",
        ]
        assert [item["book_type"] for item in autumn["items"]] == ["read", "candidate"]

        # Verify GET /api/lists reports live count and smart metadata
        listed = client.get("/api/lists", headers=headers).json()["lists"]
        autumn_summary = next(row for row in listed if row["id"] == autumn_id)
        assert autumn_summary["list_kind"] == "smart"
        assert autumn_summary["item_count"] == 2
        assert autumn_summary["members"] == []

        # 2. Live update: add "autumn" tag to c_unowned_ebook and mark owned -> count updates immediately
        with transaction() as con:
            con.execute(
                "UPDATE candidates SET tags=?, owned=1 WHERE id=?",
                (json.dumps(["sci-fi", "autumn"]), c_unowned_ebook),
            )

        updated_detail = client.get(f"/api/lists/{autumn_id}", headers=headers).json()
        assert updated_detail["item_count"] == 3
        assert [item["title"] for item in updated_detail["items"]] == [
            "A Memory Called Empire",
            "Piranesi",
            "The Left Hand of Darkness",
        ]

        # 3. Edit smart list rules to shortlist + owned + ebook + year_min 2010 + score_high
        edited = client.put(
            f"/api/lists/{autumn_id}",
            headers=headers,
            json={
                "rules": {
                    "scope": "shortlist",
                    "book_format": "ebook",
                    "owned": True,
                    "year_min": 2010,
                    "year_max": 2025,
                    "sort": "score_high",
                }
            },
        )
        assert edited.status_code == 200, edited.text
        edited_data = edited.json()
        assert [item["title"] for item in edited_data["items"]] == [
            "A Memory Called Empire"
        ]

        # 4. History scope with min_rating and rating_high sort
        rated_res = client.post(
            "/api/lists",
            headers=headers,
            json={
                "name": "Top Rated History",
                "list_kind": "smart",
                "rules": {
                    "scope": "history",
                    "min_rating": 4.0,
                    "sort": "rating_high",
                },
            },
        )
        assert rated_res.status_code == 201, rated_res.text
        rated = rated_res.json()
        assert [item["read_id"] for item in rated["items"]] == [r_autumn_high]
        assert r_autumn_low not in [item["read_id"] for item in rated["items"]]
        assert c_owned_ebook not in [item["candidate_id"] for item in rated["items"]]

        # 5. OPDS list index & acquisition feed work on smart lists identically to manual lists
        token_res = client.post(
            "/api/settings/feed-tokens",
            headers=headers,
            json={"name": "Smart List OPDS Test"},
        )
        assert token_res.status_code == 200, token_res.text
        opds_token = token_res.json()["token"]

        opds_index = client.get(f"/feeds/{opds_token}/opds/lists")
        assert opds_index.status_code == 200
        assert "Autumn Reads" in opds_index.text
        assert "1 book" in opds_index.text

        opds_feed = client.get(f"/feeds/{opds_token}/opds/lists/{autumn_id}")
        assert opds_feed.status_code == 200
        assert "A Memory Called Empire" in opds_feed.text

        # 6. Similarity seeding (similar_to_list) works on smart lists
        sim_res = client.get(
            f"/api/recommendations?status=recommended&similar_to_list={autumn_id}",
            headers=headers,
        )
        assert sim_res.status_code == 200, sim_res.text
        sim_meta = json.loads(sim_res.headers["X-Bookward-Similar-Anchor"])
        assert sim_meta.get("entity_type") == "list"
        assert sim_meta.get("entity_id") == autumn_id
        assert sim_meta.get("total_seed_count") == 1





def test_library_export_includes_evaluated_smart_lists(database) -> None:
    _seed_books()
    with transaction() as con:
        create_custom_list_in_connection(
            con,
            "Le Guin picks",
            list_kind="smart",
            rules={"sort": "title"},
        )

    payload = build_library_export_payload()

    exported = payload["lists"][0]
    assert exported["list_kind"] == "smart"
    assert exported["rules"]["sort"] == "title"
    titles = [item["title"] for item in exported["items"]]
    assert titles == [
        "A Memory Called Empire",
        "Piranesi",
        "The Dispossessed",
        "The Left Hand of Darkness",
    ]
    assert [
        item["book_type"] for item in exported["items"] if item["title"] == "Piranesi"
    ] == ["read"]
    for book in payload["reads"]:
        assert [entry["list"] for entry in book["lists"]] == ["Le Guin picks"], book["title"]
    for book in payload["shortlist"]:
        expected = [] if book["title"] == "Piranesi" else ["Le Guin picks"]
        assert [entry["list"] for entry in book["lists"]] == expected, book["title"]


def test_smart_list_rejects_minimum_rating_on_shortlist_scope() -> None:
    with pytest.raises(ValueError, match="Shortlist books have no rating"):
        validate_smart_list_rules({"scope": "shortlist", "min_rating": 4})
    assert validate_smart_list_rules({"scope": "all", "min_rating": 4})["min_rating"] == 4


def test_smart_list_summary_counts_match_the_evaluated_items(database) -> None:
    _seed_books()
    rule_sets = [
        {},
        {"scope": "shortlist"},
        {"scope": "history", "min_rating": 5},
        {"owned": False},
        {"book_format": "ebook"},
        {"include_tags": ["sci-fi"]},
        {"exclude_tags": ["sci-fi"]},
        {"year_min": 1900},
    ]
    with transaction() as con:
        con.execute("UPDATE reads SET tags='[\"sci-fi\"]' WHERE title='Piranesi'")
        details = [
            create_custom_list_in_connection(con, f"List {n}", list_kind="smart", rules=rules)
            for n, rules in enumerate(rule_sets)
        ]
        counts = {row["id"]: row["item_count"] for row in list_custom_lists_in_connection(con)}

    assert counts == {detail["id"]: len(detail["items"]) for detail in details}


def test_smart_list_excludes_read_candidates_and_deduplicates_editions(database) -> None:
    headers = authenticated_headers()
    with transaction() as con:
        # Read 1: matched by ISBN and by title+author
        r_isbn = int(
            con.execute(
                "INSERT INTO reads (title, author, rating, read_at, isbn, source) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    "The Ocean at the End of the Lane",
                    "Neil Gaiman",
                    5.0,
                    "2026-01-10",
                    "9780062255655",
                    "manual",
                ),
            ).lastrowid
        )
        # Read 2: matched via read_metadata.verified_work_id + candidate_quality.openlibrary_work_id
        r_work = int(
            con.execute(
                "INSERT INTO reads (title, author, rating, read_at, source) "
                "VALUES (?, ?, ?, ?, ?)",
                ("Dune", "Frank Herbert", 4.5, "2026-01-12", "manual"),
            ).lastrowid
        )
        r_work_row = dict(con.execute("SELECT * FROM reads WHERE id=?", (r_work,)).fetchone())
        con.execute(
            "INSERT INTO read_metadata "
            "(read_id, verified_work_id, identity_provider, identity_provider_id, identity_hash) "
            "VALUES (?, ?, 'openlibrary', ?, ?)",
            (
                r_work,
                "/works/OL893415W",
                "/works/OL893415W",
                read_metadata_identity_hash(r_work_row),
            ),
        )
        # Read 3: matched via with_read_candidate_isbns (verified ISBN borrowed from status='read' candidate)
        r_borrowed = int(
            con.execute(
                "INSERT INTO reads (title, author, rating, read_at, source) "
                "VALUES (?, ?, ?, ?, ?)",
                ("The Goblin Emperor", "Katherine Addison", 5.0, "2026-01-15", "manual"),
            ).lastrowid
        )
        c_read_bridge = int(
            con.execute(
                "INSERT INTO candidates (title, author, status, normalized_key) "
                "VALUES (?, ?, 'read', ?)",
                (
                    "The Goblin Emperor",
                    "Katherine Addison",
                    "the goblin emperor::katherine addison::read-bridge",
                ),
            ).lastrowid
        )
        con.execute(
            "UPDATE candidate_quality "
            "SET quality_status='accepted', isbn_verified=1, isbn13='9780765326997', flags_json='[]' "
            "WHERE candidate_id=?",
            (c_read_bridge,),
        )

        # Already-read candidates that must be excluded from both shortlist and all scopes
        con.execute(
            "INSERT INTO candidates (title, author, status, normalized_key, isbn13) "
            "VALUES (?, ?, 'saved', ?, ?)",
            (
                "Ocean Lane Collector Edition",
                "N. Gaiman",
                "ocean-isbn-dup",
                "9780062255655",
            ),
        )
        con.execute(
            "INSERT INTO candidates (title, author, status, normalized_key) "
            "VALUES (?, ?, 'imported', ?)",
            (
                "The Ocean at the End of the Lane",
                "Neil Gaiman",
                "ocean-title-author-dup",
            ),
        )
        c_work_dup = int(
            con.execute(
                "INSERT INTO candidates (title, author, status, normalized_key) "
                "VALUES (?, ?, 'saved', ?)",
                ("Arrakis Chronicles", "F. H.", "dune-work-id-dup"),
            ).lastrowid
        )
        con.execute(
            "UPDATE candidate_quality "
            "SET quality_status='accepted', openlibrary_work_id='/works/OL893415W', flags_json='[]' "
            "WHERE candidate_id=?",
            (c_work_dup,),
        )
        con.execute(
            "INSERT INTO candidates (title, author, status, normalized_key, isbn13) "
            "VALUES (?, ?, 'saved', ?, ?)",
            (
                "Goblin Court Special",
                "K. Addison",
                "goblin-borrowed-isbn-dup",
                "9780765326997",
            ),
        )

        # Unread duplicate editions: saved must beat imported even when imported is newer
        con.execute(
            "INSERT INTO candidates (title, author, status, normalized_key, created_at, updated_at) "
            "VALUES (?, ?, 'imported', ?, ?, ?)",
            (
                "The Dispossessed",
                "Ursula K. Le Guin",
                "dispossessed-imported",
                "2026-03-01 00:00:00",
                "2026-03-01 00:00:00",
            ),
        )
        c_saved_winner = int(
            con.execute(
                "INSERT INTO candidates (title, author, status, normalized_key, created_at, updated_at) "
                "VALUES (?, ?, 'saved', ?, ?, ?)",
                (
                    "The Dispossessed",
                    "Ursula K. Le Guin",
                    "dispossessed-saved",
                    "2026-01-01 00:00:00",
                    "2026-01-01 00:00:00",
                ),
            ).lastrowid
        )

        # Unread duplicate editions with same status: newer timestamp wins, then lower id
        con.execute(
            "INSERT INTO candidates (title, author, status, normalized_key, created_at, updated_at) "
            "VALUES (?, ?, 'saved', ?, ?, ?)",
            (
                "A Memory Called Empire",
                "Arkady Martine",
                "memory-older",
                "2026-01-01 00:00:00",
                "2026-01-01 00:00:00",
            ),
        )
        c_tie_winner = int(
            con.execute(
                "INSERT INTO candidates (title, author, status, normalized_key, created_at, updated_at) "
                "VALUES (?, ?, 'saved', ?, ?, ?)",
                (
                    "A Memory Called Empire",
                    "Arkady Martine",
                    "memory-newer-low-id",
                    "2026-02-01 00:00:00",
                    "2026-02-01 00:00:00",
                ),
            ).lastrowid
        )
        con.execute(
            "INSERT INTO candidates (title, author, status, normalized_key, created_at, updated_at) "
            "VALUES (?, ?, 'saved', ?, ?, ?)",
            (
                "A Memory Called Empire",
                "Arkady Martine",
                "memory-newer-high-id",
                "2026-02-01 00:00:00",
                "2026-02-01 00:00:00",
            ),
        )

        # Unread candidate with quarantined quality work ID matching Read 2 must NOT be dropped
        c_quarantined_ok = int(
            con.execute(
                "INSERT INTO candidates (title, author, status, normalized_key) "
                "VALUES (?, ?, 'saved', ?)",
                ("Starless Sea", "Erin Morgenstern", "starless-sea-quarantined"),
            ).lastrowid
        )
        con.execute(
            "UPDATE candidate_quality "
            "SET quality_status='quarantine', openlibrary_work_id='/works/OL893415W' "
            "WHERE candidate_id=?",
            (c_quarantined_ok,),
        )

        initial_candidate_count = con.execute("SELECT COUNT(*) FROM candidates").fetchone()[0]
        initial_read_count = con.execute("SELECT COUNT(*) FROM reads").fetchone()[0]

        shortlist_list = create_custom_list_in_connection(
            con,
            "Clean Shortlist",
            list_kind="smart",
            rules={"scope": "shortlist", "sort": "title"},
        )
        all_list = create_custom_list_in_connection(
            con,
            "Clean All",
            list_kind="smart",
            rules={"scope": "all", "sort": "title"},
        )
        summaries = {
            row["id"]: row for row in list_custom_lists_in_connection(con)
        }

        assert [item["candidate_id"] for item in shortlist_list["items"]] == [
            c_tie_winner,
            c_quarantined_ok,
            c_saved_winner,
        ]
        assert shortlist_list["item_count"] == 3
        assert summaries[shortlist_list["id"]]["item_count"] == 3

        assert all_list["item_count"] == 6
        assert summaries[all_list["id"]]["item_count"] == 6
        assert sorted(
            item["read_id"] for item in all_list["items"] if item["book_type"] == "read"
        ) == sorted([r_isbn, r_work, r_borrowed])
        assert sorted(
            item["candidate_id"] for item in all_list["items"] if item["book_type"] == "candidate"
        ) == sorted([c_tie_winner, c_quarantined_ok, c_saved_winner])

        # Non-destructive: database rows must be untouched
        assert con.execute("SELECT COUNT(*) FROM candidates").fetchone()[0] == initial_candidate_count
        assert con.execute("SELECT COUNT(*) FROM reads").fetchone()[0] == initial_read_count

    # Verify OPDS index and feed inherit deduplicated counts and items
    with TestClient(app) as client:
        token_res = client.post(
            "/api/settings/feed-tokens",
            headers=headers,
            json={"name": "Dedup OPDS"},
        )
        assert token_res.status_code == 200, token_res.text
        token = token_res.json()["token"]

        opds_index = client.get(f"/feeds/{token}/opds/lists")
        assert opds_index.status_code == 200
        assert "3 books" in opds_index.text
        assert "6 books" in opds_index.text

        opds_shortlist = client.get(f"/feeds/{token}/opds/lists/{shortlist_list['id']}")
        assert opds_shortlist.status_code == 200
        assert "The Dispossessed" in opds_shortlist.text
        assert "Ocean Lane Collector Edition" not in opds_shortlist.text
        assert "Arrakis Chronicles" not in opds_shortlist.text
        assert "Goblin Court Special" not in opds_shortlist.text
        assert opds_shortlist.text.count("A Memory Called Empire") == 1


def test_smart_list_read_index_shared_and_skipped_for_history_and_min_rating(
    database, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed_books()
    build_calls = 0
    original_builder = custom_lists_module._build_smart_list_read_identity_index

    def _counting_builder(con: sqlite3.Connection):
        nonlocal build_calls
        build_calls += 1
        return original_builder(con)

    monkeypatch.setattr(
        custom_lists_module,
        "_build_smart_list_read_identity_index",
        _counting_builder,
    )

    with transaction() as con:
        create_custom_list_in_connection(
            con, "History Only", list_kind="smart", rules={"scope": "history"}
        )
        create_custom_list_in_connection(
            con,
            "Rated Only",
            list_kind="smart",
            rules={"scope": "all", "min_rating": 4.0},
        )
        build_calls = 0
        history_summaries = list_custom_lists_in_connection(con)
        assert len(history_summaries) == 2
        assert build_calls == 0

        create_custom_list_in_connection(
            con, "Shortlist A", list_kind="smart", rules={"scope": "shortlist"}
        )
        create_custom_list_in_connection(
            con, "All B", list_kind="smart", rules={"scope": "all"}
        )
        build_calls = 0
        all_summaries = list_custom_lists_in_connection(con)
        assert len(all_summaries) == 4
        assert build_calls == 1


def test_smart_list_handles_reduced_sqlite_schema_without_metadata_or_quality_tables(
    database,
) -> None:
    _seed_books()
    with transaction() as con:
        con.execute("DROP TABLE read_metadata")
        con.execute("DROP TABLE candidate_quality")
        shortlist_list = create_custom_list_in_connection(
            con,
            "Reduced Shortlist",
            list_kind="smart",
            rules={"scope": "shortlist", "sort": "title"},
        )
        all_list = create_custom_list_in_connection(
            con,
            "Reduced All",
            list_kind="smart",
            rules={"scope": "all", "sort": "title"},
        )
        summaries = {
            row["id"]: row["item_count"] for row in list_custom_lists_in_connection(con)
        }
        detail_shortlist = get_custom_list_detail_in_connection(con, shortlist_list["id"])
        detail_all = get_custom_list_detail_in_connection(con, all_list["id"])

    assert [item["title"] for item in detail_shortlist["items"]] == [
        "A Memory Called Empire",
        "The Dispossessed",
    ]
    assert [item["title"] for item in detail_all["items"]] == [
        "A Memory Called Empire",
        "Piranesi",
        "The Dispossessed",
        "The Left Hand of Darkness",
    ]
    assert summaries[shortlist_list["id"]] == len(detail_shortlist["items"]) == 2
    assert summaries[all_list["id"]] == len(detail_all["items"]) == 4


def test_similar_to_list_weights_overlapped_smart_and_manual_lists_equally_to_clean_list(
    database, monkeypatch: pytest.MonkeyPatch
) -> None:
    import numpy as np

    monkeypatch.setattr(
        embeddings,
        "get_embedder",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("embedder must not be called")
        ),
    )

    def _store_vec(con: sqlite3.Connection, entity_type: str, entity_id: int, vec: list[float]) -> None:
        table = "reads" if entity_type == "read" else "candidates"
        item = dict(con.execute(f"SELECT * FROM {table} WHERE id=?", (entity_id,)).fetchone())
        digest = embeddings.content_hash(scoring.document(item))
        arr = np.asarray(vec, dtype=np.float32)
        con.execute(
            "INSERT OR REPLACE INTO embeddings "
            "(entity_type, entity_id, backend, model, vector, dimensions, content_hash) "
            "VALUES (?, ?, 'fastembed', 'BAAI/bge-small-en-v1.5', ?, ?, ?)",
            (entity_type, entity_id, arr.tobytes(), int(arr.size), digest),
        )

    with transaction() as con:
        con.execute(
            "INSERT OR REPLACE INTO settings(key, value) VALUES ('embedding_backend', 'fastembed')"
        )
        con.execute(
            "INSERT OR REPLACE INTO settings(key, value) "
            "VALUES ('embedding_model', 'BAAI/bge-small-en-v1.5')"
        )
        source_id = int(
            con.execute(
                "INSERT INTO sources(name, url, enabled, kind, is_default) "
                "VALUES ('Feed', 'https://example.com/feed.xml', 1, 'rss', 0)"
            ).lastrowid
        )

        # Work A ("Orchard Seed"): present as a read AND two overlapped shortlist candidates
        r_orchard = int(
            con.execute(
                "INSERT INTO reads (title, author, rating, read_at, source, isbn) "
                "VALUES (?, ?, 5.0, '2026-01-10', 'manual', '9780000000001')",
                ("Orchard Seed", "Clara Vance"),
            ).lastrowid
        )
        c_orchard_saved = int(
            con.execute(
                "INSERT INTO candidates (title, author, status, normalized_key, source_id, isbn13) "
                "VALUES (?, ?, 'saved', 'orchard-saved', ?, '9780000000001')",
                ("Orchard Seed", "Clara Vance", source_id),
            ).lastrowid
        )
        c_orchard_imported = int(
            con.execute(
                "INSERT INTO candidates (title, author, status, normalized_key, source_id, isbn13) "
                "VALUES (?, ?, 'imported', 'orchard-imported', ?, '9780000000001')",
                ("Orchard Seed: Special Edition", "Clara Vance", source_id),
            ).lastrowid
        )

        # Work B ("Harbor Seed"): present once as an unread shortlist candidate
        c_harbor = int(
            con.execute(
                "INSERT INTO candidates (title, author, status, normalized_key, source_id) "
                "VALUES (?, ?, 'saved', 'harbor-saved', ?)",
                ("Harbor Seed", "Jonas Pike", source_id),
            ).lastrowid
        )

        # Recommended candidates: clean centroid (0.707, 0.707) prefers Harbor Echo over Orchard Echo;
        # a 3x-overweighted Work A centroid (0.949, 0.316) would flip Orchard Echo above Harbor Echo.
        c_harbor_echo = int(
            con.execute(
                "INSERT INTO candidates (title, author, status, normalized_key, source_id, score) "
                "VALUES (?, ?, 'recommended', 'harbor-echo', ?, 80.0)",
                ("Harbor Echo", "M. Shore", source_id),
            ).lastrowid
        )
        c_orchard_echo = int(
            con.execute(
                "INSERT INTO candidates (title, author, status, normalized_key, source_id, score) "
                "VALUES (?, ?, 'recommended', 'orchard-echo', ?, 80.0)",
                ("Orchard Echo", "M. Grove", source_id),
            ).lastrowid
        )
        for cid in (
            c_orchard_saved,
            c_orchard_imported,
            c_harbor,
            c_harbor_echo,
            c_orchard_echo,
        ):
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted' WHERE candidate_id=?",
                (cid,),
            )

        _store_vec(con, "read", r_orchard, [1.0, 0.0, 0.0, 0.0])
        _store_vec(con, "candidate", c_orchard_saved, [1.0, 0.0, 0.0, 0.0])
        _store_vec(con, "candidate", c_orchard_imported, [1.0, 0.0, 0.0, 0.0])
        _store_vec(con, "candidate", c_harbor, [0.0, 1.0, 0.0, 0.0])
        _store_vec(con, "candidate", c_harbor_echo, [0.6, 0.8, 0.0, 0.0])
        _store_vec(con, "candidate", c_orchard_echo, [0.95, 0.31, 0.0, 0.0])

        clean_manual = create_custom_list_in_connection(con, "Clean Manual")
        add_custom_list_item_in_connection(con, clean_manual["id"], read_id=r_orchard)
        add_custom_list_item_in_connection(con, clean_manual["id"], candidate_id=c_harbor)

        overlapped_smart = create_custom_list_in_connection(
            con, "Overlapped Smart", list_kind="smart", rules={"scope": "all"}
        )

        overlapped_manual = create_custom_list_in_connection(con, "Overlapped Manual")
        add_custom_list_item_in_connection(con, overlapped_manual["id"], read_id=r_orchard)
        add_custom_list_item_in_connection(
            con, overlapped_manual["id"], candidate_id=c_orchard_saved
        )
        add_custom_list_item_in_connection(
            con, overlapped_manual["id"], candidate_id=c_orchard_imported
        )
        add_custom_list_item_in_connection(con, overlapped_manual["id"], candidate_id=c_harbor)

    headers = authenticated_headers()
    with TestClient(app) as client:
        results = {}
        for label, lid in (
            ("clean_manual", clean_manual["id"]),
            ("overlapped_smart", overlapped_smart["id"]),
            ("overlapped_manual", overlapped_manual["id"]),
        ):
            res = client.get(
                f"/api/recommendations?status=recommended&similar_to_list={lid}",
                headers=headers,
            )
            assert res.status_code == 200, (label, res.text)
            meta = json.loads(res.headers["X-Bookward-Similar-Anchor"])
            titles = [row["title"] for row in res.json()]
            results[label] = (meta["seed_count"], titles)

    assert results["clean_manual"] == (2, ["Harbor Echo", "Orchard Echo"])
    assert results["overlapped_smart"] == results["clean_manual"]
    assert results["overlapped_manual"] == results["clean_manual"]
