from __future__ import annotations

from fastapi.testclient import TestClient

from auth_helpers import authenticated_headers
from afterword_engine.book_format import (
    parse_book_formats,
    parse_csv_book_formats,
    parse_csv_owned_copy_count,
)
from afterword_engine.database import (
    BOOK_COPIES_MIGRATION_VERSION,
    MIGRATIONS,
    connect,
    initialize,
    transaction,
)
from afterword_engine.ingestion import import_csv
from afterword_engine.main import app


def _insert_read(con, **overrides) -> int:
    data = {
        "title": "Dune",
        "author": "Frank Herbert",
        "rating": 5.0,
        "read_at": "2025-01-10",
        "isbn": "9780441013593",
        "source": "manual_history",
        "owned": 1,
        "book_format": "print",
        "shelf_location": "Bedroom Shelf A",
        "acquisition_source": "Powell's",
        "acquired_at": "2024-06-15",
        "purchase_price": "$24.00",
        "copy_condition": "fine",
        "inventory_status": "present",
        "last_verified_at": "2025-01-05",
    }
    data.update(overrides)
    cols = ", ".join(data.keys())
    placeholders = ", ".join("?" for _ in data)
    cur = con.execute(
        f"INSERT INTO reads ({cols}) VALUES ({placeholders})",
        tuple(data.values()),
    )
    return int(cur.lastrowid)


def _insert_candidate(con, **overrides) -> int:
    data = {
        "title": "Piranesi",
        "author": "Susanna Clarke",
        "normalized_key": "piranesi::susanna clarke",
        "status": "saved",
        "owned": 1,
        "book_format": "print",
        "shelf_location": "Living Room",
        "acquisition_source": "Local Shop",
        "acquired_at": "2025-02-01",
        "purchase_price": "$18.00",
        "copy_condition": "good",
        "inventory_status": "present",
        "last_verified_at": "2025-02-10",
    }
    data.update(overrides)
    cols = ", ".join(data.keys())
    placeholders = ", ".join("?" for _ in data)
    cur = con.execute(
        f"INSERT INTO candidates ({cols}) VALUES ({placeholders})",
        tuple(data.values()),
    )
    return int(cur.lastrowid)


def test_migration_creates_book_copies_without_backfilling_single_copy_rows():
    initialize(seed_demo=False)
    assert MIGRATIONS[-1][0] >= BOOK_COPIES_MIGRATION_VERSION
    with transaction() as con:
        read_id = _insert_read(con)
        count = con.execute(
            "SELECT COUNT(*) FROM book_copies WHERE read_id=?", (read_id,)
        ).fetchone()[0]
    assert count == 0


