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
from afterword_engine.ingestion import _apply_goodreads_read_rss, import_csv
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


def test_remove_read_to_discover_transfers_discover_links_and_reverts_prompt(
    database: str,
) -> None:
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

        loan_res = client.put(
            f"/api/reading-history/{read_id}/loan",
            headers=headers,
            json={"direction": "lent", "counterparty": "Chris", "loaned_at": "2026-03-01"},
        )
        assert loan_res.status_code == 200
        loan_id = loan_res.json()["active_loan"]["id"]

        # Delete to discover: transfers Discover-compatible links to restored candidate
        # while reverting reading challenge prompts to open (shortlist-only).
        del_res = client.request(
            "DELETE",
            f"/api/reading-history/{read_id}",
            headers=headers,
            json={"target_status": "discover"},
        )
        assert del_res.status_code == 200

        detail = client.get(f"/api/lists/{lst['id']}", headers=headers).json()
        assert len(detail["items"]) == 1
        assert detail["items"][0]["candidate_id"] == cand_id
        assert detail["items"][0]["read_id"] is None
        assert detail["items"][0]["note"] == "Classic"

        challenges = client.get("/api/challenges", headers=headers).json()["challenges"]
        assert challenges[0]["prompts"][0]["status"] == "open"
        assert challenges[0]["prompts"][0]["candidate_id"] is None
        assert challenges[0]["prompts"][0]["read_id"] is None

        with connect() as con:
            loan_row = con.execute(
                "SELECT id, candidate_id, read_id, counterparty FROM book_loans WHERE id=?",
                (loan_id,),
            ).fetchone()
            assert loan_row is not None
            assert loan_row["candidate_id"] == cand_id
            assert loan_row["read_id"] is None
            assert loan_row["counterparty"] == "Chris"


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
            "book_relationships": 0,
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


def test_import_csv_transfers_book_links_for_metadata_free_shortlist_candidate(
    database: str,
) -> None:
    cand_id = _insert_candidate(
        title="The Left Hand of Darkness",
        author="Ursula K. Le Guin",
        status="saved",
        isbn13="9780441478125",
    )

    with transaction() as con:
        list_id = int(
            con.execute("INSERT INTO custom_lists (name) VALUES ('Winter Queue')").lastrowid
        )
        list_item_id = int(
            con.execute(
                "INSERT INTO custom_list_items (list_id, candidate_id, position, note) "
                "VALUES (?, ?, 1, 'Read before spring')",
                (list_id, cand_id),
            ).lastrowid
        )
        challenge_id = int(
            con.execute(
                "INSERT INTO reading_challenges (title, year) VALUES ('2026 Sci-Fi', '2026')"
            ).lastrowid
        )
        prompt_id = int(
            con.execute(
                "INSERT INTO reading_challenge_prompts "
                "(challenge_id, position, title, candidate_id) "
                "VALUES (?, 1, 'Ice planet classic', ?)",
                (challenge_id, cand_id),
            ).lastrowid
        )
        active_loan_id = int(
            con.execute(
                "INSERT INTO book_loans "
                "(candidate_id, direction, counterparty, loaned_at, due_at, note) "
                "VALUES (?, 'borrowed', 'Central Library', '2026-02-01', '2026-03-01', 'Paperback')",
                (cand_id,),
            ).lastrowid
        )
        returned_loan_id = int(
            con.execute(
                "INSERT INTO book_loans "
                "(candidate_id, direction, counterparty, loaned_at, returned_at, note) "
                "VALUES (?, 'lent', 'Robin', '2025-11-01', '2025-11-20', 'Prior loan')",
                (cand_id,),
            ).lastrowid
        )

    csv_content = (
        "Title,Author,ISBN13,My Rating,Date Read,Exclusive Shelf\n"
        "The Left Hand of Darkness,Ursula K. Le Guin,9780441478125,5,2026/03/10,read\n"
    ).encode("utf-8")

    result = import_csv(csv_content)
    assert result["imported"] == 1

    with connect() as con:
        cand_row = con.execute(
            "SELECT status, shortlist_position FROM candidates WHERE id=?",
            (cand_id,),
        ).fetchone()
        assert cand_row["status"] == "read"
        assert cand_row["shortlist_position"] is None

        read_row = con.execute(
            "SELECT id FROM reads WHERE title=? AND author=?",
            ("The Left Hand of Darkness", "Ursula K. Le Guin"),
        ).fetchone()
        assert read_row is not None
        read_id = int(read_row["id"])

        list_item = con.execute(
            "SELECT candidate_id, read_id, note FROM custom_list_items WHERE id=?",
            (list_item_id,),
        ).fetchone()
        assert list_item["candidate_id"] is None
        assert list_item["read_id"] == read_id
        assert list_item["note"] == "Read before spring"

        prompt_row = con.execute(
            "SELECT candidate_id, read_id FROM reading_challenge_prompts WHERE id=?",
            (prompt_id,),
        ).fetchone()
        assert prompt_row["candidate_id"] is None
        assert prompt_row["read_id"] == read_id

        loans = {
            int(row["id"]): dict(row)
            for row in con.execute(
                "SELECT id, candidate_id, read_id, returned_at FROM book_loans"
            ).fetchall()
        }
        assert set(loans) == {active_loan_id, returned_loan_id}
        assert loans[active_loan_id]["read_id"] == read_id
        assert loans[returned_loan_id]["read_id"] == read_id


