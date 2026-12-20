from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from auth_helpers import authenticated_headers

from afterword_engine import profiles
from afterword_engine.book_link_transfers import transfer_book_links_in_connection
from afterword_engine.book_loans import BookLoanTransferConflictError
from afterword_engine.config import settings
from afterword_engine.custom_lists import (
    CUSTOM_LIST_NOTE_MERGE_SEPARATOR,
    MAX_CUSTOM_LIST_ITEM_NOTE_LENGTH,
    CustomListNoteMergeConflictError,
)
from afterword_engine.database import connect, initialize, transaction
from afterword_engine.main import app


@pytest.fixture()
def database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "book-link-transfers.db"))
    monkeypatch.setattr(settings, "backup_dir", str(tmp_path / "backups"))
    initialize(seed_demo=False)
    profiles.initialize_auth()
    return settings.db


def _insert_candidate(
    *,
    title: str,
    author: str,
    status: str = "saved",
    isbn13: str = "",
    normalized_key: str | None = None,
) -> int:
    with transaction() as con:
        cur = con.execute(
            "INSERT INTO candidates "
            "(title, author, status, isbn13, normalized_key) "
            "VALUES (?, ?, ?, ?, ?)",
            (
                title,
                author,
                status,
                isbn13,
                normalized_key or f"{title.lower()}::{author.lower()}",
            ),
        )
        return int(cur.lastrowid)


def _insert_read(
    *,
    title: str,
    author: str,
    rating: float | None = 4.5,
    isbn: str | None = None,
) -> int:
    with transaction() as con:
        cur = con.execute(
            "INSERT INTO reads "
            "(title, author, rating, read_at, source, isbn) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (title, author, rating, "2026-03-01", "manual", isbn),
        )
        return int(cur.lastrowid)


