from __future__ import annotations

from fastapi.testclient import TestClient

from afterword_engine import database as db_module
from auth_helpers import authenticated_headers
from afterword_engine.book_format import (
    parse_book_formats,
    parse_csv_book_formats,
    parse_csv_owned_copy_count,
)
from afterword_engine.book_link_transfers import (
    backfill_stranded_book_copies_in_connection,
    transfer_book_links_in_connection,
)
from afterword_engine.database import (
    BOOK_COPIES_MIGRATION_VERSION,
    MIGRATIONS,
    STRANDED_BOOK_COPIES_BACKFILL_MIGRATION_VERSION,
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


def test_mark_read_and_remove_read_preserve_multiple_book_copies_round_trip():
    initialize(seed_demo=False)
    client = TestClient(app, headers=authenticated_headers())
    with transaction() as con:
        cid = _insert_candidate(
            con,
            title="The Fifth Season",
            author="N. K. Jemisin",
            normalized_key="the fifth season::n k jemisin",
            isbn13="9780316229296",
            status="saved",
            owned=1,
            book_format="print",
            shelf_location="Sci-Fi Shelf 1",
            acquisition_source="Powell's",
            acquired_at="2025-01-10",
            purchase_price="$19.99",
            copy_condition="fine",
            inventory_status="present",
            last_verified_at="2025-02-01",
        )

    # Add a second copy (ebook) -> materializes print primary + adds ebook secondary.
    add_res = client.post(
        f"/api/recommendations/{cid}/copies",
        json={
            "book_format": "ebook",
            "isbn": "9780316229289",
            "acquisition_source": "Kobo",
            "purchase_price": "$11.99",
            "note": "Travel edition",
        },
    )
    assert add_res.status_code == 200
    assert add_res.json()["copy_count"] == 2
    primary_copy_id = add_res.json()["copies"][0]["id"]
    upd_primary = client.put(
        f"/api/recommendations/{cid}/copies/{primary_copy_id}",
        json={"note": "Signed first printing"},
    )
    assert upd_primary.status_code == 200

    # Mark Read -> copies move onto the new read, candidate has 0 stranded copies, reads.isbn preserved.
    mark_res = client.post(
        f"/api/recommendations/{cid}/read",
        json={"rating": 5.0, "read_at": "2025-04-01"},
    )
    assert mark_res.status_code == 200
    read_id = int(mark_res.json()["read_id"])
    with connect() as con:
        read_isbn = con.execute(
            "SELECT isbn FROM reads WHERE id=?", (read_id,)
        ).fetchone()[0]
    assert read_isbn == "9780316229296"

    read_copies_res = client.get(f"/api/reading-history/{read_id}/copies")
    assert read_copies_res.status_code == 200
    read_copies = read_copies_res.json()["copies"]
    assert len(read_copies) == 2
    assert read_copies[0]["is_primary"] is True
    assert read_copies[0]["book_format"] == "print"
    assert read_copies[0]["shelf_location"] == "Sci-Fi Shelf 1"
    assert read_copies[0]["note"] == "Signed first printing"
    assert read_copies[0]["candidate_id"] is None
    assert read_copies[0]["read_id"] == read_id
    assert read_copies[1]["is_primary"] is False
    assert read_copies[1]["book_format"] == "ebook"
    assert read_copies[1]["isbn"] == "9780316229289"
    assert read_copies[1]["note"] == "Travel edition"
    assert read_copies[1]["candidate_id"] is None
    assert read_copies[1]["read_id"] == read_id

    with connect() as con:
        stranded = con.execute(
            "SELECT COUNT(*) FROM book_copies WHERE candidate_id=?", (cid,)
        ).fetchone()[0]
    assert stranded == 0

    # Remove Read back to Shortlist -> all 2 copies return to candidate (no orphan deletion).
    undo_res = client.delete(
        f"/api/reading-history/{read_id}",
        params={"target_status": "shortlist"},
    )
    assert undo_res.status_code == 200

    cand_copies_res = client.get(f"/api/recommendations/{cid}/copies")
    assert cand_copies_res.status_code == 200
    cand_copies = cand_copies_res.json()["copies"]
    assert len(cand_copies) == 2
    assert cand_copies[0]["is_primary"] is True
    assert cand_copies[0]["book_format"] == "print"
    assert cand_copies[0]["note"] == "Signed first printing"
    assert cand_copies[0]["candidate_id"] == cid
    assert cand_copies[0]["read_id"] is None
    assert cand_copies[1]["is_primary"] is False
    assert cand_copies[1]["book_format"] == "ebook"
    assert cand_copies[1]["note"] == "Travel edition"

    # Mark Read again, then Remove Read to Discover -> copies still preserved on candidate!
    mark_again = client.post(
        f"/api/recommendations/{cid}/read",
        json={"rating": 4.5, "read_at": "2025-05-01"},
    )
    assert mark_again.status_code == 200
    read_id_2 = int(mark_again.json()["read_id"])
    assert client.get(f"/api/reading-history/{read_id_2}/copies").json()["copy_count"] == 2

    discover_res = client.delete(
        f"/api/reading-history/{read_id_2}",
        params={"target_status": "discover"},
    )
    assert discover_res.status_code == 200
    discover_copies = client.get(f"/api/recommendations/{cid}/copies").json()["copies"]
    assert len(discover_copies) == 2
    assert discover_copies[0]["note"] == "Signed first printing"
    assert discover_copies[1]["note"] == "Travel edition"


def test_mark_read_merges_copies_preserving_existing_target_primary_and_deduping():
    initialize(seed_demo=False)
    client = TestClient(app, headers=authenticated_headers())
    with transaction() as con:
        # Existing read with unmaterialized audiobook scalar metadata.
        read_id = _insert_read(
            con,
            title="A Memory Called Empire",
            author="Arkady Martine",
            isbn="9781250186430",
            owned=1,
            book_format="audiobook",
            shelf_location="Audible",
            acquisition_source="Audible",
        )
        # Shortlisted candidate with 2 copies (one matching print, one duplicate audiobook).
        cid = _insert_candidate(
            con,
            title="A Memory Called Empire",
            author="Arkady Martine",
            normalized_key="a memory called empire::arkady martine",
            status="saved",
            owned=1,
            book_format="print",
            shelf_location="Living Room",
            acquisition_source="Bookshop",
        )
        con.execute(
            "INSERT INTO book_copies (candidate_id, is_primary, book_format, shelf_location, acquisition_source, note) "
            "VALUES (?, 1, 'print', 'Living Room', 'Bookshop', 'Hardcover')",
            (cid,),
        )
        con.execute(
            "INSERT INTO book_copies (candidate_id, is_primary, book_format, isbn, shelf_location, acquisition_source, "
            "acquired_at, purchase_price, copy_condition, inventory_status, last_verified_at, note) "
            "VALUES (?, 0, 'audiobook', '9781250186430', 'Audible', 'Audible', "
            "'2024-06-15', '$24.00', 'fine', 'present', '2025-01-05', '')",
            (cid,),
        )

    mark_res = client.post(
        f"/api/recommendations/{cid}/read",
        json={"rating": 5.0},
    )
    assert mark_res.status_code == 200
    assert int(mark_res.json()["read_id"]) == read_id

    copies = client.get(f"/api/reading-history/{read_id}/copies").json()["copies"]
    # Existing read's audiobook was materialized as primary; duplicate audiobook dropped; print added as secondary.
    assert len(copies) == 2
    assert copies[0]["is_primary"] is True
    assert copies[0]["book_format"] == "audiobook"
    assert copies[0]["shelf_location"] == "Audible"
    assert copies[1]["is_primary"] is False
    assert copies[1]["book_format"] == "print"
    assert copies[1]["note"] == "Hardcover"


def test_sibling_shortlist_and_ingestion_transitions_transfer_book_copies():
    initialize(seed_demo=False)
    client = TestClient(app, headers=authenticated_headers())
    with transaction() as con:
        src_id = int(
            con.execute(
                "INSERT INTO sources (name, url, kind, enabled) VALUES ('Feed A', 'https://example.com/a', 'web', 1)"
            ).lastrowid
        )
        cand_primary = _insert_candidate(
            con,
            title="The Goblin Emperor",
            author="Katherine Addison",
            normalized_key="the goblin emperor::katherine addison",
            source_id=src_id,
            status="saved",
            owned=1,
            book_format="print",
            shelf_location="Fantasy A",
        )
        cand_sibling = _insert_candidate(
            con,
            title="The Goblin Emperor",
            author="Katherine Addison",
            normalized_key="the goblin emperor::katherine addison::2",
            source_id=src_id,
            status="saved",
            owned=1,
            book_format="ebook",
            shelf_location="Kindle",
        )
        con.execute(
            "INSERT INTO book_copies (candidate_id, is_primary, book_format, shelf_location, note) "
            "VALUES (?, 1, 'print', 'Fantasy A', 'Primary candidate copy')",
            (cand_primary,),
        )
        con.execute(
            "INSERT INTO book_copies (candidate_id, is_primary, book_format, shelf_location, note) "
            "VALUES (?, 1, 'ebook', 'Kindle', 'Sibling candidate copy')",
            (cand_sibling,),
        )

    mark_res = client.post(
        f"/api/recommendations/{cand_primary}/read",
        json={"rating": 5.0},
    )
    assert mark_res.status_code == 200
    read_id = int(mark_res.json()["read_id"])
    copies = client.get(f"/api/reading-history/{read_id}/copies").json()["copies"]
    assert len(copies) == 2
    assert copies[0]["is_primary"] is True
    assert copies[0]["note"] == "Primary candidate copy"
    assert copies[1]["is_primary"] is False
    assert copies[1]["note"] == "Sibling candidate copy"

    # Ingestion transition (CSV import) transfers copies from matching shortlisted candidate.
    with transaction() as con:
        csv_cand = _insert_candidate(
            con,
            title="Children of Time",
            author="Adrian Tchaikovsky",
            normalized_key="children of time::adrian tchaikovsky",
            isbn13="9780316452502",
            status="saved",
            owned=1,
            book_format="print",
            shelf_location="Sci-Fi B",
        )
        con.execute(
            "INSERT INTO book_copies (candidate_id, is_primary, book_format, shelf_location, note) "
            "VALUES (?, 1, 'print', 'Sci-Fi B', 'Imported from shortlist')",
            (csv_cand,),
        )
        con.execute(
            "INSERT INTO book_copies (candidate_id, is_primary, book_format, acquisition_source, note) "
            "VALUES (?, 0, 'audiobook', 'Libro.fm', 'Audio copy')",
            (csv_cand,),
        )

    csv_text = (
        "Title,Author,Exclusive Shelf,My Rating,Date Read,ISBN13\n"
        "Children of Time,Adrian Tchaikovsky,read,5,2025/06/01,9780316452502\n"
    )
    import_result = import_csv(csv_text.encode("utf-8"))
    assert import_result["imported"] == 1

    with connect() as con:
        imported_read = con.execute(
            "SELECT id, owned, book_format, shelf_location FROM reads WHERE title='Children of Time'"
        ).fetchone()
        assert imported_read is not None
        assert imported_read["owned"] == 1
        assert imported_read["book_format"] == "print"
        assert imported_read["shelf_location"] == "Sci-Fi B"
        imported_copies = con.execute(
            "SELECT candidate_id, read_id, is_primary, book_format, note "
            "FROM book_copies WHERE read_id=? ORDER BY is_primary DESC, id ASC",
            (imported_read["id"],),
        ).fetchall()
        assert [tuple(r) for r in imported_copies] == [
            (None, imported_read["id"], 1, "print", "Imported from shortlist"),
            (None, imported_read["id"], 0, "audiobook", "Audio copy"),
        ]
        remaining_on_cand = con.execute(
            "SELECT COUNT(*) FROM book_copies WHERE candidate_id=?", (csv_cand,)
        ).fetchone()[0]
        assert remaining_on_cand == 0


def test_migration_backfills_stranded_book_copies_and_skips_ambiguous_or_unmatched(monkeypatch):
    monkeypatch.setattr(db_module, "MIGRATIONS", [entry for entry in MIGRATIONS if entry[0] < STRANDED_BOOK_COPIES_BACKFILL_MIGRATION_VERSION])
    initialize(seed_demo=False)
    assert MIGRATIONS[-1][0] >= STRANDED_BOOK_COPIES_BACKFILL_MIGRATION_VERSION

    with transaction() as con:
        # 1. Matched via recorded link event (even with different title spelling) + dedupe + preserve primary.
        read_event = _insert_read(
            con,
            title="The Name of the Wind (10th Anniversary)",
            author="Patrick Rothfuss",
            isbn="9780756404741",
            owned=1,
            book_format="audiobook",
            shelf_location="Audible",
            acquisition_source="Audible",
        )
        con.execute(
            "INSERT INTO book_copies (read_id, is_primary, book_format, shelf_location, note) "
            "VALUES (?, 1, 'audiobook', 'Audible', 'Existing read primary')",
            (read_event,),
        )
        cand_event = _insert_candidate(
            con,
            title="Completely Renamed Catalog Entry",
            author="P. Rothfuss",
            normalized_key="renamed::p rothfuss",
            status="read",
        )
        con.execute(
            "INSERT INTO recommendation_events (event_key, candidate_id, event_type, source) "
            "VALUES (?, ?, 'read', 'manual')",
            (f"manual-read:{cand_event}:{read_event:08d}", cand_event),
        )
        # One duplicate of existing primary, one distinct print copy.
        con.execute(
            "INSERT INTO book_copies (candidate_id, is_primary, book_format, shelf_location, note) "
            "VALUES (?, 1, 'audiobook', 'Audible', 'Existing read primary')",
            (cand_event,),
        )
        con.execute(
            "INSERT INTO book_copies (candidate_id, is_primary, book_format, shelf_location, note) "
            "VALUES (?, 0, 'print', 'Shelf C', 'Recovered via event')",
            (cand_event,),
        )

        # 2. Matched via deterministic work identity fallback (no recommendation_events).
        read_identity = _insert_read(
            con,
            title="Project Hail Mary",
            author="Andy Weir",
            isbn="9780593135204",
            owned=0,
            book_format=None,
            shelf_location=None,
            acquisition_source=None,
            acquired_at=None,
            purchase_price=None,
            copy_condition=None,
            inventory_status=None,
            last_verified_at=None,
        )
        _seed_read_enrichment(con, read_identity)
        cand_identity = _insert_candidate(
            con,
            title="Project Hail Mary",
            author="Andy Weir",
            normalized_key="project hail mary::andy weir",
            status="read",
        )
        con.execute(
            "INSERT INTO book_copies (candidate_id, is_primary, book_format, shelf_location, note) "
            "VALUES (?, 1, 'print', 'Office Shelf', 'Recovered via identity')",
            (cand_identity,),
        )
        con.execute(
            "INSERT INTO book_copies (candidate_id, is_primary, book_format, note) "
            "VALUES (?, 0, 'ebook', 'Kindle copy')",
            (cand_identity,),
        )

        # 3. Ambiguous candidate matching two distinct reads -> MUST be skipped!
        _read_ambig_1 = _insert_read(
            con,
            title="Dune: Special Edition",
            author="Frank Herbert",
            isbn="9780441172719",
            owned=0,
            book_format=None,
            shelf_location=None,
        )
        _read_ambig_2 = _insert_read(
            con,
            title="Dune",
            author="Frank Herbert",
            isbn="9780441172719",
            owned=0,
            book_format=None,
            shelf_location=None,
        )
        cand_ambig = _insert_candidate(
            con,
            title="Dune",
            author="Frank Herbert",
            isbn13="9780441172719",
            normalized_key="dune::frank herbert",
            status="read",
        )
        con.execute(
            "INSERT INTO book_copies (candidate_id, is_primary, book_format, note) "
            "VALUES (?, 1, 'print', 'Ambiguous copy')",
            (cand_ambig,),
        )

        # 4. Unmatched candidate (zero reads match) -> MUST be skipped!
        cand_unmatched = _insert_candidate(
            con,
            title="Nonexistent Read Book",
            author="Unknown Author",
            normalized_key="nonexistent read book::unknown author",
            status="read",
        )
        con.execute(
            "INSERT INTO book_copies (candidate_id, is_primary, book_format, note) "
            "VALUES (?, 1, 'print', 'Orphan candidate copy')",
            (cand_unmatched,),
        )

        assert con.execute("SELECT max(version) FROM schema_migrations").fetchone()[0] == 85
        source_id = con.execute(
            "INSERT INTO sources(name, url, kind) VALUES(?,?,?)",
            ("Upgrade Feed", "https://feed.example.org/rss.xml", "rss"),
        ).lastrowid
        con.execute("INSERT INTO source_fetch_state VALUES(?,?)", (source_id, "{}"))

    monkeypatch.setattr(db_module, "MIGRATIONS", MIGRATIONS)
    initialize(seed_demo=False)
    initialize(seed_demo=False)

    with connect() as con:
        assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert not con.execute("PRAGMA foreign_key_check").fetchall()
        assert con.execute(
            "SELECT state FROM source_fetch_state WHERE source_id=?", (source_id,)
        ).fetchone()[0] == "{}"
        _assert_read_enrichment_intact(con, read_identity, expected_isbn="9780593135204")
        applied = con.execute(
            "SELECT 1 FROM schema_migrations WHERE version = ?",
            (STRANDED_BOOK_COPIES_BACKFILL_MIGRATION_VERSION,),
        ).fetchone()
        assert applied is not None

        # 1. Event-matched read kept its original primary, deduped duplicate, added distinct copy.
        ev_copies = con.execute(
            "SELECT candidate_id, read_id, is_primary, book_format, note "
            "FROM book_copies WHERE read_id=? ORDER BY is_primary DESC, id ASC",
            (read_event,),
        ).fetchall()
        assert [tuple(r) for r in ev_copies] == [
            (None, read_event, 1, "audiobook", "Existing read primary"),
            (None, read_event, 0, "print", "Recovered via event"),
        ]
        assert (
            con.execute(
                "SELECT COUNT(*) FROM book_copies WHERE candidate_id=?", (cand_event,)
            ).fetchone()[0]
            == 0
        )

        # 2. Identity-matched read received both copies, cleared candidate_id, synced scalars, kept isbn.
        id_copies = con.execute(
            "SELECT candidate_id, read_id, is_primary, book_format, note "
            "FROM book_copies WHERE read_id=? ORDER BY is_primary DESC, id ASC",
            (read_identity,),
        ).fetchall()
        assert [tuple(r) for r in id_copies] == [
            (None, read_identity, 1, "print", "Recovered via identity"),
            (None, read_identity, 0, "ebook", "Kindle copy"),
        ]
        id_read = con.execute(
            "SELECT owned, book_format, shelf_location, isbn FROM reads WHERE id=?",
            (read_identity,),
        ).fetchone()
        assert tuple(id_read) == (1, "print", "Office Shelf", "9780593135204")
        assert (
            con.execute(
                "SELECT COUNT(*) FROM book_copies WHERE candidate_id=?", (cand_identity,)
            ).fetchone()[0]
            == 0
        )

        # 3. Ambiguous candidate's copy left completely untouched.
        ambig_copies = con.execute(
            "SELECT candidate_id, read_id, note FROM book_copies WHERE candidate_id=?",
            (cand_ambig,),
        ).fetchall()
        assert [tuple(r) for r in ambig_copies] == [(cand_ambig, None, "Ambiguous copy")]

        # 4. Unmatched candidate's copy left completely untouched.
        unmatched_copies = con.execute(
            "SELECT candidate_id, read_id, note FROM book_copies WHERE candidate_id=?",
            (cand_unmatched,),
        ).fetchall()
        assert [tuple(r) for r in unmatched_copies] == [
            (cand_unmatched, None, "Orphan candidate copy")
        ]

    # Re-running the backfill helper directly is idempotent (no further reparenting).
    with transaction() as con:
        rerun_summary = backfill_stranded_book_copies_in_connection(con)
        assert rerun_summary["reparented_candidates"] == 0
        assert rerun_summary["reparented_copies"] == 0
        assert rerun_summary["skipped_ambiguous"] == 1
        assert rerun_summary["skipped_unmatched"] == 1


def test_backfill_migration_clean_database_is_noop_and_link_transfer_reports_book_copies():
    initialize(seed_demo=False)
    with transaction() as con:
        clean_summary = backfill_stranded_book_copies_in_connection(con)
        assert clean_summary == {
            "stranded_candidates": 0,
            "reparented_candidates": 0,
            "reparented_copies": 0,
            "skipped_unmatched": 0,
            "skipped_ambiguous": 0,
        }

        cid = _insert_candidate(
            con,
            title="Piranesi",
            author="Susanna Clarke",
            normalized_key="piranesi::susanna clarke",
            status="saved",
        )
        rid = _insert_read(
            con,
            title="Piranesi",
            author="Susanna Clarke",
            owned=0,
            book_format=None,
            shelf_location=None,
        )
        con.execute(
            "INSERT INTO book_copies (candidate_id, is_primary, book_format, note) "
            "VALUES (?, 1, 'print', 'First copy')",
            (cid,),
        )
        summary = transfer_book_links_in_connection(
            con,
            source_kind="candidate",
            source_id=cid,
            target_kind="read",
            target_id=rid,
        )
        assert summary["book_copies"] == 1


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


def test_copy_disposition_and_replacement_value_single_copy_and_restore():
    initialize(seed_demo=False)
    # Re-running initialize is idempotent with migration v90 applied.
    initialize(seed_demo=False)
    client = TestClient(app, headers=authenticated_headers())

    with transaction() as con:
        rid = _insert_read(
            con,
            title="The Left Hand of Darkness",
            author="Ursula K. Le Guin",
            owned=1,
            book_format="print",
            shelf_location="Living Room",
            purchase_price="$18.00",
            inventory_status="present",
            last_verified_at="2026-01-10",
        )

    # Create explicit primary copy with replacement value.
    create_res = client.post(
        f"/api/reading-history/{rid}/copies",
        json={
            "book_format": "print",
            "shelf_location": "Living Room",
            "purchase_price": "$18.00",
            "replacement_value": "$55.00",
            "is_primary": True,
        },
    )
    assert create_res.status_code == 200
    body = create_res.json()
    assert body["owned"] is True
    assert body["replacement_value"] == "$55.00"
    assert body["disposition_status"] is None
    # Materialized original + new primary = 2 copies; delete the non-primary so we test single-copy unhaul.
    copies = body["copies"]
    primary_copy = next(c for c in copies if c["is_primary"])
    for c in copies:
        if c["id"] != primary_copy["id"]:
            del_res = client.delete(f"/api/reading-history/{rid}/copies/{c['id']}")
            assert del_res.status_code == 200

    # Record unhaul on the sole copy -> owned becomes False, copy row preserved!
    unhaul_res = client.put(
        f"/api/reading-history/{rid}/copies/{primary_copy['id']}",
        json={
            "disposition_status": "sold",
            "deaccessioned_at": "2026-05-01",
            "disposal_proceeds": "$12.50",
            "note": "Sold to Powell's",
        },
    )
    assert unhaul_res.status_code == 200
    unhaul_body = unhaul_res.json()
    assert unhaul_body["owned"] is False
    assert unhaul_body["disposition_status"] == "sold"
    assert unhaul_body["deaccessioned_at"] == "2026-05-01"
    assert unhaul_body["disposal_proceeds"] == "$12.50"
    assert unhaul_body["inventory_status"] is None
    assert unhaul_body["last_verified_at"] is None
    assert unhaul_body["copy_count"] == 1
    assert len(unhaul_body["copies"]) == 1
    assert unhaul_body["copies"][0]["is_primary"] is False
    assert unhaul_body["copies"][0]["disposition_status"] == "sold"
    assert unhaul_body["copies"][0]["disposal_proceeds"] == "$12.50"
    assert unhaul_body["copies"][0]["replacement_value"] == "$55.00"

    # Promoting a deaccessioned copy is rejected with 400.
    bad_promote = client.post(
        f"/api/reading-history/{rid}/copies/{primary_copy['id']}/promote"
    )
    assert bad_promote.status_code == 400

    # Restoring the copy sets owned back to True and restores primary status.
    restore_res = client.put(
        f"/api/reading-history/{rid}/copies/{primary_copy['id']}",
        json={
            "disposition_status": None,
            "deaccessioned_at": None,
            "disposal_proceeds": None,
        },
    )
    assert restore_res.status_code == 200
    restore_body = restore_res.json()
    assert restore_body["owned"] is True
    assert restore_body["disposition_status"] is None
    assert restore_body["copies"][0]["is_primary"] is True


def test_unhauling_primary_on_multi_copy_book_promotes_oldest_active_and_keeps_owned():
    initialize(seed_demo=False)
    client = TestClient(app, headers=authenticated_headers())
    with transaction() as con:
        cid = _insert_candidate(
            con,
            title="Piranesi",
            author="Susanna Clarke",
            normalized_key="piranesi::susanna clarke",
            status="saved",
            owned=1,
            book_format="print",
            shelf_location="Shelf A",
            purchase_price="$24.00",
        )

    # Add second copy (ebook) -> materializes print primary + ebook secondary.
    add_res = client.post(
        f"/api/recommendations/{cid}/copies",
        json={
            "book_format": "ebook",
            "shelf_location": "Kindle",
            "purchase_price": "$11.99",
            "replacement_value": "$14.99",
        },
    )
    assert add_res.status_code == 200
    copies = add_res.json()["copies"]
    assert len(copies) == 2
    primary_print = next(c for c in copies if c["is_primary"])
    secondary_ebook = next(c for c in copies if not c["is_primary"])

    # Unhaul the primary print copy -> secondary ebook is promoted and owned stays True!
    unhaul_res = client.put(
        f"/api/recommendations/{cid}/copies/{primary_print['id']}",
        json={
            "disposition_status": "donated",
            "deaccessioned_at": "2026-06",
            "note": "Donated to library",
        },
    )
    assert unhaul_res.status_code == 200
    body = unhaul_res.json()
    assert body["owned"] is True
    assert body["book_format"] == "ebook"
    assert body["shelf_location"] == "Kindle"
    assert body["replacement_value"] == "$14.99"
    assert body["disposition_status"] is None
    assert body["copy_count"] == 2
    by_id = {c["id"]: c for c in body["copies"]}
    assert by_id[secondary_ebook["id"]]["is_primary"] is True
    assert by_id[primary_print["id"]]["is_primary"] is False
    assert by_id[primary_print["id"]]["disposition_status"] == "donated"


def test_copy_disposition_and_replacement_value_validation():
    initialize(seed_demo=False)
    client = TestClient(app, headers=authenticated_headers())
    with transaction() as con:
        rid = _insert_read(con, title="Dune", author="Frank Herbert", owned=1)

    # inventory_status remains restricted to present/missing.
    bad_inv = client.post(
        f"/api/reading-history/{rid}/copies",
        json={"inventory_status": "sold"},
    )
    assert bad_inv.status_code == 400

    # Invalid disposition_status is rejected.
    bad_disp = client.post(
        f"/api/reading-history/{rid}/copies",
        json={"disposition_status": "borrowed"},
    )
    assert bad_disp.status_code == 400

    # Invalid deaccessioned_at is rejected.
    bad_date = client.post(
        f"/api/reading-history/{rid}/copies",
        json={"disposition_status": "sold", "deaccessioned_at": "2026-02-30"},
    )
    assert bad_date.status_code == 400

    # Overlong replacement_value is rejected.
    bad_val = client.post(
        f"/api/reading-history/{rid}/copies",
        json={"replacement_value": "$" + "9" * 50},
    )
    assert bad_val.status_code == 400


def test_delimited_shelf_path_parsing_formatting_and_prefix_rewriting():
    import pytest

    from afterword_engine.shelf_acquisition import (
        format_shelf_location_path,
        matches_shelf_path_prefix,
        parse_shelf_location_path,
        rewrite_shelf_location_prefix,
    )

    assert parse_shelf_location_path("Living Room > Bookcase A > Shelf 2") == (
        "Living Room",
        "Bookcase A",
        "Shelf 2",
    )
    assert parse_shelf_location_path("Kindle") == ("Kindle",)
    assert parse_shelf_location_path("  Living Room >  Bookcase A > Shelf 2 > Row B ") == (
        "Living Room",
        "Bookcase A",
        "Shelf 2 > Row B",
    )
    assert parse_shelf_location_path("   >  >  ") == ()
    assert parse_shelf_location_path(None) == ()

    assert (
        format_shelf_location_path("Living Room", "Bookcase A", "Shelf 2")
        == "Living Room > Bookcase A > Shelf 2"
    )
    assert format_shelf_location_path("Kindle", "", None) == "Kindle"
    assert format_shelf_location_path("", None) is None

    assert matches_shelf_path_prefix(
        "Living Room > Bookcase A > Shelf 2", "living room"
    )
    assert matches_shelf_path_prefix(
        "Living Room > Bookcase A > Shelf 2", "Living Room > Bookcase A"
    )
    assert not matches_shelf_path_prefix(
        "Living Room Annex > Bookcase A", "Living Room"
    )

    assert (
        rewrite_shelf_location_prefix(
            "Office > Tall Case > Shelf 2",
            "Office > Tall Case",
            "Study > Tall Case",
        )
        == "Study > Tall Case > Shelf 2"
    )
    assert (
        rewrite_shelf_location_prefix(
            "Living Room > Bookcase A",
            "Office > Tall Case",
            "Study > Tall Case",
        )
        is None
    )
    with pytest.raises(ValueError, match="120 characters"):
        rewrite_shelf_location_prefix(
            "Office > Tall Case > Shelf 2",
            "Office > Tall Case",
            "Study > " + "Z" * 108,
        )

