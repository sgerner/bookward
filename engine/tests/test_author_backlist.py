"""Tests for on-demand cached Open Library author backlist lookup and shortlisting."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from afterword_engine import openlibrary_author_backlist as ol_backlist
from afterword_engine.database import connect, initialize, row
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
) -> int:
    normalized_key = f"{title.lower()}::{author.lower()}"
    cur = con.execute(
        "INSERT INTO candidates("
        "source_id, title, author, description, genres, explanation, "
        "release_date, date_kind, score, status, normalized_key"
        ") VALUES (?, ?, ?, '', '[]', '[]', '2020-01-01', 'publication', 85.0, ?, ?)",
        (source_id, title, author, status, normalized_key),
    )
    cand_id = int(cur.lastrowid)
    con.execute(
        "INSERT OR REPLACE INTO candidate_quality("
        "candidate_id, quality_status, flags_json, openlibrary_work_id"
        ") VALUES (?, ?, '[]', ?)",
        (cand_id, quality_status, work_id),
    )
    return cand_id


def test_author_backlist_resolves_via_verified_work_and_matches_local_buckets():
    with connect() as con:
        source_id = _insert_source(con)
        con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source, openlibrary_work_id) "
            "VALUES (?, ?, ?, ?, 'manual', ?)",
            ("The Left Hand of Darkness", "Ursula K. Le Guin", 5.0, "2024-01-10", "/works/OL59863W"),
        )
        shortlist_id = _insert_candidate(
            con,
            source_id=source_id,
            title="The Dispossessed",
            author="Ursula K. Le Guin",
            status="saved",
            work_id="/works/OL59852W",
        )
        discover_id = _insert_candidate(
            con,
            source_id=source_id,
            title="The Lathe of Heaven",
            author="Ursula K. Le Guin",
            status="recommended",
        )
        past_id = _insert_candidate(
            con,
            source_id=source_id,
            title="Rocannon's World",
            author="Ursula K. Le Guin",
            status="rejected",
        )

    with respx.mock(assert_all_called=True) as router:
        search_route = router.get(
            "https://openlibrary.org/search.json",
            params__contains={"fields": "key,author_key,author_name"},
        ).mock(
            return_value=httpx.Response(
                200,
                json={
                    "docs": [
                        {
                            "key": "/works/OL59863W",
                            "author_key": ["OL31356A"],
                            "author_name": ["Ursula K. Le Guin"],
                        }
                    ]
                },
            )
        )
        works_route = router.get(
            "https://openlibrary.org/search.json", params__contains={"author_key": "OL31356A"}
        ).mock(
            return_value=httpx.Response(
                200,
                json={
                    "numFound": 7,
                    "docs": [
                        {
                            "key": "/works/OL59863W",
                            "title": "The Left Hand of Darkness",
                            "first_publish_year": 1969,
                        },
                        {
                            "key": "/works/OL59852W",
                            "title": "The Dispossessed",
                            "first_publish_year": 1974,
                        },
                        {
                            "key": "/works/OL59860W",
                            "title": "The Lathe of Heaven",
                            "first_publish_year": 1971,
                        },
                        {
                            "key": "/works/OL59844W",
                            "title": "Rocannon's World",
                            "first_publish_year": 1966,
                        },
                        {
                            "key": "/works/OL59870W",
                            "title": "A Wizard of Earthsea",
                            "first_publish_year": 1968,
                        },
                    ],
                },
            )
        )

        with TestClient(app) as client:
            headers = authenticated_headers()
            res = client.get(
                "/api/authors/backlist",
                params={"author": "Ursula K. Le Guin", "offset": 0, "limit": 5},
                headers=headers,
            )
            assert res.status_code == 200
            data = res.json()
            assert data["status"] == "ok"
            assert data["ol_author_id"] == "OL31356A"
            assert data["resolution_source"] == "verified_work"
            assert data["cached"] is False
            assert data["total_works"] == 7
            assert data["has_more"] is True
            assert data["next_offset"] == 5
            assert data["unread_count"] == 1

            by_work = {item["work_id"]: item for item in data["works"]}
            assert by_work["/works/OL59863W"]["local_status"] == "read"
            assert by_work["/works/OL59852W"]["local_status"] == "shortlist"
            assert by_work["/works/OL59852W"]["local_candidate_id"] == shortlist_id
            assert by_work["/works/OL59860W"]["local_status"] == "discover"
            assert by_work["/works/OL59860W"]["local_candidate_id"] == discover_id
            assert by_work["/works/OL59844W"]["local_status"] == "past_decisions"
            assert by_work["/works/OL59844W"]["local_candidate_id"] == past_id
            assert by_work["/works/OL59870W"]["local_status"] == "unread"
            assert by_work["/works/OL59870W"]["first_publication_year"] == 1968

            # Second request within TTL returns cached results with zero extra Open Library HTTP calls.
            cached_res = client.get(
                "/api/authors/backlist",
                params={"author": "Ursula K. Le Guin", "offset": 0, "limit": 5},
                headers=headers,
            )
            assert cached_res.status_code == 200
            assert cached_res.json()["cached"] is True
            assert search_route.call_count == 1
            assert works_route.call_count == 1


def test_author_backlist_falls_back_to_author_search_and_paginates():
    with respx.mock(assert_all_called=True) as router:
        author_search = router.get("https://openlibrary.org/search/authors.json").mock(
            return_value=httpx.Response(
                200,
                json={
                    "docs": [
                        {
                            "key": "OL999999A",
                            "name": "Different Person",
                            "work_count": 100,
                        },
                        {
                            "key": "OL7654321A",
                            "name": "Tamsyn Muir",
                            "work_count": 4,
                        },
                    ]
                },
            )
        )
        works_route = router.get(
            "https://openlibrary.org/search.json", params__contains={"author_key": "OL7654321A"}
        ).mock(
            side_effect=[
                httpx.Response(
                    200,
                    json={
                        "numFound": 3,
                        "docs": [
                            {
                                "key": "/works/OL201W",
                                "title": "Gideon the Ninth",
                                "first_publish_year": 2019,
                            },
                            {
                                "key": "/works/OL202W",
                                "title": "Harrow the Ninth",
                                "first_publish_year": 2020,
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
                                "key": "/works/OL203W",
                                "title": "Princess Floralinda and the Forty-Flight Tower",
                                "first_publish_year": 2020,
                            }
                        ],
                    },
                ),
            ]
        )

        with TestClient(app) as client:
            headers = authenticated_headers()
            page1 = client.get(
                "/api/authors/backlist",
                params={"author": "Tamsyn Muir", "offset": 0, "limit": 2},
                headers=headers,
            )
            assert page1.status_code == 200
            body1 = page1.json()
            assert body1["resolution_source"] == "author_search"
            assert body1["ol_author_id"] == "OL7654321A"
            assert body1["has_more"] is True
            assert body1["next_offset"] == 2
            assert len(body1["works"]) == 2

            # Page 2 reuses cached author resolution and fetches only the second works page.
            page2 = client.get(
                "/api/authors/backlist",
                params={"author": "Tamsyn Muir", "offset": 2, "limit": 2},
                headers=headers,
            )
            assert page2.status_code == 200
            body2 = page2.json()
            assert body2["has_more"] is False
            assert body2["next_offset"] is None
            assert [w["work_id"] for w in body2["works"]] == ["/works/OL203W"]
            assert author_search.call_count == 1
            assert works_route.call_count == 2


def test_shortlist_backlist_work_saves_and_prevents_duplicates():
    with connect() as con:
        source_id = _insert_source(con)
        con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source, openlibrary_work_id) "
            "VALUES (?, ?, ?, ?, 'manual', ?)",
            ("The Left Hand of Darkness", "Ursula K. Le Guin", 5.0, "2024-01-10", "/works/OL59863W"),
        )
        discover_id = _insert_candidate(
            con,
            source_id=source_id,
            title="The Lathe of Heaven",
            author="Ursula K. Le Guin",
            status="recommended",
        )

    with TestClient(app) as client:
        headers = authenticated_headers()

        # 1. Brand-new unread work is added to Shortlist.
        created = client.post(
            "/api/authors/backlist/shortlist",
            json={
                "title": "A Wizard of Earthsea",
                "author": "Ursula K. Le Guin",
                "work_id": "/works/OL59870W",
                "first_publication_year": 1968,
            },
            headers=headers,
        )
        assert created.status_code == 200
        created_data = created.json()
        assert created_data["already_shortlisted"] is False
        cand_id = created_data["candidate"]["id"]
        assert created_data["candidate"]["title"] == "A Wizard of Earthsea"
        assert created_data["candidate"]["status"] == "saved"
        assert created_data["candidate"]["first_publication_year"] == 1968

        # 2. Shortlisting the same work again returns the existing candidate without duplicating.
        duplicate = client.post(
            "/api/authors/backlist/shortlist",
            json={
                "title": "A Wizard of Earthsea",
                "author": "Ursula K. Le Guin",
                "work_id": "/works/OL59870W",
                "first_publication_year": 1968,
            },
            headers=headers,
        )
        assert duplicate.status_code == 200
        assert duplicate.json()["already_shortlisted"] is True
        assert duplicate.json()["candidate"]["id"] == cand_id

        # 3. Shortlisting a work already in Discover promotes the existing row instead of duplicating.
        promoted = client.post(
            "/api/authors/backlist/shortlist",
            json={
                "title": "The Lathe of Heaven",
                "author": "Ursula K. Le Guin",
                "work_id": "/works/OL59860W",
                "first_publication_year": 1971,
            },
            headers=headers,
        )
        assert promoted.status_code == 200
        assert promoted.json()["already_shortlisted"] is False
        assert promoted.json()["candidate"]["id"] == discover_id
        assert promoted.json()["candidate"]["status"] == "saved"

        # 4. Shortlisting a work already in Reading History returns 409 conflict.
        already_read = client.post(
            "/api/authors/backlist/shortlist",
            json={
                "title": "The Left Hand of Darkness",
                "author": "Ursula K. Le Guin",
                "work_id": "/works/OL59863W",
                "first_publication_year": 1969,
            },
            headers=headers,
        )
        assert already_read.status_code == 409

        # 5. Summary endpoint now includes both shortlisted books and remains local-only (no Open Library calls).
        summary = client.get(
            "/api/authors/summary",
            params={"author": "Ursula K. Le Guin"},
            headers=headers,
        )
        assert summary.status_code == 200
        shortlist_titles = {item["title"] for item in summary.json()["shortlist"]}
        assert shortlist_titles == {"A Wizard of Earthsea", "The Lathe of Heaven"}


def test_author_backlist_rejects_narrator_and_translator_roles():
    with TestClient(app) as client:
        headers = authenticated_headers()
        for role in ("narrator", "translator"):
            res = client.get(
                "/api/authors/backlist",
                params={"author": "Moira Quirk", "role": role},
                headers=headers,
            )
            assert res.status_code == 400
            assert "only available for authors" in res.json()["detail"].lower()


def test_author_backlist_does_not_cache_upstream_errors_so_retry_succeeds():
    with respx.mock(assert_all_called=True) as router:
        author_search = router.get("https://openlibrary.org/search/authors.json").mock(
            side_effect=[
                httpx.ConnectTimeout("timed out"),
                httpx.Response(
                    200,
                    json={"docs": [{"key": "OL12345A", "name": "Octavia E. Butler", "work_count": 2}]},
                ),
            ]
        )
        works_route = router.get(
            "https://openlibrary.org/search.json", params__contains={"author_key": "OL12345A"}
        ).mock(
            return_value=httpx.Response(
                200,
                json={
                    "numFound": 1,
                    "docs": [
                        {"key": "/works/OL500W", "title": "Kindred", "first_publish_year": 1979}
                    ],
                },
            )
        )

        with TestClient(app) as client:
            headers = authenticated_headers()
            first = client.get(
                "/api/authors/backlist",
                params={"author": "Octavia E. Butler"},
                headers=headers,
            )
            assert first.status_code == 502

            retry = client.get(
                "/api/authors/backlist",
                params={"author": "Octavia E. Butler"},
                headers=headers,
            )
            assert retry.status_code == 200
            assert retry.json()["works"][0]["title"] == "Kindred"
            assert author_search.call_count == 2
            assert works_route.call_count == 1


def test_cache_expiry_and_max_entries_cap():
    now = datetime(2026, 12, 29, 12, 0, 0, tzinfo=UTC)
    for idx in range(5):
        ol_backlist._write_cache_entry(
            cache_key=f"resolve:author-{idx}",
            ol_author_id=f"OL{idx}A",
            ol_author_name=f"Author {idx}",
            resolution_source="author_search",
            total_works=idx,
            payload={"found": True},
            ttl_seconds=3600,
            now=now + timedelta(seconds=idx),
            max_entries=3,
        )

    with connect() as con:
        remaining = [
            item["cache_key"]
            for item in con.execute(
                "SELECT cache_key FROM openlibrary_author_backlist_cache ORDER BY cache_key"
            ).fetchall()
        ]
    assert remaining == ["resolve:author-2", "resolve:author-3", "resolve:author-4"]

    # Reading after expiry returns None and purges the stale row.
    expired = ol_backlist._read_cache_entry(
        "resolve:author-4",
        now=now + timedelta(seconds=4000),
    )
    assert expired is None
    assert (
        row(
            "SELECT 1 FROM openlibrary_author_backlist_cache WHERE cache_key=?",
            ("resolve:author-4",),
        )
        is None
    )


@pytest.mark.parametrize("status", ["maybe_later", "dnf"])
def test_shortlisting_a_past_decision_behaves_like_a_save(status):
    with connect() as con:
        source_id = _insert_source(con)
        cand_id = _insert_candidate(
            con,
            source_id=source_id,
            title="The Telling",
            author="Ursula K. Le Guin",
            status=status,
        )
        con.execute(
            "UPDATE candidates SET defer_until='2099-01-01', defer_reason='date', "
            "defer_return_status='recommended', dnf_reason='pace', affects_taste=1 "
            "WHERE id=?",
            (cand_id,),
        )

    with TestClient(app) as client:
        response = client.post(
            "/api/authors/backlist/shortlist",
            json={"title": "The Telling", "author": "Ursula K. Le Guin"},
            headers=authenticated_headers(),
        )
    assert response.status_code == 200, response.text

    saved = row(
        "SELECT status, defer_until, defer_reason, defer_return_status, dnf_reason, "
        "affects_taste FROM candidates WHERE id=?",
        (cand_id,),
    )
    assert dict(saved) == {
        "status": "saved",
        "defer_until": None,
        "defer_reason": None,
        "defer_return_status": None,
        "dnf_reason": None,
        "affects_taste": None,
    }
    assert row(
        "SELECT COUNT(*) AS n FROM recommendation_events WHERE candidate_id=? "
        "AND event_type='save'",
        (cand_id,),
    )["n"] == 1


def test_author_backlist_filters_ineligible_discover_candidates():
    with connect() as con:
        enabled_source = _insert_source(con, "Enabled Feed", enabled=1)
        disabled_source = _insert_source(con, "Disabled Feed", enabled=0)
        accepted_id = _insert_candidate(
            con,
            source_id=enabled_source,
            title="The Lathe of Heaven",
            author="Ursula K. Le Guin",
            status="recommended",
            quality_status="accepted",
        )
        _insert_candidate(
            con,
            source_id=enabled_source,
            title="A Wizard of Earthsea",
            author="Ursula K. Le Guin",
            status="recommended",
            quality_status="rejected",
        )
        _insert_candidate(
            con,
            source_id=enabled_source,
            title="The Tombs of Atuan",
            author="Ursula K. Le Guin",
            status="recommended",
            quality_status="quarantine",
        )
        _insert_candidate(
            con,
            source_id=enabled_source,
            title="The Farthest Shore",
            author="Ursula K. Le Guin",
            status="recommended",
            quality_status="pending",
        )
        _insert_candidate(
            con,
            source_id=disabled_source,
            title="Tehanu",
            author="Ursula K. Le Guin",
            status="recommended",
            quality_status="accepted",
        )

    with respx.mock(assert_all_called=True) as router:
        router.get("https://openlibrary.org/search/authors.json").mock(
            return_value=httpx.Response(
                200,
                json={
                    "docs": [
                        {
                            "key": "OL31356A",
                            "name": "Ursula K. Le Guin",
                            "work_count": 20,
                        }
                    ]
                },
            )
        )
        router.get(
            "https://openlibrary.org/search.json",
            params__contains={"author_key": "OL31356A"},
        ).mock(
            return_value=httpx.Response(
                200,
                json={
                    "numFound": 5,
                    "docs": [
                        {
                            "key": "/works/OL59860W",
                            "title": "The Lathe of Heaven",
                            "first_publish_year": 1971,
                        },
                        {
                            "key": "/works/OL59870W",
                            "title": "A Wizard of Earthsea",
                            "first_publish_year": 1968,
                        },
                        {
                            "key": "/works/OL59871W",
                            "title": "The Tombs of Atuan",
                            "first_publish_year": 1971,
                        },
                        {
                            "key": "/works/OL59872W",
                            "title": "The Farthest Shore",
                            "first_publish_year": 1972,
                        },
                        {
                            "key": "/works/OL59873W",
                            "title": "Tehanu",
                            "first_publish_year": 1990,
                        },
                    ],
                },
            )
        )

        with TestClient(app) as client:
            res = client.get(
                "/api/authors/backlist",
                params={"author": "Ursula K. Le Guin", "offset": 0, "limit": 10},
                headers=authenticated_headers(),
            )
            assert res.status_code == 200
            data = res.json()
            assert data["unread_count"] == 4
            by_work = {item["work_id"]: item for item in data["works"]}
            assert by_work["/works/OL59860W"]["local_status"] == "discover"
            assert by_work["/works/OL59860W"]["local_candidate_id"] == accepted_id
            for wid in (
                "/works/OL59870W",
                "/works/OL59871W",
                "/works/OL59872W",
                "/works/OL59873W",
            ):
                assert by_work[wid]["local_status"] == "unread"
                assert by_work[wid]["local_candidate_id"] is None


def test_author_backlist_ignores_stale_read_metadata_verified_work_id():
    with connect() as con:
        cur = con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source, openlibrary_work_id) "
            "VALUES (?, ?, ?, ?, 'manual', '')",
            ("The Left Hand of Darkness", "Ursula K. Le Guin", 5.0, "2024-01-10"),
        )
        read_id = int(cur.lastrowid)
        con.execute(
            "INSERT INTO read_metadata("
            "read_id, verified_work_id, identity_provider, identity_provider_id, identity_hash"
            ") VALUES (?, ?, 'openlibrary', ?, 'stale-mismatched-hash')",
            (read_id, "/works/OL59870W", "/works/OL59870W"),
        )

    with respx.mock(assert_all_called=True) as router:
        router.get("https://openlibrary.org/search/authors.json").mock(
            return_value=httpx.Response(
                200,
                json={
                    "docs": [
                        {
                            "key": "OL31356A",
                            "name": "Ursula K. Le Guin",
                            "work_count": 20,
                        }
                    ]
                },
            )
        )
        router.get(
            "https://openlibrary.org/search.json",
            params__contains={"author_key": "OL31356A"},
        ).mock(
            return_value=httpx.Response(
                200,
                json={
                    "numFound": 2,
                    "docs": [
                        {
                            "key": "/works/OL59863W",
                            "title": "The Left Hand of Darkness",
                            "first_publish_year": 1969,
                        },
                        {
                            "key": "/works/OL59870W",
                            "title": "A Wizard of Earthsea",
                            "first_publish_year": 1968,
                        },
                    ],
                },
            )
        )

        with TestClient(app) as client:
            headers = authenticated_headers()
            res = client.get(
                "/api/authors/backlist",
                params={"author": "Ursula K. Le Guin", "offset": 0, "limit": 5},
                headers=headers,
            )
            assert res.status_code == 200
            data = res.json()
            assert data["resolution_source"] == "author_search"
            by_work = {item["work_id"]: item for item in data["works"]}
            assert by_work["/works/OL59863W"]["local_status"] == "read"
            assert by_work["/works/OL59870W"]["local_status"] == "unread"

            shortlist_res = client.post(
                "/api/authors/backlist/shortlist",
                json={
                    "title": "A Wizard of Earthsea",
                    "author": "Ursula K. Le Guin",
                    "work_id": "/works/OL59870W",
                    "first_publication_year": 1968,
                },
                headers=headers,
            )
            assert shortlist_res.status_code == 200
            assert shortlist_res.json()["candidate"]["title"] == "A Wizard of Earthsea"
            assert shortlist_res.json()["candidate"]["status"] == "saved"


def test_shortlist_backlist_ignores_quarantined_candidate_with_colliding_work_id():
    with connect() as con:
        source_id = _insert_source(con)
        quarantined_id = _insert_candidate(
            con,
            source_id=source_id,
            title="Unrelated Quarantined Volume",
            author="Different Author",
            status="recommended",
            work_id="/works/OL59870W",
            quality_status="quarantine",
        )

    with TestClient(app) as client:
        res = client.post(
            "/api/authors/backlist/shortlist",
            json={
                "title": "A Wizard of Earthsea",
                "author": "Ursula K. Le Guin",
                "work_id": "/works/OL59870W",
                "first_publication_year": 1968,
            },
            headers=authenticated_headers(),
        )
        assert res.status_code == 200, res.text
        data = res.json()
        assert data["already_shortlisted"] is False
        assert data["candidate"]["id"] != quarantined_id
        assert data["candidate"]["title"] == "A Wizard of Earthsea"
        assert data["candidate"]["author"] == "Ursula K. Le Guin"
        assert data["candidate"]["status"] == "saved"

    quarantined_row = row(
        "SELECT status FROM candidates WHERE id=?",
        (quarantined_id,),
    )
    assert quarantined_row is not None
    assert quarantined_row["status"] == "recommended"


def test_shortlist_backlist_work_in_held_series_returns_200_via_waiting_fallback():
    with TestClient(app) as client:
        headers = authenticated_headers()
        hold_res = client.post(
            "/api/settings/held-series",
            json={"series": "Earthsea", "author": "Ursula K. Le Guin"},
            headers=headers,
        )
        assert hold_res.status_code == 200, hold_res.text

        shortlist_res = client.post(
            "/api/authors/backlist/shortlist",
            json={
                "title": "The Tombs of Atuan (Earthsea, #2)",
                "author": "Ursula K. Le Guin",
                "work_id": "/works/OL59871W",
                "first_publication_year": 1971,
            },
            headers=headers,
        )
        assert shortlist_res.status_code == 200, shortlist_res.text
        body = shortlist_res.json()
        assert body["already_shortlisted"] is False
        assert body["candidate"]["title"] == "The Tombs of Atuan (Earthsea, #2)"
        assert body["candidate"]["status"] == "saved"
        cand_id = body["candidate"]["id"]

        # Re-shortlisting the held-series book also succeeds via Waiting fallback.
        repeat_res = client.post(
            "/api/authors/backlist/shortlist",
            json={
                "title": "The Tombs of Atuan (Earthsea, #2)",
                "author": "Ursula K. Le Guin",
                "work_id": "/works/OL59871W",
                "first_publication_year": 1971,
            },
            headers=headers,
        )
        assert repeat_res.status_code == 200, repeat_res.text
        repeat_body = repeat_res.json()
        assert repeat_body["already_shortlisted"] is True
        assert repeat_body["candidate"]["id"] == cand_id

        # Confirm the book is routed to Waiting (and excluded from active Shortlist).
        saved_ids = {
            item["id"]
            for item in client.get("/api/recommendations?status=saved", headers=headers).json()
        }
        waiting_ids = {
            item["id"]
            for item in client.get("/api/recommendations?status=waiting", headers=headers).json()
        }
        assert cand_id not in saved_ids
        assert cand_id in waiting_ids


def test_undo_backlist_shortlist_restores_new_discover_and_past_decisions():
    with connect() as con:
        source_id = _insert_source(con)
        discover_id = _insert_candidate(
            con,
            source_id=source_id,
            title="The Lathe of Heaven",
            author="Ursula K. Le Guin",
            status="recommended",
        )
        past_id = _insert_candidate(
            con,
            source_id=source_id,
            title="The Telling",
            author="Ursula K. Le Guin",
            status="maybe_later",
        )
        con.execute(
            "UPDATE candidates SET defer_until='2099-01-01', defer_reason='date', "
            "defer_return_status='recommended' WHERE id=?",
            (past_id,),
        )

    with TestClient(app) as client:
        headers = authenticated_headers()

        new_res = client.post(
            "/api/authors/backlist/shortlist",
            json={
                "title": "A Wizard of Earthsea",
                "author": "Ursula K. Le Guin",
                "work_id": "/works/OL59870W",
                "first_publication_year": 1968,
            },
            headers=headers,
        ).json()
        discover_res = client.post(
            "/api/authors/backlist/shortlist",
            json={
                "title": "The Lathe of Heaven",
                "author": "Ursula K. Le Guin",
                "work_id": "/works/OL59860W",
            },
            headers=headers,
        ).json()
        past_res = client.post(
            "/api/authors/backlist/shortlist",
            json={
                "title": "The Telling",
                "author": "Ursula K. Le Guin",
                "work_id": "/works/OL59899W",
            },
            headers=headers,
        ).json()

        assert new_res["previous_status"] == "new"
        assert discover_res["previous_status"] == "recommended"
        assert past_res["previous_status"] == "maybe_later"

        for res, expected_status in (
            (new_res, "new"),
            (discover_res, "recommended"),
            (past_res, "maybe_later"),
        ):
            undo = client.post(
                "/api/recommendations/bulk-undo",
                json={
                    "decisions": [
                        {"id": res["candidate"]["id"], "decision_id": res["decision_id"]}
                    ]
                },
                headers=headers,
            )
            assert undo.status_code == 200, undo.text
            undo_body = undo.json()
            assert undo_body["items"][0]["status"] == expected_status

        assert row("SELECT status FROM candidates WHERE id=?", (new_res["candidate"]["id"],))["status"] == "new"
        assert row("SELECT status FROM candidates WHERE id=?", (discover_id,))["status"] == "recommended"
        restored_past = row(
            "SELECT status, defer_until, defer_reason, defer_return_status FROM candidates WHERE id=?",
            (past_id,),
        )
        assert dict(restored_past) == {
            "status": "maybe_later",
            "defer_until": "2099-01-01",
            "defer_reason": "date",
            "defer_return_status": "recommended",
        }