def test_round_trip_mark_read_and_remove_read_to_shortlist_preserves_all_links(
    database: str,
) -> None:
    headers = authenticated_headers()
    cand_id = _insert_candidate(
        title="The Dispossessed",
        author="Ursula K. Le Guin",
        status="saved",
        isbn13="9780061054884",
    )
    other_cand_id = _insert_candidate(
        title="Lathe of Heaven",
        author="Ursula K. Le Guin",
        status="saved",
    )

    with TestClient(app) as client:
        # 1. Create a custom list with the candidate and a neighbor item
        lst = client.post(
            "/api/lists",
            headers=headers,
            json={"name": "Le Guin Queue"},
        ).json()
        client.post(
            f"/api/lists/{lst['id']}/items",
            headers=headers,
            json={"candidate_id": other_cand_id, "note": "First in queue"},
        )
        client.post(
            f"/api/lists/{lst['id']}/items",
            headers=headers,
            json={"candidate_id": cand_id, "note": "Read for sci-fi book club"},
        )

        # 2. Assign candidate to a reading challenge prompt
        challenge = client.post(
            "/api/challenges",
            headers=headers,
            json={"title": "2026 Classics", "year": "2026", "prompts": ["Utopian sci-fi"]},
        ).json()["challenge"]
        prompt_id = challenge["prompts"][0]["id"]
        assign_res = client.patch(
            f"/api/challenges/{challenge['id']}/prompts/{prompt_id}",
            headers=headers,
            json={"candidate_id": cand_id},
        )
        assert assign_res.status_code == 200

        # 3. Record an active loan AND a historical returned loan on the candidate
        with transaction() as con:
            returned_loan_id = int(
                con.execute(
                    "INSERT INTO book_loans "
                    "(candidate_id, direction, counterparty, loaned_at, returned_at, note) "
                    "VALUES (?, 'borrowed', 'Public Library', '2026-01-01', '2026-01-14', 'First checkout')",
                    (cand_id,),
                ).lastrowid
            )
        loan_res = client.put(
            f"/api/recommendations/{cand_id}/loan",
            headers=headers,
            json={
                "direction": "borrowed",
                "counterparty": "Neighborhood Library",
                "loaned_at": "2026-02-10",
                "due_at": "2026-03-10",
                "note": "Hardcover edition",
            },
        )
        assert loan_res.status_code == 200
        active_loan_id = loan_res.json()["active_loan"]["id"]

        # 4. Forward: Mark Read
        mark_res = client.post(
            f"/api/recommendations/{cand_id}/read",
            headers=headers,
            json={"rating": 5.0, "read_at": "2026-03-01"},
        )
        assert mark_res.status_code == 200, mark_res.text
        read_id = mark_res.json()["read_id"]
        assert mark_res.json()["promoted_prompt_count"] == 1

        # Verify forward transfer across all three tables
        list_after_mark = client.get(f"/api/lists/{lst['id']}", headers=headers).json()
        assert len(list_after_mark["items"]) == 2
        assert list_after_mark["items"][1]["read_id"] == read_id
        assert list_after_mark["items"][1]["candidate_id"] is None
        assert list_after_mark["items"][1]["note"] == "Read for sci-fi book club"

        challenges_after_mark = client.get("/api/challenges", headers=headers).json()["challenges"]
        prompt_after_mark = challenges_after_mark[0]["prompts"][0]
        assert prompt_after_mark["read_id"] == read_id
        assert prompt_after_mark["candidate_id"] is None
        assert prompt_after_mark["status"] == "completed"
        assert prompt_after_mark["completed"] is True

        # Also add a read-side-only returned loan while it's in reading history
        with transaction() as con:
            read_only_returned_loan_id = int(
                con.execute(
                    "INSERT INTO book_loans "
                    "(read_id, direction, counterparty, loaned_at, returned_at, note) "
                    "VALUES (?, 'lent', 'Maya', '2026-03-02', '2026-03-05', 'Quick borrow')",
                    (read_id,),
                ).lastrowid
            )

        # 5. Reverse: Remove Read back to Shortlist
        remove_res = client.request(
            "DELETE",
            f"/api/reading-history/{read_id}",
            headers=headers,
            json={"target_status": "shortlist"},
        )
        assert remove_res.status_code == 200, remove_res.text
        assert remove_res.json()["target_status"] == "shortlist"
        assert any(
            item["id"] == cand_id and item["status"] == "saved"
            for item in remove_res.json()["restored_candidates"]
        )

        # Verify reverse transfer preserved ALL custom_list_items & notes
        list_after_remove = client.get(f"/api/lists/{lst['id']}", headers=headers).json()
        assert len(list_after_remove["items"]) == 2
        assert list_after_remove["items"][0]["candidate_id"] == other_cand_id
        assert list_after_remove["items"][0]["position"] == 1
        assert list_after_remove["items"][1]["candidate_id"] == cand_id
        assert list_after_remove["items"][1]["read_id"] is None
        assert list_after_remove["items"][1]["position"] == 2
        assert list_after_remove["items"][1]["note"] == "Read for sci-fi book club"

        # Verify reverse transfer preserved reading_challenge_prompts as planned on cand_id
        challenges_after_remove = client.get("/api/challenges", headers=headers).json()["challenges"]
        prompt_after_remove = challenges_after_remove[0]["prompts"][0]
        assert prompt_after_remove["candidate_id"] == cand_id
        assert prompt_after_remove["read_id"] is None
        assert prompt_after_remove["status"] == "planned"
        assert prompt_after_remove["completed"] is False
        assert prompt_after_remove["planned_book"]["title"] == "The Dispossessed"

        # Verify reverse transfer preserved active + returned book_loans on cand_id
        shortlist_res = client.get("/api/recommendations?status=saved", headers=headers)
        assert shortlist_res.status_code == 200
        restored_item = next(item for item in shortlist_res.json() if item["id"] == cand_id)
        assert restored_item["active_loan"] is not None
        assert restored_item["active_loan"]["id"] == active_loan_id
        assert restored_item["active_loan"]["candidate_id"] == cand_id
        assert restored_item["active_loan"]["read_id"] is None
        assert restored_item["active_loan"]["counterparty"] == "Neighborhood Library"

        with connect() as con:
            loans = {
                int(row["id"]): dict(row)
                for row in con.execute(
                    "SELECT id, candidate_id, read_id, returned_at, counterparty FROM book_loans"
                ).fetchall()
            }
            assert set(loans) == {active_loan_id, returned_loan_id, read_only_returned_loan_id}
            for loan_row in loans.values():
                assert loan_row["candidate_id"] == cand_id
                assert loan_row["read_id"] is None


