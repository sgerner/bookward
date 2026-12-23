from __future__ import annotations

from pathlib import Path
import sqlite3

from fastapi.testclient import TestClient
import pytest

from auth_helpers import authenticated_headers

from afterword_engine import database as db_module
from afterword_engine import profiles
from afterword_engine.book_relationships import (
    BOOK_RELATIONSHIP_TYPES,
    INVERSE_RELATIONSHIP_TYPES,
    MAX_BOOK_RELATIONSHIP_NOTE_LENGTH,
    create_book_relationship_in_connection,
    list_book_relationships_in_connection,
    reparent_book_relationships_in_connection,
)
from afterword_engine.config import settings
from afterword_engine.database import (
    BOOK_RELATIONSHIPS_MIGRATION_VERSION,
    MIGRATIONS,
    connect,
    initialize,
    transaction,
)
from afterword_engine.library_export import build_library_export_payload
from afterword_engine.main import app
from afterword_engine.reading_history_duplicates import (
    merge_reading_history_entries,
)


@pytest.fixture()
def database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "book-relationships.db"))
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
) -> int:
    with transaction() as con:
        cur = con.execute(
            "INSERT INTO candidates (title, author, status, isbn13, normalized_key) "
            "VALUES (?, ?, ?, ?, ?)",
            (
                title,
                author,
                status,
                isbn13,
                f"{title.lower()}::{author.lower()}",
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
            "INSERT INTO reads (title, author, rating, read_at, source, isbn) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (title, author, rating, "2026-03-01", "manual", isbn),
        )
        return int(cur.lastrowid)


def test_migration_74_fresh_and_upgrade_enforces_constraints(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "upgrade-migration-74.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    monkeypatch.setattr(settings, "backup_dir", str(tmp_path / "backups"))

    # Initialize database up to migration 73 first
    full_migrations = list(MIGRATIONS)
    prior_migrations = [
        entry for entry in full_migrations if entry[0] < BOOK_RELATIONSHIPS_MIGRATION_VERSION
    ]
    monkeypatch.setattr(db_module, "MIGRATIONS", prior_migrations)
    initialize(seed_demo=False)

    with connect() as con:
        table_before = con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='book_relationships'"
        ).fetchone()
        assert table_before is None

    # Upgrade to migration 74
    monkeypatch.setattr(db_module, "MIGRATIONS", full_migrations)
    initialize(seed_demo=False)

    cand_id = _insert_candidate(title="The Golden Compass", author="Philip Pullman")
    read_id = _insert_read(title="His Dark Materials Omnibus", author="Philip Pullman")

    with connect() as con:
        table_after = con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='book_relationships'"
        ).fetchone()
        assert table_after is not None

        # Self-link CHECK constraint on read
        with pytest.raises(sqlite3.IntegrityError):
            con.execute(
                "INSERT INTO book_relationships "
                "(source_read_id, target_read_id, relationship_type) "
                "VALUES (?, ?, 'contains')",
                (read_id, read_id),
            )

        # Self-link CHECK constraint on candidate
        with pytest.raises(sqlite3.IntegrityError):
            con.execute(
                "INSERT INTO book_relationships "
                "(source_candidate_id, target_candidate_id, relationship_type) "
                "VALUES (?, ?, 'contains')",
                (cand_id, cand_id),
            )

        # Dual-endpoint CHECK constraint (both source_candidate_id and source_read_id set)
        with pytest.raises(sqlite3.IntegrityError):
            con.execute(
                "INSERT INTO book_relationships "
                "(source_candidate_id, source_read_id, target_read_id, relationship_type) "
                "VALUES (?, ?, ?, 'contains')",
                (cand_id, read_id, read_id),
            )

        # Invalid relationship_type CHECK constraint
        with pytest.raises(sqlite3.IntegrityError):
            con.execute(
                "INSERT INTO book_relationships "
                "(source_read_id, target_candidate_id, relationship_type) "
                "VALUES (?, ?, 'invalid_type')",
                (read_id, cand_id),
            )

    # Verify ON DELETE CASCADE when deleting a candidate
    with transaction() as con:
        con.execute(
            "INSERT INTO book_relationships "
            "(source_read_id, target_candidate_id, relationship_type, note) "
            "VALUES (?, ?, 'contains', 'Book 1')",
            (read_id, cand_id),
        )
        con.execute("DELETE FROM candidates WHERE id = ?", (cand_id,))
        remaining = con.execute("SELECT COUNT(*) AS cnt FROM book_relationships").fetchone()
        assert int(remaining["cnt"]) == 0


