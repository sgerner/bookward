"""Tests for read-only unified library search endpoint (GET /api/library/search)."""

from __future__ import annotations

import inspect

from fastapi.testclient import TestClient

from auth_helpers import authenticated_headers
from afterword_engine import profiles
from afterword_engine.database import connect, initialize
from afterword_engine.main import app
from afterword_engine.tenancy import profile_scope


def _seed_library_records(word: str = "solitude") -> dict[str, int]:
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
                f"Captures quiet {word} inside the endless House of statues.",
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
                f"Recommended for meditative {word} on winter evenings.",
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
                f"The Beauty of the House is immeasurable; its Kindness infinite in {word}.",
                "page",
                "17",
                "Favorite passage about stillness.",
                f'["{word}"]',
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
                f"Writes atmospheric {word} and labyrinthine worlds.",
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
                f"Signed hardcover kept on the {word} study shelf.",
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
                f"Books about {word} and slow reflection.",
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
                f"Pair with tea for a weekend of {word}.",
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


def test_library_search_ignores_case_beyond_ascii() -> None:
    initialize(seed_demo=False)
    profiles.initialize_auth()
    headers = authenticated_headers()
    with connect() as con:
        con.execute(
            "INSERT INTO reads (title, author, source) VALUES (?, ?, ?)",
            ("Germinal", "Émile Zola", "manual_history"),
        )
        con.execute(
            "INSERT INTO candidates (title, author, status, normalized_key) "
            "VALUES (?, ?, ?, ?)",
            ("ØSTERBRO NIGHTS", "Åsa Straße", "saved", "osterbro::asa"),
        )

    with TestClient(app) as client:
        for query, title in (
            ("émile", "Germinal"),
            ("ÉMILE", "Germinal"),
            ("østerbro", "ØSTERBRO NIGHTS"),
            ("STRASSE", "ØSTERBRO NIGHTS"),
        ):
            response = client.get(
                "/api/library/search", params={"q": query}, headers=headers
            )
            assert response.status_code == 200, response.text
            books = response.json()["groups"]["books"]["items"]
            assert [item["title"] for item in books] == [title], query


def test_library_search_runs_off_the_event_loop() -> None:
    # A plain function is dispatched to FastAPI's worker threadpool.
    route = next(
        route
        for route in app.routes
        if getattr(route, "path", "") == "/api/library/search"
    )
    assert not inspect.iscoroutinefunction(route.endpoint)


def test_library_search_never_returns_another_readers_records() -> None:
    initialize(seed_demo=False)
    profiles.initialize_auth()
    reader_a = authenticated_headers()
    _seed_library_records("solitude")

    other = profiles.create_account("search-reader-b", "Another-Valid-Pass-99!")
    profiles.update_password(other["id"], "Another-Valid-Pass-99!")
    session, _ = profiles.create_session(other["id"])
    reader_b = {"x-bookward-session": session}
    with profile_scope(other["profile_id"]):
        initialize(seed_demo=False)
        _seed_library_records("zanzibar")

    with TestClient(app) as client:
        for headers, own, theirs in (
            (reader_a, "solitude", "zanzibar"),
            (reader_b, "zanzibar", "solitude"),
        ):
            mine = client.get("/api/library/search", params={"q": own}, headers=headers)
            assert mine.status_code == 200, mine.text
            assert all(group["total"] for group in mine.json()["groups"].values())

            other_res = client.get(
                "/api/library/search", params={"q": theirs}, headers=headers
            )
            assert other_res.status_code == 200, other_res.text
            assert other_res.json()["total"] == 0
            assert not any(
                group["items"] for group in other_res.json()["groups"].values()
            )


def _insert_candidate_with_quality(
    con,
    *,
    title: str,
    status: str,
    key: str,
    quality_status: str | None,
) -> int:
    cur = con.execute(
        """
        INSERT INTO candidates (title, author, status, normalized_key)
        VALUES (?, ?, ?, ?)
        """,
        (title, "Test Author", status, key),
    )
    candidate_id = int(cur.lastrowid or 0)
    con.execute(
        "DELETE FROM candidate_quality WHERE candidate_id = ?",
        (candidate_id,),
    )
    if quality_status is not None:
        con.execute(
            """
            INSERT INTO candidate_quality (candidate_id, quality_status)
            VALUES (?, ?)
            """,
            (candidate_id, quality_status),
        )
    return candidate_id