def test_goodreads_read_rss_transfers_book_links_for_metadata_free_shortlist_candidate(
    database: str,
) -> None:
    cand_id = _insert_candidate(
        title="A Wizard of Earthsea",
        author="Ursula K. Le Guin",
        status="saved",
        isbn13="9780547773742",
    )

    with transaction() as con:
        list_id = int(
            con.execute("INSERT INTO custom_lists (name) VALUES ('Fantasy Classics')").lastrowid
        )
        list_item_id = int(
            con.execute(
                "INSERT INTO custom_list_items (list_id, candidate_id, position, note) "
                "VALUES (?, ?, 1, 'Archipelago magic')",
                (list_id, cand_id),
            ).lastrowid
        )
        challenge_id = int(
            con.execute(
                "INSERT INTO reading_challenges (title, year) VALUES ('2026 Fantasy', '2026')"
            ).lastrowid
        )
        prompt_id = int(
            con.execute(
                "INSERT INTO reading_challenge_prompts "
                "(challenge_id, position, title, candidate_id) "
                "VALUES (?, 1, 'Coming-of-age fantasy', ?)",
                (challenge_id, cand_id),
            ).lastrowid
        )
        loan_id = int(
            con.execute(
                "INSERT INTO book_loans "
                "(candidate_id, direction, counterparty, loaned_at, note) "
                "VALUES (?, 'borrowed', 'West Branch Library', '2026-02-15', 'Hardcover')",
                (cand_id,),
            ).lastrowid
        )

    rss_content = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>Goodreads Read Shelf</title>
    <item>
      <title>A Wizard of Earthsea</title>
      <author_name>Ursula K. Le Guin</author_name>
      <isbn13>9780547773742</isbn13>
      <user_rating>5</user_rating>
      <user_read_at>Tue, 10 Mar 2026 00:00:00 +0000</user_read_at>
    </item>
  </channel>