def test_relationships_crud_inverse_labels_and_validation(database: str) -> None:
    headers = authenticated_headers()
    omnibus_read_id = _insert_read(
        title="His Dark Materials Omnibus",
        author="Philip Pullman",
        isbn="9780375847226",
    )
    novel_cand_id = _insert_candidate(
        title="The Golden Compass",
        author="Philip Pullman",
        status="saved",
        isbn13="9780440418320",
    )
    companion_cand_id = _insert_candidate(
        title="Lyra's Oxford",
        author="Philip Pullman",
        status="saved",
    )

    with TestClient(app) as client:
        # Create contains link from read A -> candidate B
        create_res = client.post(
            "/api/relationships",
            headers=headers,
            json={
                "source_read_id": omnibus_read_id,
                "target_candidate_id": novel_cand_id,
                "relationship_type": "contains",
                "note": "First volume in the omnibus",
            },
        )
        assert create_res.status_code == 201, create_res.text
        created = create_res.json()
        rel_id = created["id"]
        assert created["relationship_type"] == "contains"
        assert created["inverse_type"] == "contained_in"
        assert created["note"] == "First volume in the omnibus"
        assert created["source"]["book_type"] == "read"
        assert created["source"]["read_id"] == omnibus_read_id
        assert created["target"]["book_type"] == "candidate"
        assert created["target"]["candidate_id"] == novel_cand_id

        # Query from book A perspective -> displays as contains (outgoing)
        book_a_res = client.get(
            f"/api/relationships?read_id={omnibus_read_id}",
            headers=headers,
        )
        assert book_a_res.status_code == 200
        book_a_rels = book_a_res.json()["relationships"]
        assert len(book_a_rels) == 1
        assert book_a_rels[0]["direction"] == "outgoing"
        assert book_a_rels[0]["display_type"] == "contains"
        assert book_a_rels[0]["related_book"]["title"] == "The Golden Compass"

        # Query from book B perspective -> displays as contained_in (incoming)
        book_b_res = client.get(
            f"/api/relationships?candidate_id={novel_cand_id}",
            headers=headers,
        )
        assert book_b_res.status_code == 200
        book_b_rels = book_b_res.json()["relationships"]
        assert len(book_b_rels) == 1
        assert book_b_rels[0]["direction"] == "incoming"
        assert book_b_rels[0]["display_type"] == "contained_in"
        assert book_b_rels[0]["related_book"]["title"] == "His Dark Materials Omnibus"

        # Reject duplicate (source, target, relationship_type) with 400
        dup_res = client.post(
            "/api/relationships",
            headers=headers,
            json={
                "source_read_id": omnibus_read_id,
                "target_candidate_id": novel_cand_id,
                "relationship_type": "contains",
            },
        )
        assert dup_res.status_code == 400

        # Reject self-link with 400
        self_res = client.post(
            "/api/relationships",
            headers=headers,
            json={
                "source_candidate_id": novel_cand_id,
                "target_candidate_id": novel_cand_id,
                "relationship_type": "companion",
            },
        )
        assert self_res.status_code == 400

        # Reject invalid type and overly long note with 400
        bad_type_res = client.post(
            "/api/relationships",
            headers=headers,
            json={
                "source_candidate_id": novel_cand_id,
                "target_candidate_id": companion_cand_id,
                "relationship_type": "sequel",
            },
        )
        assert bad_type_res.status_code == 400

        long_note_res = client.post(
            "/api/relationships",
            headers=headers,
            json={
                "source_candidate_id": novel_cand_id,
                "target_candidate_id": companion_cand_id,
                "relationship_type": "companion",
                "note": "x" * (MAX_BOOK_RELATIONSHIP_NOTE_LENGTH + 1),
            },
        )
        assert long_note_res.status_code == 400

        # Reject missing book with 404
        missing_res = client.post(
            "/api/relationships",
            headers=headers,
            json={
                "source_candidate_id": novel_cand_id,
                "target_read_id": 999999,
                "relationship_type": "references",
            },
        )
        assert missing_res.status_code == 404

        # Verify all 6 relationship types and inverse mappings work
        for rel_type in BOOK_RELATIONSHIP_TYPES:
            assert rel_type in INVERSE_RELATIONSHIP_TYPES

        # Delete relationship
        del_res = client.delete(f"/api/relationships/{rel_id}", headers=headers)
        assert del_res.status_code == 200
        assert del_res.json() == {"deleted": True, "id": rel_id}

        # Deleting again returns 404
        del_again = client.delete(f"/api/relationships/{rel_id}", headers=headers)
        assert del_again.status_code == 404