def test_read_copies_crud_promote_and_bidirectional_primary_sync():
    initialize(seed_demo=False)
    client = TestClient(app, headers=authenticated_headers())
    with transaction() as con:
        read_id = _insert_read(con)

    # Initial GET returns empty list (lazy materialization does not mutate on GET).
    res = client.get(f"/api/reading-history/{read_id}/copies")
    assert res.status_code == 200
    assert res.json()["copies"] == []
    assert res.json()["copy_count"] == 0

    # Adding a second copy lazily materializes the primary copy from reads scalar columns.
    create_res = client.post(
        f"/api/reading-history/{read_id}/copies",
        json={
            "book_format": "audiobook",
            "acquisition_source": "Libro.fm",
            "acquired_at": "2025-03-01",
            "purchase_price": "$14.99",
            "note": "Commute edition",
        },
    )
    assert create_res.status_code == 200
    body = create_res.json()
    assert body["copy_count"] == 2
    copies = body["copies"]
    assert len(copies) == 2
    primary, secondary = copies[0], copies[1]
    assert primary["is_primary"] is True
    assert primary["book_format"] == "print"
    assert primary["isbn"] == "9780441013593"
    assert primary["shelf_location"] == "Bedroom Shelf A"
    assert secondary["is_primary"] is False
    assert secondary["book_format"] == "audiobook"
    assert secondary["acquisition_source"] == "Libro.fm"
    assert secondary["note"] == "Commute edition"

    # Updating the primary copy syncs back to reads scalar columns.
    upd_res = client.put(
        f"/api/reading-history/{read_id}/copies/{primary['id']}",
        json={
            "shelf_location": "Office Top Shelf",
            "copy_condition": "good",
            "isbn": "9780441172719",
        },
    )
    assert upd_res.status_code == 200
    assert upd_res.json()["shelf_location"] == "Office Top Shelf"
    assert upd_res.json()["copy_condition"] == "good"
    assert upd_res.json()["isbn"] == "9780441172719"
    with connect() as con:
        row = con.execute(
            "SELECT shelf_location, copy_condition, isbn FROM reads WHERE id=?",
            (read_id,),
        ).fetchone()
    assert tuple(row) == ("Office Top Shelf", "good", "9780441172719")

    # Updating legacy scalar endpoint syncs forward to the primary copy row.
    legacy_res = client.put(
        f"/api/reading-history/{read_id}",
        json={
            "shelf_location": "Study Case 2",
            "purchase_price": "$26.00",
        },
    )
    assert legacy_res.status_code == 200
    copies_after_legacy = client.get(f"/api/reading-history/{read_id}/copies").json()["copies"]
    assert copies_after_legacy[0]["shelf_location"] == "Study Case 2"
    assert copies_after_legacy[0]["purchase_price"] == "$26.00"
    assert copies_after_legacy[1]["book_format"] == "audiobook"

    # Promoting the secondary copy flips primary and updates parent reads scalar columns.
    promote_res = client.post(
        f"/api/reading-history/{read_id}/copies/{secondary['id']}/promote"
    )
    assert promote_res.status_code == 200
    promoted_body = promote_res.json()
    assert promoted_body["copy"]["id"] == secondary["id"]
    assert promoted_body["copy"]["is_primary"] is True
    assert promoted_body["book_format"] == "audiobook"
    assert promoted_body["acquisition_source"] == "Libro.fm"
    assert promoted_body["copies"][0]["id"] == secondary["id"]
    assert promoted_body["copies"][1]["is_primary"] is False

    # Reading history list payload includes copies and copy_count.
    list_res = client.get("/api/reading-history")
    assert list_res.status_code == 200
    matching = [item for item in list_res.json() if item["id"] == read_id]
    assert len(matching) == 1
    assert matching[0]["copy_count"] == 2
    assert len(matching[0]["copies"]) == 2

    # Deleting the primary copy promotes the remaining copy and syncs parent.
    del_res = client.delete(f"/api/reading-history/{read_id}/copies/{secondary['id']}")
    assert del_res.status_code == 200
    assert del_res.json()["copy_count"] == 1
    assert del_res.json()["copies"][0]["id"] == primary["id"]
    assert del_res.json()["copies"][0]["is_primary"] is True
    assert del_res.json()["book_format"] == "print"
    assert del_res.json()["shelf_location"] == "Study Case 2"


def test_candidate_copies_crud_promote_sync_and_validation():
    initialize(seed_demo=False)
    client = TestClient(app, headers=authenticated_headers())
    with transaction() as con:
        cid = _insert_candidate(con)

    # Validation rejects invalid copy fields with HTTP 400.
    bad_format = client.post(
        f"/api/recommendations/{cid}/copies",
        json={"book_format": "scroll"},
    )
    assert bad_format.status_code == 400
    bad_condition = client.post(
        f"/api/recommendations/{cid}/copies",
        json={"copy_condition": "minty"},
    )
    assert bad_condition.status_code == 400

    # Add ebook copy on candidate -> lazily materializes print primary + adds ebook.
    add_res = client.post(
        f"/api/recommendations/{cid}/copies",
        json={
            "book_format": "ebook",
            "isbn": "9781635575637",
            "acquisition_source": "Kobo",
            "purchase_price": "$9.99",
            "note": "Travel copy",
        },
    )
    assert add_res.status_code == 200
    body = add_res.json()
    assert body["copy_count"] == 2
    assert body["copies"][0]["is_primary"] is True
    assert body["copies"][0]["book_format"] == "print"
    ebook_id = body["copies"][1]["id"]

    # Legacy PUT /api/recommendations/{id}/metadata syncs to primary copy.
    meta_res = client.put(
        f"/api/recommendations/{cid}/metadata",
        json={"shelf_location": "Hallway Bookcase", "copy_condition": "fine"},
    )
    assert meta_res.status_code == 200
    copies = client.get(f"/api/recommendations/{cid}/copies").json()["copies"]
    assert copies[0]["shelf_location"] == "Hallway Bookcase"
    assert copies[0]["copy_condition"] == "fine"

    # Promote ebook copy -> updates candidate scalar columns.
    prom_res = client.post(f"/api/recommendations/{cid}/copies/{ebook_id}/promote")
    assert prom_res.status_code == 200
    assert prom_res.json()["book_format"] == "ebook"
    assert prom_res.json()["acquisition_source"] == "Kobo"


