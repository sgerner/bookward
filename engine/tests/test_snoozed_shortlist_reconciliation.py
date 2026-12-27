"""Regression tests for snoozed shortlist read reconciliation and Discover dedupe."""

from __future__ import annotations

from datetime import date, timedelta
import json
import sqlite3

from fastapi.testclient import TestClient
import pytest

from auth_helpers import authenticated_headers

from afterword_engine.book_copies import create_book_copy, list_book_copies
from afterword_engine.custom_lists import (
    add_custom_list_item_in_connection,
    create_custom_list_in_connection,
)
from afterword_engine.database import (
    candidate_on_shortlist_sql,
    initialize,
    row,
    transaction,
    wake_due_deferrals,
)
from afterword_engine.ingestion import (
    ExistingReadReconciler,
    transition_matching_shortlist_candidates_to_read,
)
from afterword_engine.main import app
from afterword_engine.quality import (
    reconcile_hidden_candidates,
    recover_stale_hidden_candidates,
)


def _ensure_source(con: sqlite3.Connection) -> int:
    existing = con.execute("SELECT id FROM sources WHERE enabled=1 LIMIT 1").fetchone()
    if existing is not None:
        return int(existing["id"])
    return int(
        con.execute(
            "INSERT INTO sources(name, url, kind, enabled) VALUES(?, ?, 'web', 1)",
            ("Snooze Test Feed", "https://books.example/snooze-feed"),
        ).lastrowid
    )


def _insert_candidate(
    con: sqlite3.Connection,
    *,
    title: str,
    author: str,
    status: str,
    score: float = 80.0,
    shortlist_position: int | None = None,
    defer_until: str | None = None,
    defer_reason: str | None = None,
    defer_return_status: str | None = None,
    tags: list[str] | None = None,
    owned: int = 0,
    shelf_location: str | None = None,
    isbn13: str = "",
    normalized_key: str | None = None,
    quality_status: str = "accepted",
) -> int:
    src_id = _ensure_source(con)
    key = normalized_key or f"{title.casefold()}::{author.casefold()}::{status}::{isbn13 or ''}"
    cid = int(
        con.execute(
            "INSERT INTO candidates("
            "title, author, description, source_id, status, score, normalized_key, "
            "shortlist_position, defer_until, defer_reason, defer_return_status, "
            "tags, owned, shelf_location, isbn13"
            ") VALUES(?, ?, 'A fine book.', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                title,
                author,
                src_id,
                status,
                score,
                key,
                shortlist_position,
                defer_until,
                defer_reason,
                defer_return_status,
                json.dumps(tags or []),
                owned,
                shelf_location,
                isbn13,
            ),
        ).lastrowid
    )
    con.execute(
        "INSERT OR REPLACE INTO candidate_quality(candidate_id, quality_status, quality_score, flags_json) "
        "VALUES(?, ?, 0.95, '[]')",
        (cid, quality_status),
    )
    return cid


