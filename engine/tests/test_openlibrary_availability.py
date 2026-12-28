"""Tests for cached Open Library Read API availability lookups."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from afterword_engine import openlibrary_availability as ol_avail
from afterword_engine.database import connect, initialize, row
from afterword_engine.main import app
from tests.auth_helpers import authenticated_headers


@pytest.fixture(autouse=True)
def _init_db():
    initialize(seed_demo=False)

ISBN_13_A = "9780143127741"
ISBN_10_A = "0143127748"
ISBN_13_B = "9780385547345"
ISBN_13_C = "9780593356159"
ISBN_13_D = "9780062315007"
ISBN_13_E = "9780307277671"


def test_validate_openlibrary_item_url_accepts_only_https_openlibrary_and_archive():
    assert (
        ol_avail.validate_openlibrary_item_url("https://openlibrary.org/books/OL1M/Piranesi")
        == "https://openlibrary.org/books/OL1M/Piranesi"
    )
    assert (
        ol_avail.validate_openlibrary_item_url("https://archive.org/details/piranesi0000clar?view=theater")
        == "https://archive.org/details/piranesi0000clar?view=theater"
    )
    assert (
        ol_avail.validate_openlibrary_item_url("https://OPENLIBRARY.ORG:443/books/OL1M")
        == "https://openlibrary.org/books/OL1M"
    )

    rejected = [
        "",
        None,
        "ftp://openlibrary.org/books/OL1M",
        "http://openlibrary.org:8080/books/OL1M",
        "http://www.evil.com/books/OL1M",
        "https://openlibrary.org.evil.com/books/OL1M",
        "https://evil.archive.org/details/sample",
        "https://example.com/https://openlibrary.org/books/OL1M",
        "https://user:pass@openlibrary.org/books/OL1M",
        "https://openlibrary.org:8443/books/OL1M",
        "javascript:alert(1)",
        "https://openlibrary.org/books/OL1M\nSet-Cookie: a=b",
    ]
    for candidate in rejected:
        assert ol_avail.validate_openlibrary_item_url(candidate) == "", candidate


def test_read_api_item_urls_are_upgraded_to_https():
    # The live Read API returns http and www links.
    assert ol_avail.parse_openlibrary_read_response(
        {"items": [{"status": "full access", "itemURL": "http://www.archive.org/stream/sample"}]}
    ) == (ol_avail.STATUS_FREE_TO_READ, "https://archive.org/stream/sample")
    assert ol_avail.parse_openlibrary_read_response(
        {"items": [{"status": "lendable", "itemURL": "http://openlibrary.org/books/OL1M/X/borrow"}]}
    ) == (ol_avail.STATUS_BORROWABLE, "https://openlibrary.org/books/OL1M/X/borrow")


def test_parse_openlibrary_read_response_maps_statuses_and_prefers_full_access():
    # full access preferred over lendable even when lendable appears first
    payload = {
        "items": [
            {"status": "restricted", "itemURL": "https://archive.org/details/restricted"},
            {"status": "checked out", "itemURL": "https://archive.org/details/checkedout"},
            {"status": "lendable", "itemURL": "https://archive.org/details/borrow-me"},
            {"status": "full access", "itemURL": "https://openlibrary.org/books/OL123M"},
        ]
    }
    assert ol_avail.parse_openlibrary_read_response(payload) == (
        ol_avail.STATUS_FREE_TO_READ,
        "https://openlibrary.org/books/OL123M",
    )

    # lendable when no full access item exists
    lendable_only = {
        "items": [
            {"status": "checked out", "itemURL": "https://archive.org/details/checkedout"},
            {"status": "lendable", "itemURL": "https://archive.org/details/borrow-me"},
        ]
    }
    assert ol_avail.parse_openlibrary_read_response(lendable_only) == (
        ol_avail.STATUS_BORROWABLE,
        "https://archive.org/details/borrow-me",
    )

    # full access with invalid URL is ignored in favor of valid lendable item
    invalid_full_access = {
        "items": [
            {"status": "full access", "itemURL": "https://evil.example/free"},
            {"status": "lendable", "itemURL": "https://archive.org/details/valid-borrow"},
        ]
    }
    assert ol_avail.parse_openlibrary_read_response(invalid_full_access) == (
        ol_avail.STATUS_BORROWABLE,
        "https://archive.org/details/valid-borrow",
    )

    # restricted with valid URL -> preview (below free_to_read and borrowable)
    assert ol_avail.parse_openlibrary_read_response(
        {
            "items": [
                {"status": "checked out", "itemURL": "https://archive.org/details/c"},
                {"status": "restricted", "itemURL": "https://archive.org/details/r"},
            ]
        }
    ) == (ol_avail.STATUS_PREVIEW, "https://archive.org/details/r")

    # restricted with preview=noview, invalid URL, or checked out only -> unavailable
    assert ol_avail.parse_openlibrary_read_response(
        {
            "items": [
                {"status": "restricted", "preview": "noview", "itemURL": "https://archive.org/details/r"},
                {"status": "restricted", "itemURL": "https://evil.example/r"},
                {"status": "checked out", "itemURL": "https://archive.org/details/c"},
            ]
        }
    ) == (ol_avail.STATUS_UNAVAILABLE, "")
    assert ol_avail.parse_openlibrary_read_response([]) == (ol_avail.STATUS_UNAVAILABLE, "")
    assert ol_avail.parse_openlibrary_read_response({}) == (ol_avail.STATUS_UNAVAILABLE, "")


@pytest.mark.anyio
async def test_lookup_caches_positive_hit_and_refetches_after_ttl_expiry():
    with respx.mock(assert_all_called=True) as router:
        route = router.get(
            f"https://openlibrary.org/api/volumes/brief/isbn/{ISBN_13_A}.json"
        ).mock(
            return_value=httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "status": "full access",
                            "itemURL": "https://archive.org/details/sample-book",
                        }
                    ]
                },
            )
        )

        first = await ol_avail.lookup_openlibrary_availability([ISBN_10_A])
        assert route.call_count == 1
        assert first["truncated"] is False
        assert first["items"][ISBN_13_A] == {
            "isbn": ISBN_13_A,
            "status": "free_to_read",
            "label": "Free to read",
            "item_url": "https://archive.org/details/sample-book",
            "cached": False,
        }

        # Second call within TTL returns SQLite cache without calling Open Library
        second = await ol_avail.lookup_openlibrary_availability([ISBN_13_A])
        assert route.call_count == 1
        assert second["items"][ISBN_13_A]["cached"] is True
        assert second["items"][ISBN_13_A]["status"] == "free_to_read"

        # Verify TTL is within 24..72 hours
        cached_row = row(
            "SELECT fetched_at, expires_at FROM openlibrary_availability_cache WHERE isbn=?",
            (ISBN_13_A,),
        )
        assert cached_row is not None
        fetched = datetime.fromisoformat(cached_row["fetched_at"])
        expires = datetime.fromisoformat(cached_row["expires_at"])
        ttl_hours = (expires - fetched).total_seconds() / 3600
        assert 24 <= ttl_hours <= 72

        # Expire the row and verify Open Library is queried again
        past = (datetime.now(UTC) - timedelta(minutes=5)).isoformat(timespec="microseconds")
        with connect() as con:
            con.execute(
                "UPDATE openlibrary_availability_cache SET expires_at=? WHERE isbn=?",
                (past, ISBN_13_A),
            )
            con.commit()

        third = await ol_avail.lookup_openlibrary_availability([ISBN_13_A])
        assert route.call_count == 2
        assert third["items"][ISBN_13_A]["cached"] is False


@pytest.mark.anyio
async def test_lookup_handles_failures_gracefully_with_shorter_ttl():
    with respx.mock(assert_all_called=True) as router:
        timeout_route = router.get(
            f"https://openlibrary.org/api/volumes/brief/isbn/{ISBN_13_A}.json"
        ).mock(side_effect=httpx.ReadTimeout("timed out"))
        server_error_route = router.get(
            f"https://openlibrary.org/api/volumes/brief/isbn/{ISBN_13_B}.json"
        ).mock(return_value=httpx.Response(503, text="service unavailable"))
        bad_json_route = router.get(
            f"https://openlibrary.org/api/volumes/brief/isbn/{ISBN_13_C}.json"
        ).mock(return_value=httpx.Response(200, text="{not-json", headers={"content-type": "application/json"}))

        result = await ol_avail.lookup_openlibrary_availability(
            [ISBN_13_A, ISBN_13_B, ISBN_13_C, "not-an-isbn", ""]
        )
        assert timeout_route.call_count == 1
        assert server_error_route.call_count == 1
        assert bad_json_route.call_count == 1
        assert set(result["items"].keys()) == {ISBN_13_A, ISBN_13_B, ISBN_13_C}
        for isbn in (ISBN_13_A, ISBN_13_B, ISBN_13_C):
            assert result["items"][isbn]["status"] == "unavailable"
            assert result["items"][isbn]["item_url"] == ""
            cached_row = row(
                "SELECT status, fetched_at, expires_at FROM openlibrary_availability_cache WHERE isbn=?",
                (isbn,),
            )
            assert cached_row is not None
            assert cached_row["status"] == "error"
            ttl_seconds = (
                datetime.fromisoformat(cached_row["expires_at"])
                - datetime.fromisoformat(cached_row["fetched_at"])
            ).total_seconds()
            assert ttl_seconds < ol_avail.POSITIVE_TTL_SECONDS

        # Subsequent request uses cached failure without hitting Open Library again
        again = await ol_avail.lookup_openlibrary_availability([ISBN_13_A, ISBN_13_B, ISBN_13_C])
        assert timeout_route.call_count == 1
        assert again["items"][ISBN_13_A]["cached"] is True


@pytest.mark.anyio
async def test_lookup_caps_uncached_requests_per_batch():
    with respx.mock(assert_all_called=True) as router:
        for isbn in (ISBN_13_A, ISBN_13_B, ISBN_13_C, ISBN_13_D):
            router.get(
                f"https://openlibrary.org/api/volumes/brief/isbn/{isbn}.json"
            ).mock(
                return_value=httpx.Response(
                    200,
                    json={"items": [{"status": "lendable", "itemURL": f"https://archive.org/details/{isbn}"}]},
                )
            )
        # 5th ISBN should NOT be fetched in the same request because cap is 4
        result = await ol_avail.lookup_openlibrary_availability(
            [ISBN_13_A, ISBN_13_B, ISBN_13_C, ISBN_13_D, ISBN_13_E]
        )
        assert result["truncated"] is True
        assert set(result["items"].keys()) == {ISBN_13_A, ISBN_13_B, ISBN_13_C, ISBN_13_D}
        assert ISBN_13_E not in result["items"]


def test_openlibrary_availability_api_endpoint():
    with respx.mock(assert_all_called=True) as router:
        router.get(
            f"https://openlibrary.org/api/volumes/brief/isbn/{ISBN_13_A}.json"
        ).mock(
            return_value=httpx.Response(
                200,
                json={"items": [{"status": "full access", "itemURL": "https://openlibrary.org/books/OL1M"}]},
            )
        )
        router.get(
            f"https://openlibrary.org/api/volumes/brief/isbn/{ISBN_13_B}.json"
        ).mock(
            return_value=httpx.Response(
                200,
                json={"items": [{"status": "lendable", "itemURL": "https://archive.org/details/book2"}]},
            )
        )

        with TestClient(app) as client:
            headers = authenticated_headers()
            res = client.get(
                f"/api/books/openlibrary-availability?isbns={ISBN_10_A},{ISBN_13_B}",
                headers=headers,
            )
            assert res.status_code == 200
            body = res.json()
            assert body["truncated"] is False
            assert body["items"][ISBN_13_A]["status"] == "free_to_read"
            assert body["items"][ISBN_13_A]["label"] == "Free to read"
            assert body["items"][ISBN_13_A]["item_url"] == "https://openlibrary.org/books/OL1M"
            assert body["items"][ISBN_13_B]["status"] == "borrowable"
            assert body["items"][ISBN_13_B]["label"] == "Borrow on Open Library"
            assert body["items"][ISBN_13_B]["item_url"] == "https://archive.org/details/book2"

            # Empty / invalid ISBNs return cleanly with 200 and empty items
            empty_res = client.get("/api/books/openlibrary-availability?isbn=invalid", headers=headers)
            assert empty_res.status_code == 200
            assert empty_res.json() == {"items": {}, "truncated": False}