def test_library_search_excludes_hidden_duplicate_and_unaccepted_candidates() -> None:
    initialize(seed_demo=False)
    profiles.initialize_auth()
    headers = authenticated_headers()

    with connect() as con:
        read_cur = con.execute(
            """
            INSERT INTO reads (title, author, source)
            VALUES (?, ?, ?)
            """,
            ("Solstice Read", "Test Author", "manual_history"),
        )
        read_id = int(read_cur.lastrowid or 0)

        # Visible candidates (shortlist/decisions work without candidate_quality rows;
        # recommended/new require quality_status='accepted').
        saved_id = _insert_candidate_with_quality(
            con, title="Solstice Saved", status="saved", key="solstice::saved", quality_status=None
        )
        imported_id = _insert_candidate_with_quality(
            con, title="Solstice Imported", status="imported", key="solstice::imported", quality_status=None
        )
        maybe_later_id = _insert_candidate_with_quality(
            con, title="Solstice Snoozed", status="maybe_later", key="solstice::maybe_later", quality_status=None
        )
        rejected_id = _insert_candidate_with_quality(
            con, title="Solstice Rejected", status="rejected", key="solstice::rejected", quality_status=None
        )
        dnf_id = _insert_candidate_with_quality(
            con, title="Solstice DNF", status="dnf", key="solstice::dnf", quality_status=None
        )
        rec_accepted_id = _insert_candidate_with_quality(
            con, title="Solstice Recommended", status="recommended", key="solstice::rec_ok", quality_status="accepted"
        )
        new_accepted_id = _insert_candidate_with_quality(
            con, title="Solstice New", status="new", key="solstice::new_ok", quality_status="accepted"
        )

        # Excluded candidates (duplicate read, hidden, checked, and non-accepted discover rows).
        _insert_candidate_with_quality(
            con, title="Solstice Read", status="read", key="solstice::read_dup", quality_status="accepted"
        )
        _insert_candidate_with_quality(
            con, title="Solstice Hidden", status="hidden", key="solstice::hidden", quality_status="accepted"
        )
        _insert_candidate_with_quality(
            con, title="Solstice Checked", status="checked", key="solstice::checked", quality_status="accepted"
        )
        _insert_candidate_with_quality(
            con, title="Solstice Rec Pending", status="recommended", key="solstice::rec_pending", quality_status="pending"
        )
        _insert_candidate_with_quality(
            con, title="Solstice Rec Quarantine", status="recommended", key="solstice::rec_quarantine", quality_status="quarantine"
        )
        _insert_candidate_with_quality(
            con, title="Solstice Rec Rejected", status="recommended", key="solstice::rec_rejected", quality_status="rejected"
        )
        _insert_candidate_with_quality(
            con, title="Solstice Rec Missing Quality", status="recommended", key="solstice::rec_none", quality_status=None
        )
        _insert_candidate_with_quality(
            con, title="Solstice New Quarantine", status="new", key="solstice::new_quarantine", quality_status="quarantine"
        )
        _insert_candidate_with_quality(
            con, title="Solstice New Missing Quality", status="new", key="solstice::new_none", quality_status=None
        )
        con.commit()

    with TestClient(app) as client:
        res = client.get(
            "/api/library/search",
            params={"q": "solstice", "types": "books", "limit": "20"},
            headers=headers,
        )
        assert res.status_code == 200, res.text
        body = res.json()

    books = body["groups"]["books"]
    assert books["total"] == 8
    assert body["total"] == 8

    items_by_key = {(item["kind"], item["id"]): item for item in books["items"]}
    expected_keys = {
        ("read", read_id),
        ("candidate", saved_id),
        ("candidate", imported_id),
        ("candidate", maybe_later_id),
        ("candidate", rejected_id),
        ("candidate", dnf_id),
        ("candidate", rec_accepted_id),
        ("candidate", new_accepted_id),
    }
    assert set(items_by_key) == expected_keys

    assert items_by_key[("candidate", saved_id)]["target"] == {
        "view": "saved",
        "candidate_id": saved_id,
        "open_details": True,
    }
    assert items_by_key[("candidate", imported_id)]["target"] == {
        "view": "saved",
        "candidate_id": imported_id,
        "open_details": True,
    }
    assert items_by_key[("candidate", maybe_later_id)]["target"] == {
        "view": "decisions",
        "decision_filter": "waiting",
        "candidate_id": maybe_later_id,
        "open_details": True,
    }
    assert items_by_key[("candidate", rejected_id)]["target"] == {
        "view": "decisions",
        "decision_filter": "rejected",
        "candidate_id": rejected_id,
        "open_details": True,
    }
    assert items_by_key[("candidate", dnf_id)]["target"] == {
        "view": "decisions",
        "decision_filter": "dnf",
        "candidate_id": dnf_id,
        "open_details": True,
    }
    assert items_by_key[("candidate", rec_accepted_id)]["target"] == {
        "view": "discover",
        "candidate_id": rec_accepted_id,
        "open_details": True,
    }
    assert items_by_key[("candidate", new_accepted_id)]["target"] == {
        "view": "discover",
        "candidate_id": new_accepted_id,
        "open_details": True,
    }