@pytest.mark.parametrize("return_status", ["saved", "imported"])
def test_read_import_reconciles_snoozed_shortlist_and_compacts_without_collisions(
    return_status: str,
):
    initialize(seed_demo=False)
    past_due = (date.today() - timedelta(days=2)).isoformat()
    future_due = (date.today() + timedelta(days=30)).isoformat()

    with transaction() as con:
        still_snoozed_id = _insert_candidate(
            con,
            title="Winter Harbour",
            author="M. Sterling",
            status="maybe_later",
            shortlist_position=1,
            defer_until=future_due,
            defer_reason="season",
            defer_return_status="saved",
            normalized_key="winter-harbour",
        )
        matched_snoozed_id = _insert_candidate(
            con,
            title="The Glass Observatory",
            author="Clara Vance",
            status="maybe_later",
            shortlist_position=2,
            defer_until=past_due,
            defer_reason="date",
            defer_return_status=return_status,
            tags=["favorites", "astronomy"],
            owned=1,
            shelf_location="Study Shelf B",
            normalized_key="glass-observatory",
        )
        active_saved_id = _insert_candidate(
            con,
            title="Salt and Lanterns",
            author="H. Navarro",
            status="saved",
            shortlist_position=3,
            normalized_key="salt-and-lanterns",
        )
        create_book_copy(
            con,
            candidate_id=matched_snoozed_id,
            book_format="print",
            shelf_location="Study Shelf B",
            note="Signed first printing",
        )
        custom_list = create_custom_list_in_connection(con, name="Autumn Picks")
        add_custom_list_item_in_connection(
            con,
            int(custom_list["id"]),
            candidate_id=matched_snoozed_id,
            note="Read before solstice",
        )

        read_id = int(
            con.execute(
                "INSERT INTO reads(title, author, rating, read_at, source) "
                "VALUES('The Glass Observatory', 'Clara Vance', 5, '2026-01-15', 'goodreads_csv')"
            ).lastrowid
        )
        reconciler = ExistingReadReconciler(con)
        reconciler._touched_items.append(
            {
                "read_id": read_id,
                "title": "The Glass Observatory",
                "author": "Clara Vance",
            }
        )
        transitioned = reconciler.reconcile_shortlist()
        assert transitioned == [matched_snoozed_id]

        # Metadata merged into reads row
        read_row = dict(
            con.execute(
                "SELECT tags, owned, shelf_location FROM reads WHERE id=?",
                (read_id,),
            ).fetchone()
        )
        assert sorted(json.loads(read_row["tags"])) == ["astronomy", "favorites"]
        assert read_row["owned"] == 1
        assert read_row["shelf_location"] == "Study Shelf B"

        # Linked records transferred to reads row
        read_copies = list_book_copies(con, read_id=read_id)
        assert any(copy["note"] == "Signed first printing" for copy in read_copies)
        assert list_book_copies(con, candidate_id=matched_snoozed_id) == []
        list_item = con.execute(
            "SELECT candidate_id, read_id, note FROM custom_list_items WHERE list_id=?",
            (int(custom_list["id"]),),
        ).fetchone()
        assert list_item is not None
        assert list_item["candidate_id"] is None
        assert int(list_item["read_id"]) == read_id
        assert list_item["note"] == "Read before solstice"

    # Candidate status, deferral fields, and shortlist ranks are clean
    matched_after = row(
        "SELECT status, shortlist_position, defer_until, defer_reason, defer_return_status "
        "FROM candidates WHERE id=?",
        (matched_snoozed_id,),
    )
    assert matched_after == {
        "status": "read",
        "shortlist_position": None,
        "defer_until": None,
        "defer_reason": None,
        "defer_return_status": None,
    }

    still_snoozed_after = row(
        "SELECT status, shortlist_position FROM candidates WHERE id=?",
        (still_snoozed_id,),
    )
    active_saved_after = row(
        "SELECT status, shortlist_position FROM candidates WHERE id=?",
        (active_saved_id,),
    )
    assert still_snoozed_after == {"status": "maybe_later", "shortlist_position": 1}
    assert active_saved_after == {"status": "saved", "shortlist_position": 2}

    # No ghost wake from wake_due_deferrals even though defer_until was past due
    assert wake_due_deferrals() == 0
    assert row("SELECT status FROM candidates WHERE id=?", (matched_snoozed_id,)) == {
        "status": "read"
    }


