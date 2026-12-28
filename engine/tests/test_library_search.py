"""Tests for read-only unified library search endpoint (GET /api/library/search)."""

from __future__ import annotations

from fastapi.testclient import TestClient

from auth_helpers import authenticated_headers
from afterword_engine import profiles
from afterword_engine.database import connect, initialize
from afterword_engine.main import app


def _seed_library_records() -> dict[str, int]:
    """Insert one searchable record in each of the seven library tables."""
    with connect() as con:
        read_cur = con.execute(
            """
            INSERT INTO reads (title, author, rating, review, source, tags)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                "Piranesi",
                "Susanna Clarke",
                5.0,
                "Captures quiet solitude inside the endless House of statues.",
                "manual_history",
                '["labyrinth"]',
            ),
        )
        read_id = int(read_cur.lastrowid or 0)

        cand_cur = con.execute(
            """
            INSERT INTO candidates (
                title, author, description, note, status, normalized_key
            )
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                "The Overstory",
                "Richard Powers",
                "Interlocking stories of people and trees.",
                "Recommended for meditative solitude on winter evenings.",
                "saved",
                "the overstory::richard powers",
            ),
        )
        candidate_id = int(cand_cur.lastrowid or 0)

        quote_cur = con.execute(
            """
            INSERT INTO book_quotes (
                read_id, quote_text, location_type, location_value, note, tags
            )
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                read_id,
                "The Beauty of the House is immeasurable; its Kindness infinite in solitude.",
                "page",
                "17",
                "Favorite passage about stillness.",
                '["solitude"]',
            ),
        )
        quote_id = int(quote_cur.lastrowid or 0)

        entity_cur = con.execute(
            """
            INSERT INTO entity_notes (entity_type, entity_key, display_name, note)
            VALUES (?, ?, ?, ?)
            """,
            (
                "author",
                "susanna clarke",
                "Susanna Clarke",
                "Writes atmospheric solitude and labyrinthine worlds.",
            ),
        )
        entity_note_id = int(entity_cur.lastrowid or 0)

        copy_cur = con.execute(
            """
            INSERT INTO book_copies (read_id, is_primary, book_format, note)
            VALUES (?, ?, ?, ?)
            """,
            (
                read_id,
                1,
                "print",
                "Signed hardcover kept on the solitude study shelf.",
            ),
        )
        copy_id = int(copy_cur.lastrowid or 0)

        list_cur = con.execute(
            """
            INSERT INTO custom_lists (name, description)
            VALUES (?, ?)
            """,
            (
                "Quiet Winter Reads",
                "Books about solitude and slow reflection.",
            ),
        )
        list_id = int(list_cur.lastrowid or 0)

        list_item_cur = con.execute(
            """
            INSERT INTO custom_list_items (list_id, candidate_id, position, note)
            VALUES (?, ?, ?, ?)
            """,
            (
                list_id,
                candidate_id,
                1,
                "Pair with tea for a weekend of solitude.",
            ),
        )
        list_item_id = int(list_item_cur.lastrowid or 0)
        con.commit()

    return {
        "read_id": read_id,
        "candidate_id": candidate_id,
        "quote_id": quote_id,
        "entity_note_id": entity_note_id,
        "copy_id": copy_id,
        "list_id": list_id,
        "list_item_id": list_item_id,
    }


def test_unified_library_search_matches_all_seven_tables_and_totals() -> None:
    initialize(seed_demo=False)
    profiles.initialize_auth()
    headers = authenticated_headers()
    ids = _seed_library_records()

    with TestClient(app) as client:
        res = client.get("/api/library/search", params={"q": "solitude"}, headers=headers)
        assert res.status_code == 200
        body = res.json()

    assert body["query"] == "solitude"
    assert body["min_query_length"] == 2
    assert body["total"] == 7

    books = body["groups"]["books"]
    assert books["total"] == 2
    book_kinds = {(item["kind"], item["id"]) for item in books["items"]}
    assert book_kinds == {("read", ids["read_id"]), ("candidate", ids["candidate_id"])}
    read_hit = next(item for item in books["items"] if item["kind"] == "read")
    assert read_hit["matched_field"] == "review"
    assert "solitude" in read_hit["snippet"].casefold()
    assert read_hit["target"] == {
        "view": "decisions",
        "decision_filter": "read",
        "read_id": ids["read_id"],
        "open_details": False,
    }
    cand_hit = next(item for item in books["items"] if item["kind"] == "candidate")
    assert cand_hit["matched_field"] == "note"
    assert cand_hit["target"] == {
        "view": "saved",
        "candidate_id": ids["candidate_id"],
        "open_details": True,
    }

    quotes = body["groups"]["quotes"]
    assert quotes["total"] == 1
    assert quotes["items"][0]["kind"] == "quote"
    assert quotes["items"][0]["id"] == ids["quote_id"]
    assert "p. 17" in quotes["items"][0]["subtitle"]
    assert quotes["items"][0]["target"]["read_id"] == ids["read_id"]

    notes = body["groups"]["notes"]
    assert notes["total"] == 2
    note_kinds = {(item["kind"], item["id"]) for item in notes["items"]}
    assert note_kinds == {
        ("entity_note", ids["entity_note_id"]),
        ("copy_note", ids["copy_id"]),
    }

    lists = body["groups"]["lists"]
    assert lists["total"] == 2
    list_kinds = {(item["kind"], item["id"]) for item in lists["items"]}
    assert list_kinds == {
        ("custom_list", ids["list_id"]),
        ("custom_list_item", ids["list_item_id"]),
    }


def test_unified_library_search_filters_types_and_bounds_limit() -> None:
    initialize(seed_demo=False)
    profiles.initialize_auth()
    headers = authenticated_headers()
    _seed_library_records()

    with TestClient(app) as client:
        # Filter to quotes and lists only
        res = client.get(
            "/api/library/search",
            params={"q": "solitude", "types": "quotes,lists"},
            headers=headers,
        )
        assert res.status_code == 200
        body = res.json()
        assert body["groups"]["books"] == {"items": [], "total": 0}
        assert body["groups"]["notes"] == {"items": [], "total": 0}
        assert body["groups"]["quotes"]["total"] == 1
        assert body["groups"]["lists"]["total"] == 2
        assert body["total"] == 3

        # Tight total limit distributes fairly across matching groups
        limited = client.get(
            "/api/library/search",
            params={"q": "solitude", "limit": "4"},
            headers=headers,
        )
        assert limited.status_code == 200
        limited_body = limited.json()
        returned_count = sum(
            len(limited_body["groups"][g]["items"])
            for g in ("books", "quotes", "notes", "lists")
        )
        assert returned_count == 4
        assert limited_body["total"] == 7
        for group_key in ("books", "quotes", "notes", "lists"):
            assert len(limited_body["groups"][group_key]["items"]) == 1


def test_unified_library_search_enforces_min_length_and_validates_params() -> None:
    initialize(seed_demo=False)
    profiles.initialize_auth()
    headers = authenticated_headers()
    _seed_library_records()

    with TestClient(app) as client:
        # Queries shorter than 2 trimmed characters return empty results without querying
        for short_q in ("", "   ", "s", " s "):
            res = client.get("/api/library/search", params={"q": short_q}, headers=headers)
            assert res.status_code == 200
            body = res.json()
            assert body["total"] == 0
            assert all(
                body["groups"][g] == {"items": [], "total": 0}
                for g in ("books", "quotes", "notes", "lists")
            )

        # Invalid limit returns 400
        for bad_limit in ("0", "-5", "51", "999", "abc"):
            res = client.get(
                "/api/library/search",
                params={"q": "solitude", "limit": bad_limit},
                headers=headers,
            )
            assert res.status_code == 400, f"Expected 400 for limit={bad_limit}"

        # Invalid types returns 400
        for bad_types in ("unknown", "books,invalid", "books,", ",quotes"):
            res = client.get(
                "/api/library/search",
                params={"q": "solitude", "types": bad_types},
                headers=headers,
            )
            assert res.status_code == 400, f"Expected 400 for types={bad_types}"


def test_unified_library_search_escapes_sql_like_wildcards() -> None:
    initialize(seed_demo=False)
    profiles.initialize_auth()
    headers = authenticated_headers()
    with connect() as con:
        con.execute(
            """
            INSERT INTO reads (title, author, review, source)
            VALUES (?, ?, ?, ?)
            """,
            (
                "Literal Wildcards",
                "Test Author",
                "Rated 100% under_score and back\\slash.",
                "manual_history",
            ),
        )
        con.execute(
            """
            INSERT INTO reads (title, author, review, source)
            VALUES (?, ?, ?, ?)
            """,
            (
                "Unrelated Book",
                "Another Author",
                "Rated 1000 underXscore and plain text.",
                "manual_history",
            ),
        )
        con.commit()

    with TestClient(app) as client:
        for literal_term in ("100%", "under_score", "back\\slash"):
            res = client.get(
                "/api/library/search",
                params={"q": literal_term},
                headers=headers,
            )
            assert res.status_code == 200
            books = res.json()["groups"]["books"]
            assert books["total"] == 1
            assert books["items"][0]["title"] == "Literal Wildcards"
