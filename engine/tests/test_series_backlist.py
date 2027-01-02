"""Tests for on-demand cached Open Library series backlist lookup and shortlisting."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from afterword_engine import openlibrary_author_backlist as ol_backlist
from afterword_engine.database import connect, initialize
from afterword_engine.main import app
from tests.auth_helpers import authenticated_headers


@pytest.fixture(autouse=True)
def _init_db():
    initialize(seed_demo=False)


def _insert_source(con, name: str = "Feed A", *, enabled: int = 1) -> int:
    cur = con.execute(
        "INSERT INTO sources(name, url, enabled) VALUES (?, ?, ?)",
        (name, f"https://example.com/{name.lower().replace(' ', '-')}.xml", enabled),
    )
    return int(cur.lastrowid)


def _insert_candidate(
    con,
    *,
    source_id: int,
    title: str,
    author: str,
    status: str = "recommended",
    work_id: str = "",
    quality_status: str = "accepted",
    genres: str = "[]",
) -> int:
    normalized_key = f"{title.lower()}::{author.lower()}"
    cur = con.execute(
        "INSERT INTO candidates("
        "source_id, title, author, description, genres, explanation, "
        "release_date, date_kind, score, status, normalized_key"
        ") VALUES (?, ?, ?, '', ?, '[]', '2020-01-01', 'publication', 85.0, ?, ?)",
        (source_id, title, author, genres, status, normalized_key),
    )
    cand_id = int(cur.lastrowid)
    con.execute(
        "INSERT OR REPLACE INTO candidate_quality("
        "candidate_id, quality_status, flags_json, openlibrary_work_id"
        ") VALUES (?, ?, '[]', ?)",
        (cand_id, quality_status, work_id),
    )
    return cand_id


def test_series_backlist_orders_filters_annotates_gaps_and_caches():
    with connect() as con:
        source_id = _insert_source(con)
        # User has read #1 and #3 -> #2 is missing.
        con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source, openlibrary_work_id) "
            "VALUES (?, ?, ?, ?, 'manual', ?)",
            (
                "Gideon the Ninth (The Locked Tomb, #1)",
                "Tamsyn Muir",
                5.0,
                "2024-01-10",
                "/works/OL201W",
            ),
        )
        con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source, openlibrary_work_id) "
            "VALUES (?, ?, ?, ?, 'manual', ?)",
            (
                "Nona the Ninth (The Locked Tomb, #3)",
                "Tamsyn Muir",
                4.5,
                "2024-02-10",
                "/works/OL203W",
            ),
        )
        shortlist_id = _insert_candidate(
            con,
            source_id=source_id,
            title="Alecto the Ninth (The Locked Tomb, #4)",
            author="Tamsyn Muir",
            status="saved",
            work_id="/works/OL204W",
        )
        discover_id = _insert_candidate(
            con,
            source_id=source_id,
            title="As Yet Unsent (The Locked Tomb, #2.5)",
            author="Tamsyn Muir",
            status="recommended",
            work_id="/works/OL2025W",
        )
        past_id = _insert_candidate(
            con,
            source_id=source_id,
            title="The Mysterious Study of Doctor Sex (The Locked Tomb, #0.5)",
            author="Tamsyn Muir",
            status="rejected",
            work_id="/works/OL2005W",
        )

    with respx.mock(assert_all_called=True) as router:
        search_route = router.get("https://openlibrary.org/search.json").mock(
            return_value=httpx.Response(
                200,
                json={
                    "numFound": 10,
                    "docs": [
                        # Unordered installments:
                        {
                            "key": "/works/OL203W",
                            "title": "Nona the Ninth (The Locked Tomb, #3)",
                            "author_name": ["Tamsyn Muir"],
                            "first_publish_year": 2022,
                        },
                        {
                            "key": "/works/OL202W",
                            "title": "Harrow the Ninth",
                            "author_name": ["Tamsyn Muir"],
                            "first_publish_year": 2020,
                            "subject": ["series:The Locked Tomb #2"],
                        },
                        {
                            "key": "/works/OL201W",
                            "title": "Gideon the Ninth (The Locked Tomb, #1)",
                            "author_name": ["Tamsyn Muir"],
                            "first_publish_year": 2019,
                        },
                        {
                            "key": "/works/OL204W",
                            "title": "Alecto the Ninth (The Locked Tomb, #4)",
                            "author_name": ["Tamsyn Muir"],
                            "first_publish_year": 2026,
                        },
                        {
                            "key": "/works/OL2025W",
                            "title": "As Yet Unsent (The Locked Tomb, #2.5)",
                            "author_name": ["Tamsyn Muir"],
                            "first_publish_year": 2021,
                        },
                        {
                            "key": "/works/OL2005W",
                            "title": "The Mysterious Study of Doctor Sex (The Locked Tomb, #0.5)",
                            "author_name": ["Tamsyn Muir"],
                            "first_publish_year": 2020,
                        },
                        # Unnumbered series work sorted after numbered works by publication year:
                        {
                            "key": "/works/OL299W",
                            "title": "Locked Tomb Companion",
                            "author_name": ["Tamsyn Muir"],
                            "first_publish_year": 2025,
                            "subject": ["series:The Locked Tomb"],
                        },
                        # Partial split edition -> must be excluded:
                        {
                            "key": "/works/OL290W",
                            "title": "Harrow the Ninth: Part 1 of 2 (The Locked Tomb, #2)",
                            "author_name": ["Tamsyn Muir"],
                            "first_publish_year": 2020,
                        },
                        # Mismatched series -> must be excluded:
                        {
                            "key": "/works/OL291W",
                            "title": "Other Book (Different Series, #2)",
                            "author_name": ["Tamsyn Muir"],
                            "first_publish_year": 2020,
                            "subject": ["series:The Locked Tomb #2"],
                        },
                        # Conflicting volume label -> must be excluded:
                        {
                            "key": "/works/OL292W",
                            "title": "Conflicting Entry (The Locked Tomb, #2)",
                            "author_name": ["Tamsyn Muir"],
                            "first_publish_year": 2020,
                            "subject": ["series:The Locked Tomb #5"],
                        },
                    ],
                },
            )
        )

        with TestClient(app) as client:
            headers = authenticated_headers()
            res = client.get(
                "/api/series/backlist",
                params={
                    "series": "The Locked Tomb",
                    "key": "the locked tomb",
                    "author": "Tamsyn Muir",
                    "offset": 0,
                    "limit": 20,
                },
                headers=headers,
            )
            assert res.status_code == 200
            data = res.json()
            assert data["status"] == "ok"
            assert data["series"] == "The Locked Tomb"
            assert data["canonical_key"] == "the locked tomb"
            assert data["author"] == "Tamsyn Muir"
            assert data["missing_volumes"] == ["2"]
            assert data["cached"] is False
            assert data["unread_count"] == 2  # Harrow (#2) and Companion (unnumbered)

            # Verify volume ordering: 0.5, 1, 2, 2.5, 3, 4, then unnumbered.
            assert [w["work_id"] for w in data["works"]] == [
                "/works/OL2005W",
                "/works/OL201W",
                "/works/OL202W",
                "/works/OL2025W",
                "/works/OL203W",
                "/works/OL204W",
                "/works/OL299W",
            ]
            by_work = {item["work_id"]: item for item in data["works"]}
            assert by_work["/works/OL2005W"]["local_status"] == "past_decisions"
            assert by_work["/works/OL2005W"]["local_candidate_id"] == past_id
            assert by_work["/works/OL2005W"]["series_role"] == "novella"
            assert by_work["/works/OL201W"]["local_status"] == "read"
            assert by_work["/works/OL201W"]["fills_missing_volume"] is False
            assert by_work["/works/OL202W"]["local_status"] == "unread"
            assert by_work["/works/OL202W"]["series_volume"] == "2"
            assert by_work["/works/OL202W"]["series_role"] == "core"
            assert by_work["/works/OL202W"]["fills_missing_volume"] is True
            assert by_work["/works/OL2025W"]["local_status"] == "discover"
            assert by_work["/works/OL2025W"]["local_candidate_id"] == discover_id
            assert by_work["/works/OL203W"]["local_status"] == "read"
            assert by_work["/works/OL204W"]["local_status"] == "shortlist"
            assert by_work["/works/OL204W"]["local_candidate_id"] == shortlist_id
            assert by_work["/works/OL299W"]["series_volume"] is None
            assert by_work["/works/OL299W"]["fills_missing_volume"] is False

            # Repeat call uses series-prefixed cache with zero extra HTTP requests.
            cached_res = client.get(
                "/api/series/backlist",
                params={
                    "series": "The Locked Tomb",
                    "key": "the locked tomb",
                    "author": "Tamsyn Muir",
                    "offset": 0,
                    "limit": 20,
                },
                headers=headers,
            )
            assert cached_res.status_code == 200
            assert cached_res.json()["cached"] is True
            assert search_route.call_count == 1

            with connect() as con:
                cache_keys = [
                    str(r["cache_key"])
                    for r in con.execute(
                        "SELECT cache_key FROM openlibrary_author_backlist_cache"
                    ).fetchall()
                ]
            assert any(k.startswith("series:the locked tomb:") for k in cache_keys)


def test_series_backlist_pagination_and_ttl_expiry():
    with respx.mock(assert_all_called=True) as router:
        search_route = router.get("https://openlibrary.org/search.json").mock(
            side_effect=[
                httpx.Response(
                    200,
                    json={
                        "numFound": 3,
                        "docs": [
                            {
                                "key": "/works/OL301W",
                                "title": "The Fifth Season (The Broken Earth, #1)",
                                "author_name": ["N. K. Jemisin"],
                                "first_publish_year": 2015,
                            },
                            {
                                "key": "/works/OL302W",
                                "title": "The Obelisk Gate (The Broken Earth, #2)",
                                "author_name": ["N. K. Jemisin"],
                                "first_publish_year": 2016,
                            },
                        ],
                    },
                ),
                httpx.Response(
                    200,
                    json={
                        "numFound": 3,
                        "docs": [
                            {
                                "key": "/works/OL303W",
                                "title": "The Stone Sky (The Broken Earth, #3)",
                                "author_name": ["N. K. Jemisin"],
                                "first_publish_year": 2017,
                            },
                        ],
                    },
                ),
                # Third call after TTL expiry on page 1:
                httpx.Response(
                    200,
                    json={
                        "numFound": 3,
                        "docs": [
                            {
                                "key": "/works/OL301W",
                                "title": "The Fifth Season (The Broken Earth, #1)",
                                "author_name": ["N. K. Jemisin"],
                                "first_publish_year": 2015,
                            },
                        ],
                    },
                ),
            ]
        )

        with TestClient(app) as client:
            headers = authenticated_headers()
            page1 = client.get(
                "/api/series/backlist",
                params={"series": "The Broken Earth", "offset": 0, "limit": 2},
                headers=headers,
            )
            assert page1.status_code == 200
            p1 = page1.json()
            assert p1["has_more"] is True
            assert p1["next_offset"] == 2
            assert len(p1["works"]) == 2

            page2 = client.get(
                "/api/series/backlist",
                params={"series": "The Broken Earth", "offset": 2, "limit": 2},
                headers=headers,
            )
            assert page2.status_code == 200
            p2 = page2.json()
            assert p2["has_more"] is False
            assert p2["next_offset"] is None
            assert [w["work_id"] for w in p2["works"]] == ["/works/OL303W"]

            # Expire page 1 cache entry and verify Open Library is called again.
            expired_at = ol_backlist._format_timestamp(
                datetime.now(UTC) - timedelta(seconds=60)
            )
            with connect() as con:
                con.execute(
                    "UPDATE openlibrary_author_backlist_cache SET expires_at=? "
                    "WHERE cache_key LIKE 'series:broken earth:%offset:0:%' "
                    "OR cache_key LIKE 'series:the broken earth:%offset:0:%'",
                    (expired_at,),
                )
                con.commit()

            refreshed = client.get(
                "/api/series/backlist",
                params={"series": "The Broken Earth", "offset": 0, "limit": 2},
                headers=headers,
            )
            assert refreshed.status_code == 200
            assert refreshed.json()["cached"] is False
            assert search_route.call_count == 3


def test_series_backlist_validation_empty_and_upstream_error():
    with TestClient(app) as client:
        headers = authenticated_headers()
        missing = client.get("/api/series/backlist", headers=headers)
        assert missing.status_code == 400

        too_long = client.get(
            "/api/series/backlist",
            params={"series": "a" * 257},
            headers=headers,
        )
        assert too_long.status_code == 400

    with respx.mock(assert_all_called=True) as router:
        router.get("https://openlibrary.org/search.json").mock(
            return_value=httpx.Response(503)
        )
        with TestClient(app) as client:
            headers = authenticated_headers()
            err = client.get(
                "/api/series/backlist",
                params={"series": "Outage Series"},
                headers=headers,
            )
            assert err.status_code == 502

    with respx.mock(assert_all_called=True) as router:
        empty_route = router.get("https://openlibrary.org/search.json").mock(
            return_value=httpx.Response(200, json={"numFound": 0, "docs": []})
        )
        with TestClient(app) as client:
            headers = authenticated_headers()
            empty = client.get(
                "/api/series/backlist",
                params={"series": "Niche Unknown Series"},
                headers=headers,
            )
            assert empty.status_code == 200
            assert empty.json()["status"] == "not_found"
            assert empty.json()["works"] == []

            # Miss is cached.
            empty_again = client.get(
                "/api/series/backlist",
                params={"series": "Niche Unknown Series"},
                headers=headers,
            )
            assert empty_again.status_code == 200
            assert empty_again.json()["cached"] is True
            assert empty_route.call_count == 1


def test_series_backlist_shortlist_deduplicates_updates_started_series_and_undoes():
    with connect() as con:
        con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source, openlibrary_work_id) "
            "VALUES (?, ?, ?, ?, 'manual', ?)",
            (
                "Gideon the Ninth (The Locked Tomb, #1)",
                "Tamsyn Muir",
                5.0,
                "2024-01-10",
                "/works/OL201W",
            ),
        )
        con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source, openlibrary_work_id) "
            "VALUES (?, ?, ?, ?, 'manual', ?)",
            (
                "Nona the Ninth (The Locked Tomb, #3)",
                "Tamsyn Muir",
                4.5,
                "2024-02-10",
                "/works/OL203W",
            ),
        )

    with TestClient(app) as client:
        headers = authenticated_headers()

        # Already read -> HTTP 409.
        conflict = client.post(
            "/api/series/backlist/shortlist",
            json={
                "title": "Gideon the Ninth (The Locked Tomb, #1)",
                "author": "Tamsyn Muir",
                "work_id": "/works/OL201W",
                "first_publication_year": 2019,
                "series_name": "The Locked Tomb",
                "series_volume": "1",
            },
            headers=headers,
        )
        assert conflict.status_code == 409

        # Shortlist missing #2 (title without series marker; series_name + series_volume passed).
        shortlist_res = client.post(
            "/api/series/backlist/shortlist",
            json={
                "title": "Harrow the Ninth",
                "author": "Tamsyn Muir",
                "work_id": "/works/OL202W",
                "first_publication_year": 2020,
                "series_name": "The Locked Tomb",
                "series_volume": "2",
            },
            headers=headers,
        )
        assert shortlist_res.status_code == 200
        body = shortlist_res.json()
        assert body["already_shortlisted"] is False
        cand_id = body["candidate"]["id"]
        decision_id = body["decision_id"]
        assert isinstance(decision_id, int) and decision_id > 0

        # Started series now reflects shortlist_count == 1.
        started = client.get("/api/reading-history/started-series", headers=headers)
        assert started.status_code == 200
        locked_tomb = next(
            item
            for item in started.json()
            if item["series_key"] == "the locked tomb"
        )
        assert locked_tomb["shortlist_count"] == 1

        # Second shortlist of same work does not create a duplicate candidate row.
        dup_res = client.post(
            "/api/series/backlist/shortlist",
            json={
                "title": "Harrow the Ninth",
                "author": "Tamsyn Muir",
                "work_id": "/works/OL202W",
                "first_publication_year": 2020,
                "series_name": "The Locked Tomb",
                "series_volume": "2",
            },
            headers=headers,
        )
        assert dup_res.status_code == 200
        assert dup_res.json()["already_shortlisted"] is True
        assert dup_res.json()["candidate"]["id"] == cand_id
        with connect() as con:
            count = con.execute(
                "SELECT COUNT(*) AS cnt FROM candidates WHERE title = ?",
                ("Harrow the Ninth",),
            ).fetchone()["cnt"]
        assert count == 1

        # Undo via bulk-undo reverts decision and drops shortlist_count back to 0.
        undo_res = client.post(
            "/api/recommendations/bulk-undo",
            json={"decisions": [{"id": cand_id, "decision_id": decision_id}]},
            headers=headers,
        )
        assert undo_res.status_code == 200

        started_after_undo = client.get(
            "/api/reading-history/started-series", headers=headers
        )
        assert started_after_undo.status_code == 200
        locked_tomb_after = next(
            item
            for item in started_after_undo.json()
            if item["series_key"] == "the locked tomb"
        )
        assert locked_tomb_after["shortlist_count"] == 0


def test_series_backlist_uses_open_library_series_fields():
    """Real search docs carry `series_name`/`series_position`, rarely a `series:` tag."""

    def doc(work: int, title: str, names=None, positions=None):
        entry = {"key": f"/works/OL{work}W", "title": title, "author_name": ["Author"]}
        if names:
            entry["series_name"] = names
        if positions:
            entry["series_position"] = positions
        return entry

    docs = [
        doc(3, "Mort", ["Death", "Discworld"], ["1", "4"]),
        doc(1, "The Colour of Magic", ["Discworld"], ["1"]),
        doc(2, "A Short Tale", ["Discworld"], ["0.5"]),
        doc(4, "Box Set", ["Discworld"], ["1-3"]),
        doc(5, "Unnumbered", ["Discworld"]),
        doc(6, "Other Series", ["Long Earth"], ["1"]),
        doc(7, "No Series"),
    ]
    with respx.mock(assert_all_called=True) as router:
        route = router.get("https://openlibrary.org/search.json").mock(
            return_value=httpx.Response(200, json={"numFound": 7, "docs": docs})
        )
        with TestClient(app) as client:
            response = client.get(
                "/api/series/backlist",
                params={"series": "Discworld"},
                headers=authenticated_headers(),
            )

    assert "series_name,series_position" in route.calls[0].request.url.params["fields"]
    assert response.status_code == 200, response.text
    assert [
        (item["title"], item["series_volume"], item["series_role"])
        for item in response.json()["works"]
    ] == [
        ("A Short Tale", "0.5", "novella"),
        ("The Colour of Magic", "1", "core"),
        ("Box Set", "1-3", "omnibus"),
        ("Mort", "4", "core"),
        ("Unnumbered", None, None),
    ]