def test_remove_read_to_shortlist_transfers_read_only_active_loan_and_merges_list_notes(
    database: str,
) -> None:
    headers = authenticated_headers()
    cand_id = _insert_candidate(title="Piranesi", author="Susanna Clarke", status="saved")
    read_id = _insert_read(title="Piranesi", author="Susanna Clarke", rating=5.0)

    with TestClient(app) as client:
        lst = client.post("/api/lists", headers=headers, json={"name": "Favorites"}).json()
        client.post(
            f"/api/lists/{lst['id']}/items",
            headers=headers,
            json={"candidate_id": cand_id, "note": "Shortlist note"},
        )
        client.post(
            f"/api/lists/{lst['id']}/items",
            headers=headers,
            json={"read_id": read_id, "note": "Read note"},
        )

        # Active loan created ONLY on the read entry
        loan_res = client.put(
            f"/api/reading-history/{read_id}/loan",
            headers=headers,
            json={
                "direction": "lent",
                "counterparty": "Jordan",
                "loaned_at": "2026-03-01",
                "note": "Signed copy",
            },
        )
        assert loan_res.status_code == 200
        read_loan_id = loan_res.json()["active_loan"]["id"]

        # Challenge prompt assigned directly to the read entry
        challenge = client.post(
            "/api/challenges",
            headers=headers,
            json={"title": "Labyrinth Challenge", "prompts": ["Book set in a strange house"]},
        ).json()["challenge"]
        prompt_id = challenge["prompts"][0]["id"]
        client.patch(
            f"/api/challenges/{challenge['id']}/prompts/{prompt_id}",
            headers=headers,
            json={"read_id": read_id},
        )

        # Remove read -> shortlist should merge list notes, move read-only loan, and revert prompt
        remove_res = client.request(
            "DELETE",
            f"/api/reading-history/{read_id}",
            headers=headers,
            json={"target_status": "shortlist"},
        )
        assert remove_res.status_code == 200, remove_res.text

        detail = client.get(f"/api/lists/{lst['id']}", headers=headers).json()
        assert len(detail["items"]) == 1
        assert detail["items"][0]["candidate_id"] == cand_id
        assert detail["items"][0]["read_id"] is None
        assert detail["items"][0]["position"] == 1
        assert (
            detail["items"][0]["note"]
            == f"Shortlist note{CUSTOM_LIST_NOTE_MERGE_SEPARATOR}Read note"
        )

        shortlist_item = next(
            item
            for item in client.get("/api/recommendations?status=saved", headers=headers).json()
            if item["id"] == cand_id
        )
        assert shortlist_item["active_loan"]["id"] == read_loan_id
        assert shortlist_item["active_loan"]["counterparty"] == "Jordan"
        assert shortlist_item["active_loan"]["read_id"] is None

        challenges = client.get("/api/challenges", headers=headers).json()["challenges"]
        assert challenges[0]["prompts"][0]["candidate_id"] == cand_id
        assert challenges[0]["prompts"][0]["read_id"] is None
        assert challenges[0]["prompts"][0]["status"] == "planned"