def test_library_search_filters_candidate_copy_notes_and_routes_waiting() -> None:
    initialize(seed_demo=False)
    profiles.initialize_auth()
    headers = authenticated_headers()

    with connect() as con:
        read_cur = con.execute(
            "INSERT INTO reads (title, author, source) VALUES (?, ?, ?)",
            ("Owned Read", "Test Author", "manual_history"),
        )
        read_id = int(read_cur.lastrowid or 0)

        read_copy_id = int(
            con.execute(
                "INSERT INTO book_copies (read_id, is_primary, book_format, note) VALUES (?, 1, 'print', ?)",
                (read_id, "Signed edition with embernote marginalia."),
            ).lastrowid
            or 0
        )
        unlinked_copy_id = int(
            con.execute(
                "INSERT INTO book_copies (is_primary, book_format, note) VALUES (0, 'print', ?)",
                ("Unlinked embernote shelf card.",),
            ).lastrowid
            or 0
        )

        maybe_later_id = _insert_candidate_with_quality(
            con, title="Snoozed Book", status="maybe_later", key="embernote::maybe_later", quality_status=None
        )
        maybe_later_copy_id = int(
            con.execute(
                "INSERT INTO book_copies (candidate_id, is_primary, book_format, note) VALUES (?, 1, 'print', ?)",
                (maybe_later_id, "Waiting copy embernote reminder."),
            ).lastrowid
            or 0
        )

        rec_ok_id = _insert_candidate_with_quality(
            con, title="Discover Book", status="recommended", key="embernote::rec_ok", quality_status="accepted"
        )
        rec_ok_copy_id = int(
            con.execute(
                "INSERT INTO book_copies (candidate_id, is_primary, book_format, note) VALUES (?, 1, 'ebook', ?)",
                (rec_ok_id, "Accepted discover embernote copy."),
            ).lastrowid
            or 0
        )

        # Excluded candidate-linked copy notes
        for suffix, status, quality in (
            ("read", "read", "accepted"),
            ("hidden", "hidden", "accepted"),
            ("checked", "checked", "accepted"),
            ("quarantine", "recommended", "quarantine"),
            ("pending", "new", "pending"),
        ):
            hidden_cand_id = _insert_candidate_with_quality(
                con,
                title=f"Leaked {suffix}",
                status=status,
                key=f"embernote::{suffix}",
                quality_status=quality,
            )
            con.execute(
                "INSERT INTO book_copies (candidate_id, is_primary, book_format, note) VALUES (?, 1, 'print', ?)",
                (hidden_cand_id, f"Should not leak embernote {suffix}."),
            )
        con.commit()

    with TestClient(app) as client:
        res = client.get(
            "/api/library/search",
            params={"q": "embernote", "types": "notes"},
            headers=headers,
        )
        assert res.status_code == 200, res.text
        body = res.json()

    notes = body["groups"]["notes"]
    assert notes["total"] == 4
    assert body["total"] == 4

    by_id = {item["id"]: item for item in notes["items"]}
    assert set(by_id) == {read_copy_id, unlinked_copy_id, maybe_later_copy_id, rec_ok_copy_id}
    assert by_id[read_copy_id]["target"] == {
        "view": "decisions",
        "decision_filter": "read",
        "read_id": read_id,
        "open_details": False,
    }
    assert by_id[unlinked_copy_id]["target"] == {
        "view": "decisions",
        "decision_filter": "read",
        "open_details": False,
    }
    assert by_id[maybe_later_copy_id]["target"] == {
        "view": "decisions",
        "decision_filter": "waiting",
        "candidate_id": maybe_later_id,
        "open_details": True,
    }
    assert by_id[rec_ok_copy_id]["target"] == {
        "view": "discover",
        "candidate_id": rec_ok_id,
        "open_details": True,
    }