def test_deleting_parent_cleans_up_book_copies_without_orphans():
    initialize(seed_demo=False)
    client = TestClient(app, headers=authenticated_headers())
    with transaction() as con:
        read_id = _insert_read(con, title="Left Hand of Darkness", author="Ursula K. Le Guin")
        cid = _insert_candidate(con, title="Earthsea", author="Ursula K. Le Guin", normalized_key="earthsea::ursula k le guin")

    assert client.post(
        f"/api/reading-history/{read_id}/copies",
        json={"book_format": "ebook"},
    ).status_code == 200
    assert client.post(
        f"/api/recommendations/{cid}/copies",
        json={"book_format": "audiobook"},
    ).status_code == 200

    with transaction() as con:
        assert con.execute("SELECT COUNT(*) FROM book_copies WHERE read_id=?", (read_id,)).fetchone()[0] == 2
        assert con.execute("SELECT COUNT(*) FROM book_copies WHERE candidate_id=?", (cid,)).fetchone()[0] == 2
        con.execute("DELETE FROM reads WHERE id=?", (read_id,))
        con.execute("DELETE FROM candidates WHERE id=?", (cid,))
        remaining = con.execute("SELECT COUNT(*) FROM book_copies").fetchone()[0]
    assert remaining == 0


def test_duplicate_merge_preserves_distinct_copies_across_all_copy_fields():
    initialize(seed_demo=False)
    client = TestClient(app, headers=authenticated_headers())
    with transaction() as con:
        keeper = _insert_read(
            con,
            title="The Fifth Season",
            author="N. K. Jemisin",
            book_format="print",
            isbn="9780316229296",
            shelf_location="Shelf A",
            acquisition_source="Bookshop.org",
            acquired_at="2023-05-01",
            purchase_price="$16.00",
            copy_condition="fine",
            inventory_status="present",
            last_verified_at="2025-01-01",
        )
        absorbed = _insert_read(
            con,
            title="The Fifth Season (Audio)",
            author="N. K. Jemisin",
            book_format="audiobook",
            isbn="9781478986171",
            shelf_location="Phone",
            acquisition_source="Audible",
            acquired_at="2024-02-10",
            purchase_price="$14.95",
            copy_condition="good",
            inventory_status="missing",
            last_verified_at="2025-01-01",
        )

    merge_res = client.post(
        "/api/reading-history/merge",
        json={"keeper_id": keeper, "absorbed_ids": [absorbed]},
    )
    assert merge_res.status_code == 200
    copies = client.get(f"/api/reading-history/{keeper}/copies").json()["copies"]
    assert len(copies) == 2
    assert copies[0]["is_primary"] is True
    assert copies[0]["book_format"] == "print"
    assert copies[0]["isbn"] == "9780316229296"
    assert copies[0]["shelf_location"] == "Shelf A"
    assert copies[1]["is_primary"] is False
    assert copies[1]["book_format"] == "audiobook"
    assert copies[1]["isbn"] == "9781478986171"
    assert copies[1]["shelf_location"] == "Phone"
    assert copies[1]["acquisition_source"] == "Audible"
    assert copies[1]["copy_condition"] == "good"
    assert copies[1]["inventory_status"] == "missing"