def test_remove_read_to_shortlist_rejects_list_note_overflow_with_409_and_full_rollback(
    database: str,
) -> None:
    headers = authenticated_headers()
    cand_id = _insert_candidate(title="Hyperion", author="Dan Simmons", status="saved")
    read_id = _insert_read(title="Hyperion", author="Dan Simmons", rating=4.5)

    long_cand_note = "C" * 300
    long_read_note = "R" * 300
    assert (
        len(f"{long_cand_note}{CUSTOM_LIST_NOTE_MERGE_SEPARATOR}{long_read_note}")
        > MAX_CUSTOM_LIST_ITEM_NOTE_LENGTH
    )

    with TestClient(app) as client:
        lst = client.post("/api/lists", headers=headers, json={"name": "Long Notes"}).json()
        client.post(
            f"/api/lists/{lst['id']}/items",
            headers=headers,
            json={"candidate_id": cand_id, "note": long_cand_note},
        )
        client.post(
            f"/api/lists/{lst['id']}/items",
            headers=headers,
            json={"read_id": read_id, "note": long_read_note},
        )
        loan_res = client.put(
            f"/api/reading-history/{read_id}/loan",
            headers=headers,
            json={"direction": "lent", "counterparty": "Alex", "loaned_at": "2026-03-01"},
        )
        assert loan_res.status_code == 200
        loan_id = loan_res.json()["active_loan"]["id"]

        challenge = client.post(
            "/api/challenges",
            headers=headers,
            json={"title": "Sci-Fi", "prompts": ["Space opera"]},
        ).json()["challenge"]
        prompt_id = challenge["prompts"][0]["id"]
        client.patch(
            f"/api/challenges/{challenge['id']}/prompts/{prompt_id}",
            headers=headers,
            json={"read_id": read_id},
        )

        res = client.request(
            "DELETE",
            f"/api/reading-history/{read_id}",
            headers=headers,
            json={"target_status": "shortlist"},
        )
        assert res.status_code == 409, res.text
        assert "Long Notes" in res.json()["detail"]
        assert str(MAX_CUSTOM_LIST_ITEM_NOTE_LENGTH) in res.json()["detail"]

        # Full rollback: read, list items, loan, and prompt remain completely untouched
        with connect() as con:
            assert con.execute("SELECT id FROM reads WHERE id=?", (read_id,)).fetchone() is not None
            loan_row = con.execute(
                "SELECT candidate_id, read_id FROM book_loans WHERE id=?", (loan_id,)
            ).fetchone()
            assert loan_row["read_id"] == read_id
            assert loan_row["candidate_id"] is None
            prompt_row = con.execute(
                "SELECT candidate_id, read_id FROM reading_challenge_prompts WHERE id=?",
                (prompt_id,),
            ).fetchone()
            assert prompt_row["read_id"] == read_id
            assert prompt_row["candidate_id"] is None
            list_rows = con.execute(
                "SELECT candidate_id, read_id, note FROM custom_list_items WHERE list_id=? ORDER BY position",
                (lst["id"],),
            ).fetchall()
            assert len(list_rows) == 2
            assert list_rows[0]["candidate_id"] == cand_id
            assert list_rows[1]["read_id"] == read_id