def test_library_search_filters_hidden_and_read_candidate_list_item_notes() -> None:
    initialize(seed_demo=False)
    profiles.initialize_auth()
    headers = authenticated_headers()

    with connect() as con:
        read_cur = con.execute(
            "INSERT INTO reads (title, author, source) VALUES (?, ?, ?)",
            ("Owned Book", "Test Author", "manual_history"),
        )
        read_id = int(read_cur.lastrowid or 0)

        list_cur = con.execute(
            "INSERT INTO custom_lists (name) VALUES (?)",
            ("Private Notes Test",),
        )
        list_id = int(list_cur.lastrowid or 0)

        saved_id = _insert_candidate_with_quality(
            con,
            title="Visible Saved Book",
            status="saved",
            key="listsecret::saved",
            quality_status=None,
        )
        recommended_id = _insert_candidate_with_quality(
            con,
            title="Visible Discover Book",
            status="recommended",
            key="listsecret::recommended",
            quality_status="accepted",
        )
        hidden_id = _insert_candidate_with_quality(
            con,
            title="Hidden Candidate",
            status="hidden",
            key="listsecret::hidden",
            quality_status="accepted",
        )
        read_candidate_id = _insert_candidate_with_quality(
            con,
            title="Read Candidate",
            status="read",
            key="listsecret::read",
            quality_status="accepted",
        )

        list_item_ids: dict[str, int] = {}
        for position, key, candidate_id, item_read_id in (
            (1, "saved", saved_id, None),
            (2, "recommended", recommended_id, None),
            (3, "hidden", hidden_id, None),
            (4, "read_candidate", read_candidate_id, None),
            (5, "read_item", None, read_id),
        ):
            item_cur = con.execute(
                "INSERT INTO custom_list_items (list_id, candidate_id, read_id, position, note) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    list_id,
                    candidate_id,
                    item_read_id,
                    position,
                    f"listsecret {key} item note",
                ),
            )
            list_item_ids[key] = int(item_cur.lastrowid or 0)
        con.commit()

    with TestClient(app) as client:
        res = client.get(
            "/api/library/search",
            params={"q": "listsecret", "types": "lists"},
            headers=headers,
        )
        assert res.status_code == 200, res.text
        body = res.json()

    lists = body["groups"]["lists"]
    assert lists["total"] == 3
    assert body["total"] == 3
    items_by_id = {item["id"]: item for item in lists["items"]}
    assert set(items_by_id) == {
        list_item_ids["saved"],
        list_item_ids["recommended"],
        list_item_ids["read_item"],
    }
    assert items_by_id[list_item_ids["saved"]]["kind"] == "custom_list_item"
    assert items_by_id[list_item_ids["recommended"]]["kind"] == "custom_list_item"
    assert items_by_id[list_item_ids["read_item"]]["target"] == {
        "view": "saved",
        "list_id": list_id,
        "open_details": False,
        "read_id": read_id,
    }