def test_duplicate_merge_folds_complementary_copy_metadata_without_spurious_copy():
    initialize(seed_demo=False)
    client = TestClient(app, headers=authenticated_headers())
    empty_copy_fields = {
        "isbn": None,
        "book_format": None,
        "shelf_location": None,
        "acquisition_source": None,
        "acquired_at": None,
        "purchase_price": None,
        "copy_condition": None,
        "inventory_status": None,
        "last_verified_at": None,
    }
    with transaction() as con:
        keeper = _insert_read(
            con,
            **{
                **empty_copy_fields,
                "title": "Dune",
                "author": "Frank Herbert",
                "shelf_location": "Study",
            },
        )
        absorbed = _insert_read(
            con,
            **{
                **empty_copy_fields,
                "title": "Dune (Book 1)",
                "author": "Frank Herbert",
                "copy_condition": "good",
                "inventory_status": "present",
                "last_verified_at": "2026-12-20",
            },
        )

    merge_res = client.post(
        "/api/reading-history/merge",
        json={"keeper_id": keeper, "absorbed_ids": [absorbed]},
    )
    assert merge_res.status_code == 200
    with connect() as con:
        row = con.execute(
            "SELECT shelf_location, copy_condition, inventory_status, last_verified_at "
            "FROM reads WHERE id=?",
            (keeper,),
        ).fetchone()
        assert tuple(row) == ("Study", "good", "present", "2026-12-20")
        copy_rows = con.execute(
            "SELECT COUNT(*) FROM book_copies WHERE read_id=?",
            (keeper,),
        ).fetchone()[0]
        assert copy_rows == 0


def test_csv_parsing_and_import_creates_book_copies_for_multi_format_and_owned_copies():
    assert parse_book_formats("Paperback, Audiobook") == ["print", "audiobook"]
    assert parse_book_formats("Hardcover / Kindle Edition") == ["print", "ebook"]
    assert parse_csv_book_formats({"Binding": "Paperback, Audiobook"}) == ["print", "audiobook"]
    assert parse_csv_owned_copy_count({"Owned Copies": "2"}) == 2
    assert parse_csv_owned_copy_count({"Owned Copies": "0"}) == 0

    initialize(seed_demo=False)
    csv_text = (
        "Title,Author,Exclusive Shelf,My Rating,Date Read,Binding,Owned Copies,ISBN13\n"
        "Multi Copy Book,Jane Doe,read,5,2025/01/15,Paperback,2,9780000000001\n"
        "Multi Format Book,John Smith,read,4,2025/01/16,\"Paperback, Audiobook\",1,9780000000002\n"
        "Single Copy Book,Ada Lovelace,read,5,2025/01/17,Hardcover,1,9780000000003\n"
    )
    result = import_csv(csv_text.encode("utf-8"))
    assert result["imported"] == 3

    with connect() as con:
        multi_copy = con.execute(
            "SELECT id, owned, book_format FROM reads WHERE title='Multi Copy Book'"
        ).fetchone()
        assert multi_copy["owned"] == 1
        assert multi_copy["book_format"] == "print"
        mc_copies = con.execute(
            "SELECT is_primary, book_format FROM book_copies WHERE read_id=? ORDER BY is_primary DESC, id ASC",
            (multi_copy["id"],),
        ).fetchall()
        assert [tuple(r) for r in mc_copies] == [(1, "print"), (0, "print")]

        multi_fmt = con.execute(
            "SELECT id, owned, book_format FROM reads WHERE title='Multi Format Book'"
        ).fetchone()
        assert multi_fmt["owned"] == 1
        assert multi_fmt["book_format"] == "print"
        mf_copies = con.execute(
            "SELECT is_primary, book_format FROM book_copies WHERE read_id=? ORDER BY is_primary DESC, id ASC",
            (multi_fmt["id"],),
        ).fetchall()
        assert [tuple(r) for r in mf_copies] == [(1, "print"), (0, "audiobook")]

        # Single-copy row stays lazily unmaterialized.
        single = con.execute(
            "SELECT id, owned, book_format FROM reads WHERE title='Single Copy Book'"
        ).fetchone()
        assert single["owned"] == 1
        assert single["book_format"] == "print"
        single_copies = con.execute(
            "SELECT COUNT(*) FROM book_copies WHERE read_id=?",
            (single["id"],),
        ).fetchone()[0]
        assert single_copies == 0


