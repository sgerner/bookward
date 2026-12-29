"""Tests for read-only unified library search endpoint (GET /api/library/search)."""

from __future__ import annotations

import inspect

from fastapi.testclient import TestClient

from auth_helpers import authenticated_headers
from afterword_engine import main as engine_main
from afterword_engine import profiles
from afterword_engine.database import connect, initialize
from afterword_engine.library_search import search_library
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


def _insert_source(
    con,
    *,
    name: str,
    url: str,
    enabled: int = 1,
) -> int:
    cur = con.execute(
        "INSERT INTO sources (name, url, enabled) VALUES (?, ?, ?)",
        (name, url, enabled),
    )
    return int(cur.lastrowid or 0)


def _insert_candidate_with_quality(
    con,
    *,
    title: str,
    status: str,
    key: str,
    quality_status: str | None,
    author: str = "Test Author",
    source_id: int | None = None,
    defer_until: str | None = None,
    score: float = 0.0,
) -> int:
    cur = con.execute(
        """
        INSERT INTO candidates (
            title, author, status, normalized_key, source_id, defer_until, score
        )
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (title, author, status, key, source_id, defer_until, score),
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
        enabled_source_id = _insert_source(
            con, name="Enabled Feed", url="https://example.com/enabled.xml", enabled=1
        )
        read_cur = con.execute(
            """
            INSERT INTO reads (title, author, source)
            VALUES (?, ?, ?)
            """,
            ("Solstice Read", "Test Author", "manual_history"),
        )
        read_id = int(read_cur.lastrowid or 0)

        # Visible candidates (shortlist/decisions work without candidate_quality rows;
        # recommended/new require quality_status='accepted' and an enabled source).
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
        con.execute(
            "INSERT INTO feedback (candidate_id, action) VALUES (?, 'reject')",
            (rejected_id,),
        )
        dnf_id = _insert_candidate_with_quality(
            con, title="Solstice DNF", status="dnf", key="solstice::dnf", quality_status=None
        )
        rec_accepted_id = _insert_candidate_with_quality(
            con,
            title="Solstice Recommended",
            status="recommended",
            key="solstice::rec_ok",
            quality_status="accepted",
            source_id=enabled_source_id,
        )
        new_accepted_id = _insert_candidate_with_quality(
            con,
            title="Solstice New",
            status="new",
            key="solstice::new_ok",
            quality_status="accepted",
            source_id=enabled_source_id,
        )

        # Excluded candidates (duplicate read, hidden, checked, and non-accepted discover rows).
        _insert_candidate_with_quality(
            con,
            title="Solstice Read",
            status="read",
            key="solstice::read_dup",
            quality_status="accepted",
            source_id=enabled_source_id,
        )
        _insert_candidate_with_quality(
            con,
            title="Solstice Hidden",
            status="hidden",
            key="solstice::hidden",
            quality_status="accepted",
            source_id=enabled_source_id,
        )
        _insert_candidate_with_quality(
            con,
            title="Solstice Checked",
            status="checked",
            key="solstice::checked",
            quality_status="accepted",
        )
        _insert_candidate_with_quality(
            con,
            title="Solstice Rec Pending",
            status="recommended",
            key="solstice::rec_pending",
            quality_status="pending",
            source_id=enabled_source_id,
        )
        _insert_candidate_with_quality(
            con,
            title="Solstice Rec Quarantine",
            status="recommended",
            key="solstice::rec_quarantine",
            quality_status="quarantine",
            source_id=enabled_source_id,
        )
        _insert_candidate_with_quality(
            con,
            title="Solstice Rec Rejected",
            status="recommended",
            key="solstice::rec_rejected",
            quality_status="rejected",
            source_id=enabled_source_id,
        )
        _insert_candidate_with_quality(
            con,
            title="Solstice Rec Missing Quality",
            status="recommended",
            key="solstice::rec_none",
            quality_status=None,
            source_id=enabled_source_id,
        )
        _insert_candidate_with_quality(
            con,
            title="Solstice New Quarantine",
            status="new",
            key="solstice::new_quarantine",
            quality_status="quarantine",
            source_id=enabled_source_id,
        )
        _insert_candidate_with_quality(
            con,
            title="Solstice New Missing Quality",
            status="new",
            key="solstice::new_none",
            quality_status=None,
            source_id=enabled_source_id,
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
        "decision_filter": "all",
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
        enabled_source_id = _insert_source(
            con, name="Enabled Feed", url="https://example.com/notes-enabled.xml", enabled=1
        )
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
                (maybe_later_id, "Untimed copy embernote reminder."),
            ).lastrowid
            or 0
        )

        rec_ok_id = _insert_candidate_with_quality(
            con,
            title="Discover Book",
            status="recommended",
            key="embernote::rec_ok",
            quality_status="accepted",
            source_id=enabled_source_id,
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
                source_id=enabled_source_id if status in ("recommended", "new") else None,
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
        "decision_filter": "all",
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
        enabled_source_id = _insert_source(
            con, name="Enabled Feed", url="https://example.com/lists-enabled.xml", enabled=1
        )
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
            source_id=enabled_source_id,
        )
        hidden_id = _insert_candidate_with_quality(
            con,
            title="Hidden Candidate",
            status="hidden",
            key="listsecret::hidden",
            quality_status="accepted",
            source_id=enabled_source_id,
        )
        read_candidate_id = _insert_candidate_with_quality(
            con,
            title="Read Candidate",
            status="read",
            key="listsecret::read",
            quality_status="accepted",
            source_id=enabled_source_id,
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


def test_library_search_excludes_disabled_source_candidates_across_books_notes_and_lists() -> None:
    initialize(seed_demo=False)
    profiles.initialize_auth()
    headers = authenticated_headers()

    with connect() as con:
        enabled_source_id = _insert_source(
            con, name="Active Feed", url="https://example.com/active.xml", enabled=1
        )
        disabled_source_id = _insert_source(
            con, name="Muted Feed", url="https://example.com/muted.xml", enabled=0
        )

        visible_id = _insert_candidate_with_quality(
            con,
            title="Lanterns of Glass",
            author="Clara Vance",
            status="recommended",
            key="lanterns of glass::clara vance",
            quality_status="accepted",
            source_id=enabled_source_id,
            score=82.0,
        )
        disabled_id = _insert_candidate_with_quality(
            con,
            title="Lanterns of Ash",
            author="Devon Hale",
            status="recommended",
            key="lanterns of ash::devon hale",
            quality_status="accepted",
            source_id=disabled_source_id,
            score=91.0,
        )

        visible_copy_id = int(
            con.execute(
                "INSERT INTO book_copies (candidate_id, is_primary, book_format, note) VALUES (?, 1, 'print', ?)",
                (visible_id, "Lanterns active copy note."),
            ).lastrowid
            or 0
        )
        con.execute(
            "INSERT INTO book_copies (candidate_id, is_primary, book_format, note) VALUES (?, 1, 'print', ?)",
            (disabled_id, "Lanterns disabled copy note."),
        )

        list_id = int(
            con.execute(
                "INSERT INTO custom_lists (name) VALUES (?)",
                ("Evening Shelf",),
            ).lastrowid
            or 0
        )
        visible_list_item_id = int(
            con.execute(
                "INSERT INTO custom_list_items (list_id, candidate_id, position, note) VALUES (?, ?, 1, ?)",
                (list_id, visible_id, "Lanterns active list note."),
            ).lastrowid
            or 0
        )
        con.execute(
            "INSERT INTO custom_list_items (list_id, candidate_id, position, note) VALUES (?, ?, 2, ?)",
            (list_id, disabled_id, "Lanterns disabled list note."),
        )
        con.commit()

    with TestClient(app) as client:
        res = client.get(
            "/api/library/search",
            params={"q": "lanterns", "types": "books,notes,lists"},
            headers=headers,
        )
        assert res.status_code == 200, res.text
        body = res.json()

    assert body["groups"]["books"]["total"] == 1
    assert [(i["kind"], i["id"]) for i in body["groups"]["books"]["items"]] == [
        ("candidate", visible_id)
    ]
    assert body["groups"]["notes"]["total"] == 1
    assert [i["id"] for i in body["groups"]["notes"]["items"]] == [visible_copy_id]
    assert body["groups"]["lists"]["total"] == 1
    assert [i["id"] for i in body["groups"]["lists"]["items"]] == [visible_list_item_id]
    assert body["total"] == 3


def test_library_search_excludes_read_shortlist_and_recommended_duplicates() -> None:
    initialize(seed_demo=False)
    profiles.initialize_auth()
    headers = authenticated_headers()

    with connect() as con:
        enabled_source_id = _insert_source(
            con, name="Primary Feed", url="https://example.com/dedup.xml", enabled=1
        )
        # 1) Already-read book + recommended duplicate
        read_id = int(
            con.execute(
                "INSERT INTO reads (title, author, source) VALUES (?, ?, ?)",
                ("Meridian Echo", "Nadia Lin", "manual_history"),
            ).lastrowid
            or 0
        )
        read_dup_cand_id = _insert_candidate_with_quality(
            con,
            title="Meridian Echo",
            author="Nadia Lin",
            status="recommended",
            key="meridian echo::nadia lin::dup",
            quality_status="accepted",
            source_id=enabled_source_id,
            score=95.0,
        )

        # 2) Shortlisted book + recommended duplicate
        shortlist_id = _insert_candidate_with_quality(
            con,
            title="Meridian Harbor",
            author="Owen Park",
            status="saved",
            key="meridian harbor::owen park",
            quality_status=None,
        )
        shortlist_dup_cand_id = _insert_candidate_with_quality(
            con,
            title="Meridian Harbor",
            author="Owen Park",
            status="recommended",
            key="meridian harbor::owen park::dup",
            quality_status="accepted",
            source_id=enabled_source_id,
            score=90.0,
        )

        # 3) Duplicate recommended editions (higher-ranked survives, lower-ranked hidden)
        top_rec_id = _insert_candidate_with_quality(
            con,
            title="Meridian Atlas",
            author="Sora Sato",
            status="recommended",
            key="meridian atlas::sora sato::ed1",
            quality_status="accepted",
            source_id=enabled_source_id,
            score=88.0,
        )
        lower_rec_dup_id = _insert_candidate_with_quality(
            con,
            title="Meridian Atlas",
            author="Sora Sato",
            status="recommended",
            key="meridian atlas::sora sato::ed2",
            quality_status="accepted",
            source_id=enabled_source_id,
            score=71.0,
        )

        # Seed copy notes and list items for both surviving and duplicate candidates
        list_id = int(
            con.execute(
                "INSERT INTO custom_lists (name) VALUES (?)",
                ("Dedup Audit",),
            ).lastrowid
            or 0
        )
        shortlist_copy_id = int(
            con.execute(
                "INSERT INTO book_copies (candidate_id, is_primary, book_format, note) VALUES (?, 1, 'print', ?)",
                (shortlist_id, "Meridian shortlist copy note."),
            ).lastrowid
            or 0
        )
        top_rec_copy_id = int(
            con.execute(
                "INSERT INTO book_copies (candidate_id, is_primary, book_format, note) VALUES (?, 1, 'print', ?)",
                (top_rec_id, "Meridian top recommended copy note."),
            ).lastrowid
            or 0
        )
        shortlist_list_item_id = int(
            con.execute(
                "INSERT INTO custom_list_items (list_id, candidate_id, position, note) VALUES (?, ?, 1, ?)",
                (list_id, shortlist_id, "Meridian shortlist list note."),
            ).lastrowid
            or 0
        )
        top_rec_list_item_id = int(
            con.execute(
                "INSERT INTO custom_list_items (list_id, candidate_id, position, note) VALUES (?, ?, 2, ?)",
                (list_id, top_rec_id, "Meridian top recommended list note."),
            ).lastrowid
            or 0
        )

        for position, dup_id in enumerate(
            (read_dup_cand_id, shortlist_dup_cand_id, lower_rec_dup_id),
            start=3,
        ):
            con.execute(
                "INSERT INTO book_copies (candidate_id, is_primary, book_format, note) VALUES (?, 1, 'print', ?)",
                (dup_id, f"Meridian leaked duplicate copy {position}."),
            )
            con.execute(
                "INSERT INTO custom_list_items (list_id, candidate_id, position, note) VALUES (?, ?, ?, ?)",
                (list_id, dup_id, position, f"Meridian leaked duplicate list {position}."),
            )
        con.commit()

    with TestClient(app) as client:
        res = client.get(
            "/api/library/search",
            params={"q": "meridian", "types": "books,notes,lists"},
            headers=headers,
        )
        assert res.status_code == 200, res.text
        body = res.json()

    assert body["groups"]["books"]["total"] == 3
    assert {(i["kind"], i["id"]) for i in body["groups"]["books"]["items"]} == {
        ("read", read_id),
        ("candidate", shortlist_id),
        ("candidate", top_rec_id),
    }
    assert body["groups"]["notes"]["total"] == 2
    assert {i["id"] for i in body["groups"]["notes"]["items"]} == {
        shortlist_copy_id,
        top_rec_copy_id,
    }
    assert body["groups"]["lists"]["total"] == 2
    assert {i["id"] for i in body["groups"]["lists"]["items"]} == {
        shortlist_list_item_id,
        top_rec_list_item_id,
    }
    assert body["total"] == 7


def test_library_search_routes_timed_untimed_maybe_later_and_held_series() -> None:
    initialize(seed_demo=False)
    profiles.initialize_auth()
    headers = authenticated_headers()

    with connect() as con:
        untimed_id = _insert_candidate_with_quality(
            con,
            title="Clockwork Untimed",
            author="Author A",
            status="maybe_later",
            key="clockwork::untimed",
            quality_status=None,
            defer_until=None,
        )
        timed_id = _insert_candidate_with_quality(
            con,
            title="Clockwork Timed",
            author="Author B",
            status="maybe_later",
            key="clockwork::timed",
            quality_status=None,
            defer_until="2027-03-15",
        )
        held_id = _insert_candidate_with_quality(
            con,
            title="Clockwork Held (Chronicle Cycle, #2)",
            author="Author C",
            status="saved",
            key="clockwork::held",
            quality_status=None,
        )
        con.execute(
            "INSERT INTO held_series (series_key, display_name) VALUES (?, ?)",
            ("chronicle cycle", "Chronicle Cycle"),
        )

        untimed_copy_id = int(
            con.execute(
                "INSERT INTO book_copies (candidate_id, is_primary, book_format, note) VALUES (?, 1, 'print', ?)",
                (untimed_id, "Clockwork untimed copy note."),
            ).lastrowid
            or 0
        )
        timed_copy_id = int(
            con.execute(
                "INSERT INTO book_copies (candidate_id, is_primary, book_format, note) VALUES (?, 1, 'print', ?)",
                (timed_id, "Clockwork timed copy note."),
            ).lastrowid
            or 0
        )
        held_copy_id = int(
            con.execute(
                "INSERT INTO book_copies (candidate_id, is_primary, book_format, note) VALUES (?, 1, 'print', ?)",
                (held_id, "Clockwork held-series copy note."),
            ).lastrowid
            or 0
        )
        con.commit()

    with TestClient(app) as client:
        res = client.get(
            "/api/library/search",
            params={"q": "clockwork", "types": "books,notes"},
            headers=headers,
        )
        assert res.status_code == 200, res.text
        body = res.json()

    books_by_id = {item["id"]: item for item in body["groups"]["books"]["items"]}
    assert set(books_by_id) == {untimed_id, timed_id, held_id}
    assert books_by_id[untimed_id]["target"] == {
        "view": "decisions",
        "decision_filter": "all",
        "candidate_id": untimed_id,
        "open_details": True,
    }
    assert books_by_id[timed_id]["target"] == {
        "view": "decisions",
        "decision_filter": "waiting",
        "candidate_id": timed_id,
        "open_details": True,
    }
    assert books_by_id[held_id]["target"] == {
        "view": "decisions",
        "decision_filter": "waiting",
        "candidate_id": held_id,
        "open_details": True,
    }

    notes_by_id = {item["id"]: item for item in body["groups"]["notes"]["items"]}
    assert set(notes_by_id) == {untimed_copy_id, timed_copy_id, held_copy_id}
    assert notes_by_id[untimed_copy_id]["target"] == {
        "view": "decisions",
        "decision_filter": "all",
        "candidate_id": untimed_id,
        "open_details": True,
    }
    assert notes_by_id[timed_copy_id]["target"] == {
        "view": "decisions",
        "decision_filter": "waiting",
        "candidate_id": timed_id,
        "open_details": True,
    }
    assert notes_by_id[held_copy_id]["target"] == {
        "view": "decisions",
        "decision_filter": "waiting",
        "candidate_id": held_id,
        "open_details": True,
    }


def test_library_search_quotes_only_skips_candidate_eligibility(monkeypatch) -> None:
    initialize(seed_demo=False)
    profiles.initialize_auth()
    headers = authenticated_headers()
    ids = _seed_library_records("solitude")

    def _fail_if_called(*args, **kwargs):
        raise AssertionError("Candidate eligibility should not run for quotes-only search")

    monkeypatch.setattr(engine_main, "_recommendation_identity_context", _fail_if_called)
    monkeypatch.setattr(engine_main, "_eligible_recommendation_rows", _fail_if_called)

    with TestClient(app) as client:
        res = client.get(
            "/api/library/search",
            params={"q": "solitude", "types": "quotes"},
            headers=headers,
        )
        assert res.status_code == 200, res.text
        body = res.json()

    assert body["groups"]["quotes"]["total"] == 1
    assert body["groups"]["quotes"]["items"][0]["id"] == ids["quote_id"]
    assert body["total"] == 1


def test_library_search_handles_large_allowed_candidate_id_sets() -> None:
    initialize(seed_demo=False)
    with connect() as con:
        target_id = _insert_candidate_with_quality(
            con,
            title="Astral Observatory",
            author="K. Mercer",
            status="saved",
            key="astral::mercer",
            quality_status=None,
        )
        con.commit()

        # Exceed SQLite's classic 999 bind parameter limit.
        large_allowed_ids = set(range(100_000, 102_500)) | {target_id}
        result = search_library(
            con,
            query="astral",
            types=("books",),
            allowed_candidate_ids=large_allowed_ids,
            waiting_candidate_ids=frozenset(),
        )

    assert result["groups"]["books"]["total"] == 1
    assert result["groups"]["books"]["items"][0]["id"] == target_id




def test_library_search_judges_only_matching_candidates(monkeypatch) -> None:
    initialize(seed_demo=False)
    profiles.initialize_auth()
    headers = authenticated_headers()
    with connect() as con:
        ids = {
            title: _insert_candidate_with_quality(
                con,
                title=title,
                author="K. Mercer",
                status="saved",
                key=f"{title.lower()}::mercer",
                quality_status=None,
            )
            for title in ("Astral Observatory", "Copy Noted", "List Noted", "Unrelated")
        }
        con.execute(
            "INSERT INTO book_copies (candidate_id, book_format, note) VALUES (?, 'print', 'astral spine')",
            (ids["Copy Noted"],),
        )
        list_id = con.execute("INSERT INTO custom_lists (name) VALUES ('Shelf')").lastrowid
        con.execute(
            "INSERT INTO custom_list_items (list_id, candidate_id, position, note) VALUES (?, ?, 1, 'astral pick')",
            (list_id, ids["List Noted"]),
        )
        con.commit()

    judged: list[set[int]] = []
    original = engine_main._eligible_recommendation_rows

    def _spy(*args, **kwargs):
        judged.append(set(kwargs["candidate_ids"]))
        return original(*args, **kwargs)

    monkeypatch.setattr(engine_main, "_eligible_recommendation_rows", _spy)

    with TestClient(app) as client:
        res = client.get("/api/library/search", params={"q": "astral"}, headers=headers)
        assert res.status_code == 200, res.text
        groups = res.json()["groups"]

    matching = {ids[t] for t in ("Astral Observatory", "Copy Noted", "List Noted")}
    assert judged and all(call == matching for call in judged)
    assert groups["books"]["total"] == 1
    assert groups["notes"]["total"] == 1
    assert groups["lists"]["total"] == 1