def test_dual_active_loan_conflict_returns_409_and_rolls_back_in_both_directions(
    database: str,
) -> None:
    headers = authenticated_headers()
    cand_id = _insert_candidate(title="Dune", author="Frank Herbert", status="saved")
    read_id = _insert_read(title="Dune", author="Frank Herbert", rating=5.0)

    with TestClient(app) as client:
        # Non-conflicting custom list and challenge prompt to verify zero partial writes on 409
        lst = client.post("/api/lists", headers=headers, json={"name": "Desert Books"}).json()
        client.post(
            f"/api/lists/{lst['id']}/items",
            headers=headers,
            json={"read_id": read_id, "note": "Read list item"},
        )
        challenge = client.post(
            "/api/challenges",
            headers=headers,
            json={"title": "2026 Bingo", "prompts": ["Desert planet"]},
        ).json()["challenge"]
        prompt_id = challenge["prompts"][0]["id"]
        client.patch(
            f"/api/challenges/{challenge['id']}/prompts/{prompt_id}",
            headers=headers,
            json={"read_id": read_id},
        )

        # Distinct active loans on BOTH candidate and read
        cand_loan = client.put(
            f"/api/recommendations/{cand_id}/loan",
            headers=headers,
            json={"direction": "borrowed", "counterparty": "City Library", "loaned_at": "2026-02-01"},
        ).json()["active_loan"]
        read_loan = client.put(
            f"/api/reading-history/{read_id}/loan",
            headers=headers,
            json={"direction": "lent", "counterparty": "Sam", "loaned_at": "2026-02-15"},
        ).json()["active_loan"]

        # 1. Reverse conflict: Remove Read -> shortlist must fail with 409 and roll back
        reverse_res = client.request(
            "DELETE",
            f"/api/reading-history/{read_id}",
            headers=headers,
            json={"target_status": "shortlist"},
        )
        assert reverse_res.status_code == 409, reverse_res.text
        assert "Sam" in reverse_res.json()["detail"]
        assert "City Library" in reverse_res.json()["detail"]

        with connect() as con:
            assert con.execute("SELECT id FROM reads WHERE id=?", (read_id,)).fetchone() is not None
            assert (
                con.execute("SELECT read_id, candidate_id FROM book_loans WHERE id=?", (read_loan["id"],)).fetchone()[
                    "read_id"
                ]
                == read_id
            )
            assert (
                con.execute("SELECT read_id, candidate_id FROM book_loans WHERE id=?", (cand_loan["id"],)).fetchone()[
                    "candidate_id"
                ]
                == cand_id
            )
            # List item and challenge prompt were NOT mutated
            li = con.execute("SELECT read_id, candidate_id FROM custom_list_items WHERE list_id=?", (lst["id"],)).fetchone()
            assert li["read_id"] == read_id and li["candidate_id"] is None
            pr = con.execute("SELECT read_id, candidate_id FROM reading_challenge_prompts WHERE id=?", (prompt_id,)).fetchone()
            assert pr["read_id"] == read_id and pr["candidate_id"] is None

        # 2. Forward conflict: Mark Read when existing read also has distinct active loan must fail with 409
        forward_res = client.post(
            f"/api/recommendations/{cand_id}/read",
            headers=headers,
            json={"rating": 4.0},
        )
        assert forward_res.status_code == 409, forward_res.text
        assert "City Library" in forward_res.json()["detail"]
        assert "Sam" in forward_res.json()["detail"]

        with connect() as con:
            assert (
                con.execute("SELECT status FROM candidates WHERE id=?", (cand_id,)).fetchone()["status"]
                == "saved"
            )
            assert (
                con.execute("SELECT rating FROM reads WHERE id=?", (read_id,)).fetchone()["rating"]
                == 5.0
            )


def test_mark_read_sibling_shortlist_dual_active_loan_conflict_rolls_back_with_409(
    database: str,
) -> None:
    headers = authenticated_headers()
    primary_cid = _insert_candidate(
        title="The Left Hand of Darkness",
        author="Ursula K. Le Guin",
        status="saved",
        isbn13="9780441478125",
        normalized_key="the left hand of darkness::ursula k le guin::primary",
    )
    sibling_cid = _insert_candidate(
        title="The Left Hand of Darkness",
        author="Ursula K. Le Guin",
        status="saved",
        isbn13="9780441478125",
        normalized_key="the left hand of darkness::ursula k le guin::sibling",
    )

    with TestClient(app) as client:
        client.put(
            f"/api/recommendations/{primary_cid}/loan",
            headers=headers,
            json={"direction": "borrowed", "counterparty": "Library A", "loaned_at": "2026-02-01"},
        )
        client.put(
            f"/api/recommendations/{sibling_cid}/loan",
            headers=headers,
            json={"direction": "lent", "counterparty": "Friend B", "loaned_at": "2026-02-05"},
        )

        res = client.post(
            f"/api/recommendations/{primary_cid}/read",
            headers=headers,
            json={"rating": 5.0},
        )
        assert res.status_code == 409, res.text

        with connect() as con:
            assert con.execute("SELECT COUNT(*) FROM reads").fetchone()[0] == 0
            statuses = {
                int(r["id"]): r["status"]
                for r in con.execute("SELECT id, status FROM candidates").fetchall()
            }
            assert statuses == {primary_cid: "saved", sibling_cid: "saved"}