def _seed_read_enrichment(
    con,
    read_id: int,
    *,
    work_id: str = "/works/OL893415W",
) -> None:
    con.execute(
        "UPDATE reads SET openlibrary_work_id=? WHERE id=?",
        (work_id, read_id),
    )
    con.execute(
        """
        INSERT INTO read_metadata (
            read_id, verified_work_id, identity_provider, identity_provider_id,
            identity_hash, description
        )
        VALUES (?, ?, 'openlibrary', ?, 'hash-dune', 'Desert planet epic')
        """,
        (read_id, work_id, work_id),
    )
    con.execute(
        """
        INSERT INTO metadata_field_provenance (
            entity_type, entity_id, field, provider, provider_id, confidence
        )
        VALUES ('read', ?, 'description', 'openlibrary', ?, 0.95)
        """,
        (read_id, work_id),
    )


def _assert_read_enrichment_intact(
    con,
    read_id: int,
    *,
    expected_isbn: str,
    expected_work_id: str = "/works/OL893415W",
) -> None:
    row = con.execute(
        "SELECT isbn, openlibrary_work_id FROM reads WHERE id=?",
        (read_id,),
    ).fetchone()
    assert row is not None
    assert row["isbn"] == expected_isbn
    assert row["openlibrary_work_id"] == expected_work_id
    meta_count = con.execute(
        "SELECT COUNT(*) FROM read_metadata WHERE read_id=?",
        (read_id,),
    ).fetchone()[0]
    prov_count = con.execute(
        "SELECT COUNT(*) FROM metadata_field_provenance "
        "WHERE entity_type='read' AND entity_id=?",
        (read_id,),
    ).fetchone()[0]
    assert meta_count == 1
    assert prov_count == 1


def test_promoting_isbnless_secondary_copy_preserves_read_isbn_and_enrichment():
    initialize(seed_demo=False)
    client = TestClient(app, headers=authenticated_headers())
    with transaction() as con:
        read_id = _insert_read(con, isbn="9780441013593")
        _seed_read_enrichment(con, read_id)

    create_res = client.post(
        f"/api/reading-history/{read_id}/copies",
        json={
            "book_format": "audiobook",
            "acquisition_source": "Libro.fm",
        },
    )
    assert create_res.status_code == 200
    secondary = create_res.json()["copies"][1]
    assert secondary["isbn"] is None

    promote_res = client.post(
        f"/api/reading-history/{read_id}/copies/{secondary['id']}/promote"
    )
    assert promote_res.status_code == 200
    assert promote_res.json()["book_format"] == "audiobook"
    assert promote_res.json()["acquisition_source"] == "Libro.fm"

    with connect() as con:
        _assert_read_enrichment_intact(con, read_id, expected_isbn="9780441013593")


def test_deleting_primary_copy_auto_promoting_isbnless_copy_preserves_read_isbn_and_enrichment():
    initialize(seed_demo=False)
    client = TestClient(app, headers=authenticated_headers())
    with transaction() as con:
        read_id = _insert_read(con, isbn="9780441013593")
        _seed_read_enrichment(con, read_id)

    create_res = client.post(
        f"/api/reading-history/{read_id}/copies",
        json={
            "book_format": "ebook",
            "acquisition_source": "Kobo",
        },
    )
    assert create_res.status_code == 200
    copies = create_res.json()["copies"]
    primary, secondary = copies[0], copies[1]
    assert primary["isbn"] == "9780441013593"
    assert secondary["isbn"] is None

    del_res = client.delete(
        f"/api/reading-history/{read_id}/copies/{primary['id']}"
    )
    assert del_res.status_code == 200
    assert del_res.json()["copy_count"] == 1
    assert del_res.json()["copies"][0]["id"] == secondary["id"]
    assert del_res.json()["copies"][0]["is_primary"] is True
    assert del_res.json()["book_format"] == "ebook"

    with connect() as con:
        _assert_read_enrichment_intact(con, read_id, expected_isbn="9780441013593")