def test_mark_recommendation_read_transitions_snoozed_shortlist_sibling():
    initialize(seed_demo=False)
    past_due = (date.today() - timedelta(days=1)).isoformat()
    future_due = (date.today() + timedelta(days=45)).isoformat()

    with transaction() as con:
        primary_id = _insert_candidate(
            con,
            title="The Amber Cartographer",
            author="Nadia Lin",
            status="recommended",
            isbn13="9780306406157",
            normalized_key="amber-cartographer-primary",
        )
        still_snoozed_id = _insert_candidate(
            con,
            title="Quiet Archipelago",
            author="D. Solis",
            status="maybe_later",
            shortlist_position=1,
            defer_until=future_due,
            defer_reason="date",
            defer_return_status="saved",
            normalized_key="quiet-archipelago",
        )
        snoozed_sibling_id = _insert_candidate(
            con,
            title="The Amber Cartographer",
            author="Nadia Lin",
            status="maybe_later",
            shortlist_position=2,
            defer_until=past_due,
            defer_reason="season",
            defer_return_status="imported",
            tags=["maps"],
            owned=1,
            shelf_location="Hallway Top",
            normalized_key="amber-cartographer-sibling",
        )
        active_saved_id = _insert_candidate(
            con,
            title="Northbound Trains",
            author="E. Mercer",
            status="saved",
            shortlist_position=3,
            normalized_key="northbound-trains",
        )
        create_book_copy(
            con,
            candidate_id=snoozed_sibling_id,
            book_format="print",
            note="Travel edition",
        )
        custom_list = create_custom_list_in_connection(con, name="Cartography")
        add_custom_list_item_in_connection(
            con,
            int(custom_list["id"]),
            candidate_id=snoozed_sibling_id,
            note="From sibling shortlist",
        )

    with TestClient(app) as client:
        resp = client.post(
            f"/api/recommendations/{primary_id}/read",
            json={"rating": 4},
            headers=authenticated_headers(),
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()

    read_id = int(body["read_id"])
    assert "maps" in body["tags"]
    assert body["owned"] is True
    assert body["shelf_location"] == "Hallway Top"

    sibling_after = row(
        "SELECT status, shortlist_position, defer_until, defer_reason, defer_return_status "
        "FROM candidates WHERE id=?",
        (snoozed_sibling_id,),
    )
    assert sibling_after == {
        "status": "read",
        "shortlist_position": None,
        "defer_until": None,
        "defer_reason": None,
        "defer_return_status": None,
    }

    assert row("SELECT shortlist_position FROM candidates WHERE id=?", (still_snoozed_id,)) == {
        "shortlist_position": 1
    }
    assert row("SELECT shortlist_position FROM candidates WHERE id=?", (active_saved_id,)) == {
        "shortlist_position": 2
    }

    with transaction() as con:
        read_copies = list_book_copies(con, read_id=read_id)
        assert any(copy["note"] == "Travel edition" for copy in read_copies)
        assert list_book_copies(con, candidate_id=snoozed_sibling_id) == []
        list_row = con.execute(
            "SELECT candidate_id, read_id FROM custom_list_items WHERE list_id=?",
            (int(custom_list["id"]),),
        ).fetchone()
        assert list_row is not None
        assert list_row["candidate_id"] is None
        assert int(list_row["read_id"]) == read_id

    assert wake_due_deferrals() == 0


@pytest.mark.parametrize("return_status", ["recommended", None])
def test_ordinary_deferrals_excluded_from_shortlist_reconciliation_and_dedupe(
    return_status: str | None,
):
    initialize(seed_demo=False)
    future_due = (date.today() + timedelta(days=20)).isoformat()

    with transaction() as con:
        ordinary_deferred_id = _insert_candidate(
            con,
            title="The Cedar Chronicle",
            author="R. Bennett",
            status="maybe_later",
            defer_until=future_due,
            defer_reason="date",
            defer_return_status=return_status,
            normalized_key="cedar-chronicle-deferred",
        )
        discover_dup_id = _insert_candidate(
            con,
            title="The Cedar Chronicle",
            author="R. Bennett",
            status="recommended",
            normalized_key="cedar-chronicle-discover",
        )

        # Should NOT be flagged as shortlisted_overlap during Discover dedupe
        reconcile_hidden_candidates(con)
        qrow = con.execute(
            "SELECT flags_json FROM candidate_quality WHERE candidate_id=?",
            (discover_dup_id,),
        ).fetchone()
        assert "shortlisted_overlap" not in json.loads(qrow["flags_json"])

        # Should NOT be transitioned by shortlist read reconciliation
        read_id = int(
            con.execute(
                "INSERT INTO reads(title, author, rating, read_at, source) "
                "VALUES('The Cedar Chronicle', 'R. Bennett', 4, '2026-01-20', 'goodreads_csv')"
            ).lastrowid
        )
        matched = transition_matching_shortlist_candidates_to_read(
            con,
            [{"read_id": read_id, "title": "The Cedar Chronicle", "author": "R. Bennett"}],
        )
        assert matched == []

    deferred_after = row(
        "SELECT status, defer_until, defer_return_status FROM candidates WHERE id=?",
        (ordinary_deferred_id,),
    )
    assert deferred_after == {
        "status": "maybe_later",
        "defer_until": future_due,
        "defer_return_status": return_status,
    }


@pytest.mark.parametrize("return_status", ["saved", "imported"])
def test_discover_dedupe_flags_shortlisted_overlap_for_snoozed_shortlist(
    return_status: str,
):
    initialize(seed_demo=False)
    future_due = (date.today() + timedelta(days=14)).isoformat()

    with transaction() as con:
        _insert_candidate(
            con,
            title="The Lantern Maker",
            author="S. Takahashi",
            status="maybe_later",
            shortlist_position=1,
            defer_until=future_due,
            defer_reason="date",
            defer_return_status=return_status,
            normalized_key="lantern-maker-snoozed",
        )
        discover_dup_id = _insert_candidate(
            con,
            title="The Lantern Maker",
            author="S. Takahashi",
            status="recommended",
            normalized_key="lantern-maker-discover",
        )

        reconcile_hidden_candidates(con)

        dup_row = con.execute(
            "SELECT c.status, q.flags_json FROM candidates c "
            "JOIN candidate_quality q ON q.candidate_id=c.id WHERE c.id=?",
            (discover_dup_id,),
        ).fetchone()
        assert dup_row["status"] == "hidden"
        assert "shortlisted_overlap" in json.loads(dup_row["flags_json"])

        # Stale hidden reset must not unhide the duplicate while the shortlist book is snoozed
        assert recover_stale_hidden_candidates(con) == 0
        assert (
            con.execute(
                "SELECT status FROM candidates WHERE id=?", (discover_dup_id,)
            ).fetchone()["status"]
            == "hidden"
        )


def test_pre_migration_93_schema_fallback():
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    con.executescript(
        """
        CREATE TABLE candidates (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            author TEXT NOT NULL,
            cover_url TEXT DEFAULT '',
            source_url TEXT DEFAULT '',
            isbn13 TEXT DEFAULT '',
            isbn10 TEXT DEFAULT '',
            tags TEXT DEFAULT '[]',
            owned INTEGER DEFAULT 0,
            book_format TEXT,
            content_warnings TEXT,
            narrator TEXT,
            translator TEXT,
            original_language TEXT,
            country TEXT,
            shelf_location TEXT,
            acquisition_source TEXT,
            acquired_at TEXT,
            purchase_price TEXT,
            recommended_by TEXT,
            copy_condition TEXT,
            inventory_status TEXT,
            last_verified_at TEXT,
            moods TEXT DEFAULT '[]',
            pace TEXT,
            audio_minutes INTEGER,
            status TEXT NOT NULL,
            score REAL DEFAULT 0,
            shortlist_position INTEGER,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE candidate_quality (
            candidate_id INTEGER PRIMARY KEY,
            quality_status TEXT DEFAULT 'accepted',
            quality_score REAL DEFAULT 90,
            flags_json TEXT DEFAULT '[]'
        );
        CREATE TABLE reads (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            author TEXT NOT NULL,
            tags TEXT DEFAULT '[]',
            owned INTEGER DEFAULT 0,
            book_format TEXT,
            content_warnings TEXT,
            narrator TEXT,
            translator TEXT,
            original_language TEXT,
            country TEXT,
            shelf_location TEXT,
            acquisition_source TEXT,
            acquired_at TEXT,
            purchase_price TEXT,
            recommended_by TEXT,
            copy_condition TEXT,
            inventory_status TEXT,
            last_verified_at TEXT,
            moods TEXT DEFAULT '[]',
            pace TEXT,
            audio_minutes INTEGER,
            custom_cover_url TEXT
        );
        """
    )

    assert candidate_on_shortlist_sql(con, "c") == "c.status IN ('saved','imported')"
    assert candidate_on_shortlist_sql(con, "") == "status IN ('saved','imported')"

    cid1 = int(
        con.execute(
            "INSERT INTO candidates(title, author, status, shortlist_position) "
            "VALUES('Old Book', 'Legacy Author', 'saved', 1)"
        ).lastrowid
    )
    cid2 = int(
        con.execute(
            "INSERT INTO candidates(title, author, status, shortlist_position) "
            "VALUES('Other Book', 'Legacy Author', 'saved', 2)"
        ).lastrowid
    )
    read_id = int(
        con.execute(
            "INSERT INTO reads(title, author) VALUES('Old Book', 'Legacy Author')"
        ).lastrowid
    )

    matched = transition_matching_shortlist_candidates_to_read(
        con,
        [{"read_id": read_id, "title": "Old Book", "author": "Legacy Author"}],
        transfer_links=False,
    )
    assert matched == [cid1]
    assert con.execute("SELECT status, shortlist_position FROM candidates WHERE id=?", (cid1,)).fetchone()[:] == (
        "read",
        None,
    )
    assert con.execute("SELECT shortlist_position FROM candidates WHERE id=?", (cid2,)).fetchone()[0] == 1
    con.close()