def test_remove_read_to_discover_preserves_existing_cleanup_behavior(database: str) -> None:
    headers = authenticated_headers()
    cand_id = _insert_candidate(title="Neuromancer", author="William Gibson", status="saved")

    with TestClient(app) as client:
        lst = client.post("/api/lists", headers=headers, json={"name": "Cyberpunk"}).json()
        client.post(
            f"/api/lists/{lst['id']}/items",
            headers=headers,
            json={"candidate_id": cand_id, "note": "Classic"},
        )
        challenge = client.post(
            "/api/challenges",
            headers=headers,
            json={"title": "80s Sci-Fi", "prompts": ["Cyberpunk pioneer"]},
        ).json()["challenge"]
        prompt_id = challenge["prompts"][0]["id"]
        client.patch(
            f"/api/challenges/{challenge['id']}/prompts/{prompt_id}",
            headers=headers,
            json={"candidate_id": cand_id},
        )

        mark_res = client.post(
            f"/api/recommendations/{cand_id}/read",
            headers=headers,
            json={"rating": 4.5},
        )
        assert mark_res.status_code == 200
        read_id = mark_res.json()["read_id"]

        client.put(
            f"/api/reading-history/{read_id}/loan",
            headers=headers,
            json={"direction": "lent", "counterparty": "Chris", "loaned_at": "2026-03-01"},
        )

        # Delete to discover: should clean up read-side links as before
        del_res = client.request(
            "DELETE",
            f"/api/reading-history/{read_id}",
            headers=headers,
            json={"target_status": "discover"},
        )
        assert del_res.status_code == 200

        detail = client.get(f"/api/lists/{lst['id']}", headers=headers).json()
        assert detail["items"] == []

        challenges = client.get("/api/challenges", headers=headers).json()["challenges"]
        assert challenges[0]["prompts"][0]["status"] == "open"
        assert challenges[0]["prompts"][0]["candidate_id"] is None
        assert challenges[0]["prompts"][0]["read_id"] is None

        with connect() as con:
            assert con.execute("SELECT COUNT(*) FROM book_loans").fetchone()[0] == 0


def test_transfer_book_links_in_connection_validates_arguments_and_returns_counts(
    database: str,
) -> None:
    cand_id = _insert_candidate(title="Ancillary Justice", author="Ann Leckie", status="saved")
    read_id = _insert_read(title="Ancillary Justice", author="Ann Leckie", rating=5.0)

    with transaction() as con:
        with pytest.raises(ValueError):
            transfer_book_links_in_connection(
                con,
                source_kind="candidate",
                source_id=cand_id,
                target_kind="candidate",
                target_id=cand_id,
            )

        zero_summary = transfer_book_links_in_connection(
            con,
            source_kind="candidate",
            source_id=0,
            target_kind="read",
            target_id=read_id,
        )
        assert zero_summary == {
            "custom_list_items": 0,
            "reading_challenge_prompts": 0,
            "book_loans": 0,
        }

        # Verify CustomListNoteMergeConflictError & BookLoanTransferConflictError types
        con.execute(
            "INSERT INTO book_loans (candidate_id, direction, counterparty, loaned_at) "
            "VALUES (?, 'borrowed', 'A', '2026-01-01')",
            (cand_id,),
        )
        con.execute(
            "INSERT INTO book_loans (read_id, direction, counterparty, loaned_at) "
            "VALUES (?, 'lent', 'B', '2026-01-02')",
            (read_id,),
        )
        with pytest.raises(BookLoanTransferConflictError):
            transfer_book_links_in_connection(
                con,
                source_kind="read",
                source_id=read_id,
                target_kind="candidate",
                target_id=cand_id,
            )

        con.execute("DELETE FROM book_loans")
        list_id = int(
            con.execute("INSERT INTO custom_lists (name) VALUES ('Overflow')").lastrowid
        )
        con.execute(
            "INSERT INTO custom_list_items (list_id, candidate_id, position, note) VALUES (?, ?, 1, ?)",
            (list_id, cand_id, "A" * 300),
        )
        con.execute(
            "INSERT INTO custom_list_items (list_id, read_id, position, note) VALUES (?, ?, 2, ?)",
            (list_id, read_id, "B" * 300),
        )
        with pytest.raises(CustomListNoteMergeConflictError):
            transfer_book_links_in_connection(
                con,
                source_kind="read",
                source_id=read_id,
                target_kind="candidate",
                target_id=cand_id,
            )