def test_creating_isbnless_primary_copy_preserves_read_isbn_and_enrichment():
    initialize(seed_demo=False)
    client = TestClient(app, headers=authenticated_headers())
    with transaction() as con:
        read_id = _insert_read(con, isbn="9780441013593")
        _seed_read_enrichment(con, read_id)

    create_res = client.post(
        f"/api/reading-history/{read_id}/copies",
        json={
            "book_format": "audiobook",
            "acquisition_source": "Audible",
            "is_primary": True,
        },
    )
    assert create_res.status_code == 200
    primary = create_res.json()["copies"][0]
    assert primary["is_primary"] is True
    assert primary["book_format"] == "audiobook"
    assert primary["isbn"] is None

    with connect() as con:
        _assert_read_enrichment_intact(con, read_id, expected_isbn="9780441013593")


def test_clearing_primary_copy_isbn_preserves_read_isbn_while_non_empty_isbn_updates():
    initialize(seed_demo=False)
    client = TestClient(app, headers=authenticated_headers())
    with transaction() as con:
        read_id = _insert_read(con, isbn="9780441013593")
        _seed_read_enrichment(con, read_id)

    create_res = client.post(
        f"/api/reading-history/{read_id}/copies",
        json={
            "book_format": "ebook",
            "isbn": "9780441172719",
        },
    )
    assert create_res.status_code == 200
    primary, secondary = create_res.json()["copies"]

    # Clearing isbn on the primary copy leaves reads.isbn and enrichment intact.
    clear_res = client.put(
        f"/api/reading-history/{read_id}/copies/{primary['id']}",
        json={
            "isbn": None,
            "shelf_location": "Den",
        },
    )
    assert clear_res.status_code == 200
    assert clear_res.json()["copy"]["isbn"] is None
    assert clear_res.json()["isbn"] == "9780441013593"
    assert clear_res.json()["shelf_location"] == "Den"
    with connect() as con:
        _assert_read_enrichment_intact(con, read_id, expected_isbn="9780441013593")
        shelf = con.execute(
            "SELECT shelf_location FROM reads WHERE id=?",
            (read_id,),
        ).fetchone()["shelf_location"]
        assert shelf == "Den"

    # Promoting a copy with a different non-empty ISBN still propagates the ISBN.
    promote_res = client.post(
        f"/api/reading-history/{read_id}/copies/{secondary['id']}/promote"
    )
    assert promote_res.status_code == 200
    with connect() as con:
        row = con.execute(
            "SELECT isbn, openlibrary_work_id FROM reads WHERE id=?",
            (read_id,),
        ).fetchone()
        assert row["isbn"] == "9780441172719"
        assert row["openlibrary_work_id"] == ""
        assert (
            con.execute(
                "SELECT COUNT(*) FROM read_metadata WHERE read_id=?",
                (read_id,),
            ).fetchone()[0]
            == 0
        )
        assert (
            con.execute(
                "SELECT COUNT(*) FROM metadata_field_provenance "
                "WHERE entity_type='read' AND entity_id=?",
                (read_id,),
            ).fetchone()[0]
            == 0
        )