</rss>
"""

    imported = _apply_goodreads_read_rss(rss_content)
    assert imported == 1

    with connect() as con:
        cand_row = con.execute(
            "SELECT status FROM candidates WHERE id=?",
            (cand_id,),
        ).fetchone()
        assert cand_row["status"] == "read"

        read_row = con.execute(
            "SELECT id FROM reads WHERE title=? AND author=?",
            ("A Wizard of Earthsea", "Ursula K. Le Guin"),
        ).fetchone()
        assert read_row is not None
        read_id = int(read_row["id"])

        list_item = con.execute(
            "SELECT candidate_id, read_id, note FROM custom_list_items WHERE id=?",
            (list_item_id,),
        ).fetchone()
        assert list_item["candidate_id"] is None
        assert list_item["read_id"] == read_id
        assert list_item["note"] == "Archipelago magic"

        prompt_row = con.execute(
            "SELECT candidate_id, read_id FROM reading_challenge_prompts WHERE id=?",
            (prompt_id,),
        ).fetchone()
        assert prompt_row["candidate_id"] is None
        assert prompt_row["read_id"] == read_id

        loan_row = con.execute(
            "SELECT candidate_id, read_id FROM book_loans WHERE id=?",
            (loan_id,),
        ).fetchone()
        assert loan_row["read_id"] == read_id


def test_import_csv_skips_loan_conflict_transfer_without_aborting_batch(
    database: str,
) -> None:
    conflict_read_id = _insert_read(
        title="Dune",
        author="Frank Herbert",
        rating=5.0,
        isbn="9780441172719",
    )
    conflict_cand_id = _insert_candidate(
        title="Dune",
        author="Frank Herbert",
        status="saved",
        isbn13="9780441172719",
    )
    ok_cand_id = _insert_candidate(
        title="Piranesi",
        author="Susanna Clarke",
        status="saved",
        isbn13="9781635575637",
    )

    with transaction() as con:
        list_id = int(
            con.execute("INSERT INTO custom_lists (name) VALUES ('Batch List')").lastrowid
        )
        conflict_list_item_id = int(
            con.execute(
                "INSERT INTO custom_list_items (list_id, candidate_id, position, note) "
                "VALUES (?, ?, 1, 'Dune shortlist note')",
                (list_id, conflict_cand_id),
            ).lastrowid
        )
        ok_list_item_id = int(
            con.execute(
                "INSERT INTO custom_list_items (list_id, candidate_id, position, note) "
                "VALUES (?, ?, 2, 'Piranesi shortlist note')",
                (list_id, ok_cand_id),
            ).lastrowid
        )
        challenge_id = int(
            con.execute(
                "INSERT INTO reading_challenges (title, year) VALUES ('2026 Mix', '2026')"
            ).lastrowid
        )
        conflict_prompt_id = int(
            con.execute(
                "INSERT INTO reading_challenge_prompts "
                "(challenge_id, position, title, candidate_id) "
                "VALUES (?, 1, 'Desert planet', ?)",
                (challenge_id, conflict_cand_id),
            ).lastrowid
        )
        ok_prompt_id = int(
            con.execute(
                "INSERT INTO reading_challenge_prompts "
                "(challenge_id, position, title, candidate_id) "
                "VALUES (?, 2, 'Strange house', ?)",
                (challenge_id, ok_cand_id),
            ).lastrowid
        )
        read_loan_id = int(
            con.execute(
                "INSERT INTO book_loans "
                "(read_id, direction, counterparty, loaned_at) "
                "VALUES (?, 'lent', 'Sam', '2026-02-01')",
                (conflict_read_id,),
            ).lastrowid
        )
        cand_loan_id = int(
            con.execute(
                "INSERT INTO book_loans "
                "(candidate_id, direction, counterparty, loaned_at) "
                "VALUES (?, 'borrowed', 'City Library', '2026-02-10')",
                (conflict_cand_id,),
            ).lastrowid
        )
        ok_loan_id = int(
            con.execute(
                "INSERT INTO book_loans "
                "(candidate_id, direction, counterparty, loaned_at) "
                "VALUES (?, 'borrowed', 'Neighborhood Library', '2026-02-12')",
                (ok_cand_id,),
            ).lastrowid
        )

    csv_content = (
        "Title,Author,ISBN13,My Rating,Date Read,Exclusive Shelf\n"
        "Dune,Frank Herbert,9780441172719,5,2026/03/01,read\n"
        "Piranesi,Susanna Clarke,9781635575637,5,2026/03/05,read\n"
    ).encode("utf-8")

    result = import_csv(csv_content)
    assert result["imported"] == 2

    with connect() as con:
        # Both candidates transitioned to read, and batch completed
        statuses = {
            int(row["id"]): row["status"]
            for row in con.execute("SELECT id, status FROM candidates").fetchall()
        }
        assert statuses == {conflict_cand_id: "read", ok_cand_id: "read"}

        # Conflicting candidate had zero partial link mutations
        read_loan = con.execute(
            "SELECT candidate_id, read_id FROM book_loans WHERE id=?",
            (read_loan_id,),
        ).fetchone()
        assert read_loan["read_id"] == conflict_read_id
        assert read_loan["candidate_id"] is None

        cand_loan = con.execute(
            "SELECT candidate_id, read_id FROM book_loans WHERE id=?",
            (cand_loan_id,),
        ).fetchone()
        assert cand_loan["candidate_id"] == conflict_cand_id
        assert cand_loan["read_id"] is None

        conflict_li = con.execute(
            "SELECT candidate_id, read_id FROM custom_list_items WHERE id=?",
            (conflict_list_item_id,),
        ).fetchone()
        assert conflict_li["candidate_id"] == conflict_cand_id
        assert conflict_li["read_id"] is None

        conflict_pr = con.execute(
            "SELECT candidate_id, read_id FROM reading_challenge_prompts WHERE id=?",
            (conflict_prompt_id,),
        ).fetchone()
        assert conflict_pr["candidate_id"] == conflict_cand_id
        assert conflict_pr["read_id"] is None

        # Non-conflicting book transferred all links to its newly imported read
        ok_read_id = int(
            con.execute(
                "SELECT id FROM reads WHERE title='Piranesi' AND author='Susanna Clarke'"
            ).fetchone()["id"]
        )
        ok_li = con.execute(
            "SELECT candidate_id, read_id, note FROM custom_list_items WHERE id=?",
            (ok_list_item_id,),
        ).fetchone()
        assert ok_li["candidate_id"] is None
        assert ok_li["read_id"] == ok_read_id
        assert ok_li["note"] == "Piranesi shortlist note"

        ok_pr = con.execute(
            "SELECT candidate_id, read_id FROM reading_challenge_prompts WHERE id=?",
            (ok_prompt_id,),
        ).fetchone()
        assert ok_pr["candidate_id"] is None
        assert ok_pr["read_id"] == ok_read_id

        ok_loan = con.execute(
            "SELECT read_id FROM book_loans WHERE id=?",
            (ok_loan_id,),
        ).fetchone()
        assert ok_loan["read_id"] == ok_read_id


def test_import_csv_skips_list_note_conflict_transfer_without_aborting_batch(
    database: str,
) -> None:
    conflict_read_id = _insert_read(
        title="Hyperion",
        author="Dan Simmons",
        rating=4.5,
        isbn="9780553283686",
    )
    conflict_cand_id = _insert_candidate(
        title="Hyperion",
        author="Dan Simmons",
        status="saved",
        isbn13="9780553283686",
    )
    ok_cand_id = _insert_candidate(
        title="Kindred",
        author="Octavia E. Butler",
        status="saved",
        isbn13="9780807083697",
    )

    long_cand_note = "C" * 300
    long_read_note = "R" * 300
    assert (
        len(f"{long_read_note}{CUSTOM_LIST_NOTE_MERGE_SEPARATOR}{long_cand_note}")
        > MAX_CUSTOM_LIST_ITEM_NOTE_LENGTH
    )

    with transaction() as con:
        list_id = int(
            con.execute("INSERT INTO custom_lists (name) VALUES ('Long Notes')").lastrowid
        )
        conflict_read_li_id = int(
            con.execute(
                "INSERT INTO custom_list_items (list_id, read_id, position, note) "
                "VALUES (?, ?, 1, ?)",
                (list_id, conflict_read_id, long_read_note),
            ).lastrowid
        )
        conflict_cand_li_id = int(
            con.execute(
                "INSERT INTO custom_list_items (list_id, candidate_id, position, note) "
                "VALUES (?, ?, 2, ?)",
                (list_id, conflict_cand_id, long_cand_note),
            ).lastrowid
        )
        ok_li_id = int(
            con.execute(
                "INSERT INTO custom_list_items (list_id, candidate_id, position, note) "
                "VALUES (?, ?, 3, 'Must-read classic')",
                (list_id, ok_cand_id),
            ).lastrowid
        )
        challenge_id = int(
            con.execute(
                "INSERT INTO reading_challenges (title, year) VALUES ('2026 Shelf', '2026')"
            ).lastrowid
        )
        conflict_prompt_id = int(
            con.execute(
                "INSERT INTO reading_challenge_prompts "
                "(challenge_id, position, title, candidate_id) "
                "VALUES (?, 1, 'Space opera', ?)",
                (challenge_id, conflict_cand_id),
            ).lastrowid
        )
        ok_prompt_id = int(
            con.execute(
                "INSERT INTO reading_challenge_prompts "
                "(challenge_id, position, title, candidate_id) "
                "VALUES (?, 2, 'Time travel', ?)",
                (challenge_id, ok_cand_id),
            ).lastrowid
        )
        conflict_loan_id = int(
            con.execute(
                "INSERT INTO book_loans "
                "(candidate_id, direction, counterparty, loaned_at) "
                "VALUES (?, 'borrowed', 'Alex', '2026-02-01')",
                (conflict_cand_id,),
            ).lastrowid
        )
        ok_loan_id = int(
            con.execute(
                "INSERT INTO book_loans "
                "(candidate_id, direction, counterparty, loaned_at) "
                "VALUES (?, 'lent', 'Taylor', '2026-02-02')",
                (ok_cand_id,),
            ).lastrowid
        )

    csv_content = (
        "Title,Author,ISBN13,My Rating,Date Read,Exclusive Shelf\n"
        "Hyperion,Dan Simmons,9780553283686,5,2026/03/02,read\n"
        "Kindred,Octavia E. Butler,9780807083697,5,2026/03/06,read\n"
    ).encode("utf-8")

    result = import_csv(csv_content)
    assert result["imported"] == 2

    with connect() as con:
        # Conflicting candidate preserved both list items, prompt, and loan untouched
        read_li = con.execute(
            "SELECT candidate_id, read_id, note FROM custom_list_items WHERE id=?",
            (conflict_read_li_id,),
        ).fetchone()
        assert read_li["read_id"] == conflict_read_id
        assert read_li["candidate_id"] is None
        assert read_li["note"] == long_read_note

        cand_li = con.execute(
            "SELECT candidate_id, read_id, note FROM custom_list_items WHERE id=?",
            (conflict_cand_li_id,),
        ).fetchone()
        assert cand_li["candidate_id"] == conflict_cand_id
        assert cand_li["read_id"] is None
        assert cand_li["note"] == long_cand_note

        conflict_pr = con.execute(
            "SELECT candidate_id, read_id FROM reading_challenge_prompts WHERE id=?",
            (conflict_prompt_id,),
        ).fetchone()
        assert conflict_pr["candidate_id"] == conflict_cand_id
        assert conflict_pr["read_id"] is None

        conflict_loan = con.execute(
            "SELECT candidate_id, read_id FROM book_loans WHERE id=?",
            (conflict_loan_id,),
        ).fetchone()
        assert conflict_loan["candidate_id"] == conflict_cand_id
        assert conflict_loan["read_id"] is None

        # Non-conflicting book transferred all links to its newly imported read
        ok_read_id = int(
            con.execute(
                "SELECT id FROM reads WHERE title='Kindred' AND author='Octavia E. Butler'"
            ).fetchone()["id"]
        )
        ok_li = con.execute(
            "SELECT candidate_id, read_id, note FROM custom_list_items WHERE id=?",
            (ok_li_id,),
        ).fetchone()
        assert ok_li["candidate_id"] is None
        assert ok_li["read_id"] == ok_read_id
        assert ok_li["note"] == "Must-read classic"

        ok_pr = con.execute(
            "SELECT candidate_id, read_id FROM reading_challenge_prompts WHERE id=?",
            (ok_prompt_id,),
        ).fetchone()
        assert ok_pr["candidate_id"] is None
        assert ok_pr["read_id"] == ok_read_id

        ok_loan = con.execute(
            "SELECT read_id FROM book_loans WHERE id=?",
            (ok_loan_id,),
        ).fetchone()
        assert ok_loan["read_id"] == ok_read_id


def test_transfer_book_links_preserves_and_deduplicates_book_relationships(
    database: str,
) -> None:
    cand_id = _insert_candidate(title="The Golden Compass", author="Philip Pullman", status="saved")
    read_id = _insert_read(title="The Golden Compass", author="Philip Pullman", rating=5.0)
    omnibus_read_id = _insert_read(title="His Dark Materials Omnibus", author="Philip Pullman", rating=5.0)
    companion_cand_id = _insert_candidate(title="Lyra's Oxford", author="Philip Pullman", status="saved")

    with transaction() as con:
        # Incoming link to candidate: omnibus_read -> cand (contains)
        con.execute(
            "INSERT INTO book_relationships "
            "(source_read_id, target_candidate_id, relationship_type, note) "
            "VALUES (?, ?, 'contains', 'Vol 1')",
            (omnibus_read_id, cand_id),
        )
        # Outgoing link from candidate: cand -> companion_cand (companion)
        con.execute(
            "INSERT INTO book_relationships "
            "(source_candidate_id, target_candidate_id, relationship_type, note) "
            "VALUES (?, ?, 'companion', 'Short story collection')",
            (cand_id, companion_cand_id),
        )
        # Edge that becomes a self-link when cand transfers to read_id
        con.execute(
            "INSERT INTO book_relationships "
            "(source_candidate_id, target_read_id, relationship_type, note) "
            "VALUES (?, ?, 'references', 'Self link after transfer')",
            (cand_id, read_id),
        )
        # Colliding edge already on read_id: omnibus_read -> read_id (contains)
        con.execute(
            "INSERT INTO book_relationships "
            "(source_read_id, target_read_id, relationship_type, note) "
            "VALUES (?, ?, 'contains', '')",
            (omnibus_read_id, read_id),
        )

        summary = transfer_book_links_in_connection(
            con,
            source_kind="candidate",
            source_id=cand_id,
            target_kind="read",
            target_id=read_id,
        )
        assert summary["book_relationships"] == 1

    with connect() as con:
        rows = con.execute(
            "SELECT source_candidate_id, source_read_id, target_candidate_id, "
            "target_read_id, relationship_type, note "
            "FROM book_relationships ORDER BY id ASC"
        ).fetchall()
        assert len(rows) == 2
        by_type = {str(r["relationship_type"]): dict(r) for r in rows}
        # Surviving contains edge kept omnibus_read -> read_id and preserved note from transferred duplicate
        assert by_type["contains"]["source_read_id"] == omnibus_read_id
        assert by_type["contains"]["target_read_id"] == read_id
        assert by_type["contains"]["note"] == "Vol 1"
        # Outgoing companion edge moved from cand_id to read_id
        assert by_type["companion"]["source_candidate_id"] is None
        assert by_type["companion"]["source_read_id"] == read_id
        assert by_type["companion"]["target_candidate_id"] == companion_cand_id

    # Now transfer back from read_id -> cand_id (return to shortlist)
    with transaction() as con:
        back_summary = transfer_book_links_in_connection(
            con,
            source_kind="read",
            source_id=read_id,
            target_kind="candidate",
            target_id=cand_id,
        )
        assert back_summary["book_relationships"] == 2

    with connect() as con:
        rows_after = con.execute(
            "SELECT source_candidate_id, source_read_id, target_candidate_id, "
            "target_read_id, relationship_type "
            "FROM book_relationships ORDER BY id ASC"
        ).fetchall()
        assert len(rows_after) == 2
        by_type_after = {str(r["relationship_type"]): dict(r) for r in rows_after}
        assert by_type_after["contains"]["source_read_id"] == omnibus_read_id
        assert by_type_after["contains"]["target_candidate_id"] == cand_id
        assert by_type_after["companion"]["source_candidate_id"] == cand_id
        assert by_type_after["companion"]["target_candidate_id"] == companion_cand_id


def _insert_discover_candidate(
    *,
    title: str,
    author: str,
    status: str = "recommended",
    isbn13: str = "",
    normalized_key: str | None = None,
    score: float = 85.0,
) -> int:
    with transaction() as con:
        existing_source = con.execute(
            "SELECT id FROM sources WHERE url='https://discover-links.example.test/feed.xml'"
        ).fetchone()
        if existing_source is not None:
            source_id = int(existing_source["id"])
        else:
            source_id = int(
                con.execute(
                    "INSERT INTO sources(name, url, kind, enabled, is_default) "
                    "VALUES('Discover Links Feed', 'https://discover-links.example.test/feed.xml', 'rss', 1, 0)"
                ).lastrowid
            )
        slug = (normalized_key or f"{title.lower()}::{author.lower()}").replace(" ", "-")
        cand_id = int(
            con.execute(
                "INSERT INTO candidates "
                "(title, author, description, genres, source_url, source_id, status, isbn13, normalized_key, score) "
                "VALUES (?, ?, 'Award-winning speculative novel.', '[\"Science fiction\"]', ?, ?, ?, ?, ?, ?)",
                (
                    title,
                    author,
                    f"https://discover-links.example.test/{slug}",
                    source_id,
                    status,
                    isbn13,
                    normalized_key or f"{title.lower()}::{author.lower()}",
                    score,
                ),
            ).lastrowid
        )
        con.execute(
            "INSERT OR REPLACE INTO candidate_quality "
            "(candidate_id, quality_status, quality_score, flags_json) "
            "VALUES (?, 'accepted', 0.95, '[]')",
            (cand_id,),
        )
        return cand_id


def test_round_trip_mark_read_and_remove_read_to_discover_preserves_discover_links_and_filters(
    database: str,
) -> None:
    headers = authenticated_headers()
    cand_id = _insert_discover_candidate(
        title="A Memory Called Empire",
        author="Arkady Martine",
        status="recommended",
        isbn13="9781250186430",
    )
    companion_cand_id = _insert_discover_candidate(
        title="A Desolation Called Peace",
        author="Arkady Martine",
        status="recommended",
        isbn13="9781250186461",
    )
    omnibus_read_id = _insert_read(
        title="Teixcalaan Collected",
        author="Arkady Martine",
        rating=5.0,
    )

    with TestClient(app) as client:
        # 1. Custom list item on the Discover candidate
        lst = client.post(
            "/api/lists",
            headers=headers,
            json={"name": "Hugo Queue"},
        ).json()
        client.post(
            f"/api/lists/{lst['id']}/items",
            headers=headers,
            json={"candidate_id": cand_id, "note": "Space opera diplomacy"},
        )

        # 2. Book awards, relationships, and returned loan on the Discover candidate
        with transaction() as con:
            award_id = int(
                con.execute(
                    "INSERT INTO book_awards "
                    "(candidate_id, award_name, award_year, honor_level, category) "
                    "VALUES (?, 'Hugo Award', 2020, 'winner', 'Best Novel')",
                    (cand_id,),
                ).lastrowid
            )
            con.execute(
                "INSERT INTO book_relationships "
                "(source_read_id, target_candidate_id, relationship_type, note) "
                "VALUES (?, ?, 'contains', 'Book 1')",
                (omnibus_read_id, cand_id),
            )
            con.execute(
                "INSERT INTO book_relationships "
                "(source_candidate_id, target_candidate_id, relationship_type, note) "
                "VALUES (?, ?, 'companion', 'Direct companion')",
                (cand_id, companion_cand_id),
            )
            returned_loan_id = int(
                con.execute(
                    "INSERT INTO book_loans "
                    "(candidate_id, direction, counterparty, loaned_at, returned_at, note) "
                    "VALUES (?, 'borrowed', 'Central Library', '2026-01-05', '2026-01-20', 'Prior checkout')",
                    (cand_id,),
                ).lastrowid
            )

        # 3. Active library hold on the Discover candidate
        hold_res = client.put(
            f"/api/recommendations/{cand_id}/loan",
            headers=headers,
            json={
                "direction": "hold",
                "counterparty": "City Public Library",
                "loaned_at": "2026-02-15",
                "note": "Ebook hold #3",
            },
        )
        assert hold_res.status_code == 200, hold_res.text
        active_hold_id = hold_res.json()["active_loan"]["id"]

        # 4. Forward: Mark Discover candidate as read
        mark_res = client.post(
            f"/api/recommendations/{cand_id}/read",
            headers=headers,
            json={"rating": 5.0, "read_at": "2026-03-01"},
        )
        assert mark_res.status_code == 200, mark_res.text
        read_id = mark_res.json()["read_id"]

        # Add a read-side-only returned loan and complete a reading challenge prompt on the read
        with transaction() as con:
            read_only_returned_loan_id = int(
                con.execute(
                    "INSERT INTO book_loans "
                    "(read_id, direction, counterparty, loaned_at, returned_at, note) "
                    "VALUES (?, 'lent', 'Taylor', '2026-03-02', '2026-03-06', 'Lent hardcover')",
                    (read_id,),
                ).lastrowid
            )
        challenge = client.post(
            "/api/challenges",
            headers=headers,
            json={"title": "2026 Sci-Fi", "year": "2026", "prompts": ["Hugo winner"]},
        ).json()["challenge"]
        prompt_id = challenge["prompts"][0]["id"]
        assign_res = client.patch(
            f"/api/challenges/{challenge['id']}/prompts/{prompt_id}",
            headers=headers,
            json={"read_id": read_id},
        )
        assert assign_res.status_code == 200

        # 5. Reverse: Delete read with default target_status="discover"
        remove_res = client.delete(
            f"/api/reading-history/{read_id}",
            headers=headers,
        )
        assert remove_res.status_code == 200, remove_res.text
        assert remove_res.json()["target_status"] == "discover"
        assert any(
            item["id"] == cand_id and item["status"] == "recommended"
            for item in remove_res.json()["restored_candidates"]
        )

        # Discover filters for award and on_hold_only return the restored book immediately
        filtered_res = client.get(
            "/api/recommendations?award=Hugo&on_hold_only=true",
            headers=headers,
        )
        assert filtered_res.status_code == 200, filtered_res.text
        filtered_ids = [item["id"] for item in filtered_res.json()]
        assert cand_id in filtered_ids
        restored_item = next(item for item in filtered_res.json() if item["id"] == cand_id)
        assert restored_item["active_loan"] is not None
        assert restored_item["active_loan"]["id"] == active_hold_id
        assert restored_item["active_loan"]["direction"] == "hold"
        assert restored_item["active_loan"]["candidate_id"] == cand_id
        assert restored_item["active_loan"]["read_id"] is None

        # Custom list item preserved on cand_id
        list_after = client.get(f"/api/lists/{lst['id']}", headers=headers).json()
        assert len(list_after["items"]) == 1
        assert list_after["items"][0]["candidate_id"] == cand_id
        assert list_after["items"][0]["read_id"] is None
        assert list_after["items"][0]["note"] == "Space opera diplomacy"

        # Reading challenge prompt reverted cleanly to open with candidate_id=None
        challenges_after = client.get("/api/challenges", headers=headers).json()["challenges"]
        prompt_after = challenges_after[0]["prompts"][0]
        assert prompt_after["status"] == "open"
        assert prompt_after["completed"] is False
        assert prompt_after["candidate_id"] is None
        assert prompt_after["read_id"] is None

        # Verify DB state for awards, relationships, and all 3 loans (active hold + returned)
        with connect() as con:
            award_row = con.execute(
                "SELECT id, candidate_id, read_id, award_name FROM book_awards WHERE id=?",
                (award_id,),
            ).fetchone()
            assert award_row is not None
            assert award_row["candidate_id"] == cand_id
            assert award_row["read_id"] is None
            assert award_row["award_name"] == "Hugo Award"

            rel_rows = con.execute(
                "SELECT source_candidate_id, source_read_id, target_candidate_id, "
                "target_read_id, relationship_type FROM book_relationships ORDER BY id ASC"
            ).fetchall()
            assert len(rel_rows) == 2
            by_type = {str(r["relationship_type"]): dict(r) for r in rel_rows}
            assert by_type["contains"]["source_read_id"] == omnibus_read_id
            assert by_type["contains"]["target_candidate_id"] == cand_id
            assert by_type["contains"]["target_read_id"] is None
            assert by_type["companion"]["source_candidate_id"] == cand_id
            assert by_type["companion"]["source_read_id"] is None
            assert by_type["companion"]["target_candidate_id"] == companion_cand_id

            loans = {
                int(row["id"]): dict(row)
                for row in con.execute(
                    "SELECT id, candidate_id, read_id, direction, returned_at FROM book_loans"
                ).fetchall()
            }
            assert set(loans) == {active_hold_id, returned_loan_id, read_only_returned_loan_id}
            for loan_row in loans.values():
                assert loan_row["candidate_id"] == cand_id
                assert loan_row["read_id"] is None


def test_remove_read_to_discover_rejects_list_note_overflow_with_409_and_discover_wording(
    database: str,
) -> None:
    headers = authenticated_headers()
    cand_id = _insert_discover_candidate(
        title="Hyperion",
        author="Dan Simmons",
        status="read",
    )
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
        with transaction() as con:
            award_id = int(
                con.execute(
                    "INSERT INTO book_awards (read_id, award_name, award_year, honor_level) "
                    "VALUES (?, 'Hugo Award', 1990, 'winner')",
                    (read_id,),
                ).lastrowid
            )
        loan_res = client.put(
            f"/api/reading-history/{read_id}/loan",
            headers=headers,
            json={"direction": "lent", "counterparty": "Alex", "loaned_at": "2026-03-01"},
        )
        assert loan_res.status_code == 200
        loan_id = loan_res.json()["active_loan"]["id"]

        res = client.delete(f"/api/reading-history/{read_id}", headers=headers)
        assert res.status_code == 409, res.text
        detail = res.json()["detail"]
        assert "restore to Discover" in detail
        assert "Discover and reading history notes" in detail
        assert "shortlist" not in detail.lower()
        assert "Long Notes" in detail

        with connect() as con:
            assert con.execute("SELECT id FROM reads WHERE id=?", (read_id,)).fetchone() is not None
            assert (
                con.execute("SELECT status FROM candidates WHERE id=?", (cand_id,)).fetchone()["status"]
                == "read"
            )
            award_row = con.execute(
                "SELECT candidate_id, read_id FROM book_awards WHERE id=?", (award_id,)
            ).fetchone()
            assert award_row["read_id"] == read_id and award_row["candidate_id"] is None
            loan_row = con.execute(
                "SELECT candidate_id, read_id FROM book_loans WHERE id=?", (loan_id,)
            ).fetchone()
            assert loan_row["read_id"] == read_id and loan_row["candidate_id"] is None


def test_remove_read_to_discover_rejects_dual_active_loan_conflict_with_409_and_discover_wording(
    database: str,
) -> None:
    headers = authenticated_headers()
    cand_id = _insert_discover_candidate(
        title="Dune",
        author="Frank Herbert",
        status="read",
    )
    read_id = _insert_read(title="Dune", author="Frank Herbert", rating=5.0)

    with TestClient(app) as client:
        lst = client.post("/api/lists", headers=headers, json={"name": "Desert Books"}).json()
        client.post(
            f"/api/lists/{lst['id']}/items",
            headers=headers,
            json={"read_id": read_id, "note": "Read list item"},
        )
        with transaction() as con:
            cand_loan_id = int(
                con.execute(
                    "INSERT INTO book_loans (candidate_id, direction, counterparty, loaned_at) "
                    "VALUES (?, 'hold', 'City Library', '2026-02-01')",
                    (cand_id,),
                ).lastrowid
            )
            award_id = int(
                con.execute(
                    "INSERT INTO book_awards (read_id, award_name, award_year, honor_level) "
                    "VALUES (?, 'Hugo Award', 1966, 'winner')",
                    (read_id,),
                ).lastrowid
            )
        read_loan = client.put(
            f"/api/reading-history/{read_id}/loan",
            headers=headers,
            json={"direction": "lent", "counterparty": "Sam", "loaned_at": "2026-02-15"},
        ).json()["active_loan"]

        res = client.delete(f"/api/reading-history/{read_id}", headers=headers)
        assert res.status_code == 409, res.text
        detail = res.json()["detail"]
        assert "restore to Discover" in detail
        assert "the matching Discover book" in detail
        assert "shortlist" not in detail.lower()
        assert "Sam" in detail
        assert "City Library" in detail

        with connect() as con:
            assert con.execute("SELECT id FROM reads WHERE id=?", (read_id,)).fetchone() is not None
            assert (
                con.execute("SELECT status FROM candidates WHERE id=?", (cand_id,)).fetchone()["status"]
                == "read"
            )
            assert (
                con.execute(
                    "SELECT read_id, candidate_id FROM book_loans WHERE id=?",
                    (read_loan["id"],),
                ).fetchone()["read_id"]
                == read_id
            )
            assert (
                con.execute(
                    "SELECT read_id, candidate_id FROM book_loans WHERE id=?",
                    (cand_loan_id,),
                ).fetchone()["candidate_id"]
                == cand_id
            )
            li = con.execute(
                "SELECT read_id, candidate_id FROM custom_list_items WHERE list_id=?",
                (lst["id"],),
            ).fetchone()
            assert li["read_id"] == read_id and li["candidate_id"] is None
            award_row = con.execute(
                "SELECT read_id, candidate_id FROM book_awards WHERE id=?",
                (award_id,),
            ).fetchone()
            assert award_row["read_id"] == read_id and award_row["candidate_id"] is None


def test_remove_read_to_discover_cleans_up_when_no_candidate_restored_or_still_suppressed(
    database: str,
) -> None:
    headers = authenticated_headers()

    with TestClient(app) as client:
        # Case A: Manual read with no matching candidate (unmatched_candidates is empty)
        orphan_read_id = _insert_read(title="Standalone Book", author="Solo Author", rating=4.0)
        lst = client.post("/api/lists", headers=headers, json={"name": "Orphan List"}).json()
        client.post(
            f"/api/lists/{lst['id']}/items",
            headers=headers,
            json={"read_id": orphan_read_id, "note": "Orphan note"},
        )
        client.put(
            f"/api/reading-history/{orphan_read_id}/loan",
            headers=headers,
            json={"direction": "lent", "counterparty": "Morgan", "loaned_at": "2026-03-01"},
        )
        with transaction() as con:
            con.execute(
                "INSERT INTO book_awards (read_id, award_name, award_year, honor_level) "
                "VALUES (?, 'Nebula Award', 2025, 'winner')",
                (orphan_read_id,),
            )

        res_a = client.delete(f"/api/reading-history/{orphan_read_id}", headers=headers)
        assert res_a.status_code == 200, res_a.text
        assert res_a.json()["restored_candidates"] == []

        assert client.get(f"/api/lists/{lst['id']}", headers=headers).json()["items"] == []
        with connect() as con:
            assert con.execute("SELECT COUNT(*) FROM book_loans").fetchone()[0] == 0
            assert con.execute("SELECT COUNT(*) FROM book_awards").fetchone()[0] == 0

        # Case B: Duplicate read exists -> still_suppressed_by_other_read is true, no transfer runs
        cand_id = _insert_discover_candidate(
            title="Left Hand Duplicate",
            author="Ursula K. Le Guin",
            status="read",
            isbn13="9780441478125",
        )
        read_1 = _insert_read(
            title="Left Hand Duplicate",
            author="Ursula K. Le Guin",
            rating=5.0,
            isbn="9780441478125",
        )
        read_2 = _insert_read(
            title="Left Hand Duplicate (Anniversary Edition)",
            author="Ursula K. Le Guin",
            rating=4.0,
            isbn="9780441478125",
        )
        client.post(
            f"/api/lists/{lst['id']}/items",
            headers=headers,
            json={"read_id": read_1, "note": "First read note"},
        )
        client.put(
            f"/api/reading-history/{read_1}/loan",
            headers=headers,
            json={"direction": "lent", "counterparty": "Pat", "loaned_at": "2026-03-02"},
        )
        with transaction() as con:
            con.execute(
                "INSERT INTO book_awards (read_id, award_name, award_year, honor_level) "
                "VALUES (?, 'Hugo Award', 1970, 'winner')",
                (read_1,),
            )

        res_b = client.delete(f"/api/reading-history/{read_1}", headers=headers)
        assert res_b.status_code == 200, res_b.text
        assert res_b.json()["still_suppressed_by_other_read"] is True
        assert res_b.json()["restored_candidates"] == []

        with connect() as con:
            assert (
                con.execute("SELECT status FROM candidates WHERE id=?", (cand_id,)).fetchone()["status"]
                == "read"
            )
            assert con.execute("SELECT id FROM reads WHERE id=?", (read_2,)).fetchone() is not None
            assert (
                con.execute(
                    "SELECT COUNT(*) FROM custom_list_items WHERE candidate_id=?",
                    (cand_id,),
                ).fetchone()[0]
                == 0
            )
            assert (
                con.execute(
                    "SELECT COUNT(*) FROM book_loans WHERE candidate_id=?",
                    (cand_id,),
                ).fetchone()[0]
                == 0
            )
            assert (
                con.execute(
                    "SELECT COUNT(*) FROM book_awards WHERE candidate_id=?",
                    (cand_id,),
                ).fetchone()[0]
                == 0
            )


def test_remove_read_to_discover_prefers_deleted_linked_candidate_id(database: str) -> None:
    headers = authenticated_headers()
    # Two matching candidates for the same work; mark the second one (higher id) as read
    first_cand_id = _insert_discover_candidate(
        title="The Fifth Season",
        author="N. K. Jemisin",
        status="recommended",
        isbn13="9780316229296",
        normalized_key="the fifth season::n k jemisin::edition-1",
    )
    linked_cand_id = _insert_discover_candidate(
        title="The Fifth Season",
        author="N. K. Jemisin",
        status="recommended",
        isbn13="9780316229296",
        normalized_key="the fifth season::n k jemisin::edition-2",
    )
    assert linked_cand_id > first_cand_id

    with TestClient(app) as client:
        with transaction() as con:
            award_id = int(
                con.execute(
                    "INSERT INTO book_awards (candidate_id, award_name, award_year, honor_level) "
                    "VALUES (?, 'Hugo Award', 2016, 'winner')",
                    (linked_cand_id,),
                ).lastrowid
            )
        mark_res = client.post(
            f"/api/recommendations/{linked_cand_id}/read",
            headers=headers,
            json={"rating": 5.0},
        )
        assert mark_res.status_code == 200, mark_res.text
        read_id = mark_res.json()["read_id"]

        # Ensure first_cand_id is also in status='read' so unmatched_candidates has both
        with transaction() as con:
            con.execute("UPDATE candidates SET status='read' WHERE id=?", (first_cand_id,))

        del_res = client.delete(f"/api/reading-history/{read_id}", headers=headers)
        assert del_res.status_code == 200, del_res.text

        with connect() as con:
            award_row = con.execute(
                "SELECT candidate_id, read_id FROM book_awards WHERE id=?",
                (award_id,),
            ).fetchone()
            assert award_row is not None
            assert award_row["candidate_id"] == linked_cand_id
            assert award_row["read_id"] is None


def test_transfer_book_links_discover_scope_skips_prompts_and_validates_scope(
    database: str,
) -> None:
    cand_id = _insert_candidate(title="Binti", author="Nnedi Okorafor", status="recommended")
    read_id = _insert_read(title="Binti", author="Nnedi Okorafor", rating=4.5)

    with transaction() as con:
        with pytest.raises(ValueError, match="target_scope"):
            transfer_book_links_in_connection(
                con,
                source_kind="read",
                source_id=read_id,
                target_kind="candidate",
                target_id=cand_id,
                target_scope="invalid",  # type: ignore[arg-type]
            )

        challenge_id = int(
            con.execute(
                "INSERT INTO reading_challenges (title, year) VALUES ('2026 Novellas', '2026')"
            ).lastrowid
        )
        prompt_id = int(
            con.execute(
                "INSERT INTO reading_challenge_prompts (challenge_id, position, title, read_id) "
                "VALUES (?, 1, 'Sci-fi novella', ?)",
                (challenge_id, read_id),
            ).lastrowid
        )
        award_id = int(
            con.execute(
                "INSERT INTO book_awards (read_id, award_name, award_year, honor_level) "
                "VALUES (?, 'Hugo Award', 2016, 'winner')",
                (read_id,),
            ).lastrowid
        )

        summary = transfer_book_links_in_connection(
            con,
            source_kind="read",
            source_id=read_id,
            target_kind="candidate",
            target_id=cand_id,
            target_scope="discover",
        )
        assert summary["reading_challenge_prompts"] == 0
        assert summary["book_awards"] == 1

        # Prompt remains on read_id until DELETE FROM reads triggers ON DELETE SET NULL
        prompt_row = con.execute(
            "SELECT candidate_id, read_id FROM reading_challenge_prompts WHERE id=?",
            (prompt_id,),
        ).fetchone()
        assert prompt_row["candidate_id"] is None
        assert prompt_row["read_id"] == read_id

        award_row = con.execute(
            "SELECT candidate_id, read_id FROM book_awards WHERE id=?",
            (award_id,),
        ).fetchone()
        assert award_row["candidate_id"] == cand_id
        assert award_row["read_id"] is None