def test_duplicate_read_merge_reparents_deduplicates_and_drops_self_links(
    database: str,
) -> None:
    keeper_id = _insert_read(title="Dune", author="Frank Herbert")
    absorbed_id = _insert_read(title="Dune (Paperback)", author="Frank Herbert")
    other_read_id = _insert_read(title="Dune Messiah", author="Frank Herbert")
    cand_id = _insert_candidate(title="Children of Dune", author="Frank Herbert")

    with transaction() as con:
        # 1. Self-link after merge: absorbed -> keeper
        con.execute(
            "INSERT INTO book_relationships "
            "(source_read_id, target_read_id, relationship_type, note) "
            "VALUES (?, ?, 'companion', 'duplicate edition link')",
            (absorbed_id, keeper_id),
        )
        # 2. Collision after merge: both keeper and absorbed have prequel -> other_read_id
        con.execute(
            "INSERT INTO book_relationships "
            "(source_read_id, target_read_id, relationship_type, note) "
            "VALUES (?, ?, 'prequel', '')",
            (keeper_id, other_read_id),
        )
        con.execute(
            "INSERT INTO book_relationships "
            "(source_read_id, target_read_id, relationship_type, note) "
            "VALUES (?, ?, 'prequel', 'Preserved note from absorbed')",
            (absorbed_id, other_read_id),
        )
        # 3. Valid outgoing edge from absorbed -> candidate (should move to keeper)
        con.execute(
            "INSERT INTO book_relationships "
            "(source_read_id, target_candidate_id, relationship_type, note) "
            "VALUES (?, ?, 'references', 'Mentioned in appendix')",
            (absorbed_id, cand_id),
        )

        result = merge_reading_history_entries(
            con,
            keeper_id=keeper_id,
            absorbed_ids=[absorbed_id],
        )

    assert result["summary"]["relationships_moved"] == 1
    assert result["summary"]["relationships_deduplicated"] == 1
    assert result["summary"]["relationships_self_links_removed"] == 1

    with connect() as con:
        rows = con.execute(
            "SELECT source_read_id, target_read_id, target_candidate_id, relationship_type, note "
            "FROM book_relationships ORDER BY id ASC"
        ).fetchall()
        assert len(rows) == 2
        by_type = {str(r["relationship_type"]): dict(r) for r in rows}
        assert by_type["prequel"]["source_read_id"] == keeper_id
        assert by_type["prequel"]["target_read_id"] == other_read_id
        assert by_type["prequel"]["note"] == "Preserved note from absorbed"
        assert by_type["references"]["source_read_id"] == keeper_id
        assert by_type["references"]["target_candidate_id"] == cand_id


def test_library_json_export_includes_book_relationships(database: str) -> None:
    read_id = _insert_read(
        title="The Odyssey",
        author="Homer",
        isbn="9780140268867",
    )
    cand_id = _insert_candidate(
        title="Circe",
        author="Madeline Miller",
        status="saved",
        isbn13="9780316556347",
    )

    with transaction() as con:
        con.execute(
            "INSERT INTO book_relationships "
            "(source_candidate_id, target_read_id, relationship_type, note) "
            "VALUES (?, ?, 'retelling', 'Retells Circe episode')",
            (cand_id, read_id),
        )

    payload = build_library_export_payload()
    assert "book_relationships" in payload
    rels = payload["book_relationships"]
    assert len(rels) == 1
    assert rels[0]["relationship_type"] == "retelling"
    assert rels[0]["note"] == "Retells Circe episode"
    assert rels[0]["source"]["book_type"] == "candidate"
    assert rels[0]["source"]["title"] == "Circe"
    assert rels[0]["source"]["isbn"] == "9780316556347"
    assert rels[0]["target"]["book_type"] == "read"
    assert rels[0]["target"]["title"] == "The Odyssey"
    assert rels[0]["target"]["isbn"] == "9780140268867"


def test_linkable_books_cover_all_reads_and_the_shortlist(database: str) -> None:
    read_ids = {_insert_read(title=f"Read {i}", author="A") for i in range(15)}
    saved = _insert_candidate(title="Saved", author="A")
    _insert_candidate(title="Rejected", author="A", status="rejected")

    with TestClient(app) as client:
        books = client.get(
            "/api/relationships/books", headers=authenticated_headers()
        ).json()["books"]

    assert {b["id"] for b in books if b["kind"] == "read"} == read_ids
    assert [b["id"] for b in books if b["kind"] == "candidate"] == [saved]


def test_companion_is_symmetric_and_merge_keeps_both_notes(database: str) -> None:
    keeper = _insert_read(title="Dune", author="Frank Herbert")
    duplicate = _insert_read(title="Dune (reissue)", author="Frank Herbert")
    other = _insert_read(title="Dune Companion", author="Someone")
    with transaction() as con:
        create_book_relationship_in_connection(
            con, source_read_id=keeper, target_read_id=other,
            relationship_type="companion", note="first",
        )
        with pytest.raises(ValueError):
            create_book_relationship_in_connection(
                con, source_read_id=other, target_read_id=keeper,
                relationship_type="companion",
            )
        create_book_relationship_in_connection(
            con, source_read_id=other, target_read_id=duplicate,
            relationship_type="companion", note="second",
        )
        reparent_book_relationships_in_connection(
            con, source_kind="read", source_ids=[duplicate],
            target_kind="read", target_id=keeper,
        )
        remaining = list_book_relationships_in_connection(con)

    assert [r["note"] for r in remaining] == ["first / second"]