def test_reading_history_metadata_save_returns_synced_copies_and_partial_copy_edit_preserves_metadata():
    initialize(seed_demo=False)
    client = TestClient(app, headers=authenticated_headers())
    with transaction() as con:
        read_id = _insert_read(con)

    # Materialize primary copy by adding a secondary copy.
    create_res = client.post(
        f"/api/reading-history/{read_id}/copies",
        json={"book_format": "ebook", "note": "Reader copy"},
    )
    assert create_res.status_code == 200
    primary_id = create_res.json()["copies"][0]["id"]

    # Update card metadata via PUT /api/reading-history/{read_id}.
    meta_res = client.put(
        f"/api/reading-history/{read_id}",
        json={
            "shelf_location": "Study Shelf C",
            "book_format": "audiobook",
            "copy_condition": "good",
            "acquisition_source": "Libro.fm",
        },
    )
    assert meta_res.status_code == 200
    meta_body = meta_res.json()
    assert meta_body["job_id"] is None
    assert meta_body["copy_count"] == 2
    assert len(meta_body["copies"]) == 2
    primary = meta_body["copies"][0]
    assert primary["id"] == primary_id
    assert primary["is_primary"] is True
    assert primary["shelf_location"] == "Study Shelf C"
    assert primary["book_format"] == "audiobook"
    assert primary["copy_condition"] == "good"
    assert primary["acquisition_source"] == "Libro.fm"

    # Follow up with a partial edit of note only on the primary copy.
    note_res = client.put(
        f"/api/reading-history/{read_id}/copies/{primary_id}",
        json={"note": "Signed first edition"},
    )
    assert note_res.status_code == 200
    note_body = note_res.json()
    assert note_body["job_id"] is None
    assert note_body["shelf_location"] == "Study Shelf C"
    assert note_body["book_format"] == "audiobook"
    assert note_body["copy_condition"] == "good"
    assert note_body["acquisition_source"] == "Libro.fm"
    assert note_body["copies"][0]["note"] == "Signed first edition"
    assert note_body["copies"][0]["shelf_location"] == "Study Shelf C"
    assert note_body["copies"][0]["book_format"] == "audiobook"
    assert note_body["copies"][0]["copy_condition"] == "good"
    assert note_body["copies"][0]["acquisition_source"] == "Libro.fm"


def test_candidate_metadata_save_returns_synced_copies_and_partial_copy_edit_preserves_metadata():
    initialize(seed_demo=False)
    client = TestClient(app, headers=authenticated_headers())
    with transaction() as con:
        cid = _insert_candidate(con)

    # Materialize primary copy by adding a secondary copy.
    create_res = client.post(
        f"/api/recommendations/{cid}/copies",
        json={"book_format": "ebook", "note": "Travel copy"},
    )
    assert create_res.status_code == 200
    primary_id = create_res.json()["copies"][0]["id"]

    # Update card metadata via PUT /api/recommendations/{candidate_id}/metadata.
    meta_res = client.put(
        f"/api/recommendations/{cid}/metadata",
        json={
            "shelf_location": "Hallway Bookcase",
            "book_format": "audiobook",
            "copy_condition": "fine",
            "acquisition_source": "Local Indie",
        },
    )
    assert meta_res.status_code == 200
    meta_body = meta_res.json()
    assert meta_body["job_id"] is None
    assert meta_body["copy_count"] == 2
    assert len(meta_body["copies"]) == 2
    primary = meta_body["copies"][0]
    assert primary["id"] == primary_id
    assert primary["is_primary"] is True
    assert primary["shelf_location"] == "Hallway Bookcase"
    assert primary["book_format"] == "audiobook"
    assert primary["copy_condition"] == "fine"
    assert primary["acquisition_source"] == "Local Indie"

    # Follow up with a partial edit of note only on the primary copy.
    note_res = client.put(
        f"/api/recommendations/{cid}/copies/{primary_id}",
        json={"note": "Unread gift copy"},
    )
    assert note_res.status_code == 200
    note_body = note_res.json()
    assert note_body["job_id"] is None
    assert note_body["shelf_location"] == "Hallway Bookcase"
    assert note_body["book_format"] == "audiobook"
    assert note_body["copy_condition"] == "fine"
    assert note_body["acquisition_source"] == "Local Indie"
    assert note_body["copies"][0]["note"] == "Unread gift copy"
    assert note_body["copies"][0]["shelf_location"] == "Hallway Bookcase"
    assert note_body["copies"][0]["book_format"] == "audiobook"
    assert note_body["copies"][0]["copy_condition"] == "fine"
    assert note_body["copies"][0]["acquisition_source"] == "Local Indie"

