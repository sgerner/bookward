import asyncio
import socket
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
import respx

from afterword_engine import covers, ingestion
from afterword_engine import main as main_module
from afterword_engine.config import settings
from afterword_engine.database import initialize, row, transaction
from afterword_engine.identity import read_metadata_identity_hash


ISBN13 = "9780593418574"
PINNED_ADDRESS = "93.184.216.34"


@pytest.fixture()
def database(tmp_path: Path):
    settings.db = str(tmp_path / "openlibrary-read-work.db")
    initialize()
    return settings.db


def test_recommendation_read_index_tracks_live_identity_inputs(database):
    with transaction() as con:
        read_id = con.execute(
            "INSERT INTO reads(title, author, source) VALUES ('Cache test', 'Example Author', 'test')"
        ).lastrowid
        initial, _ = main_module._recommendation_identity_context(con)
        assert main_module._recommendation_identity_context(con)[0] is initial

        read = con.execute("SELECT * FROM reads WHERE id=?", (read_id,)).fetchone()
        con.execute(
            "INSERT INTO read_metadata(read_id, verified_work_id, identity_provider, "
            "identity_provider_id, identity_hash) VALUES (?, ?, 'openlibrary', ?, ?)",
            (read_id, "/works/OL123W", "/works/OL123W", read_metadata_identity_hash(read)),
        )
        with_metadata, _ = main_module._recommendation_identity_context(con)
        assert with_metadata is not initial
        assert with_metadata.matches({"openlibrary_work_id": "/works/OL123W"})
        assert main_module._recommendation_identity_context(con)[0] is with_metadata

        con.execute("UPDATE reads SET title='Changed title' WHERE id=?", (read_id,))
        changed, _ = main_module._recommendation_identity_context(con)
        assert changed.matches({"title": "Changed title", "author": "Example Author"})
        assert not changed.matches({"openlibrary_work_id": "/works/OL123W"})


def test_rerank_uses_projected_history_in_legacy_prompt_order(database):
    with transaction() as con:
        con.execute("DELETE FROM reads")
        con.executemany(
            "INSERT INTO reads(title, author, source, read_at) VALUES (?, 'Author', 'test', ?)",
            [("Older", "2020-01-02"), ("Newest", "2022-01-02")],
        )
        _, projected = main_module._load_recommendation_read_context(con)
        queries = []
        con.set_trace_callback(queries.append)
        prompt_reads, _ = main_module._load_llm_rerank_inputs(con, [], projected_reads=projected)
        assert queries == []
        assert [item["title"] for item in prompt_reads] == ["Newest", "Older"]
        prompt_reads[0]["title"] = "Modified"
        assert projected[0]["title"] == "Newest"


def pin_openlibrary_dns(monkeypatch):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *_args, **_kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", (PINNED_ADDRESS, 443))
        ],
    )


@respx.mock
def test_openlibrary_isbn_redirect_fetches_the_safe_edition_path(monkeypatch):
    pin_openlibrary_dns(monkeypatch)
    isbn_url = f"https://{PINNED_ADDRESS}/isbn/{ISBN13}.json"
    edition_url = f"https://{PINNED_ADDRESS}/books/OL123M.json"
    isbn_route = respx.get(isbn_url).mock(
        return_value=httpx.Response(302, headers={"location": "/books/OL123M.json"})
    )
    edition_route = respx.get(edition_url).mock(
        return_value=httpx.Response(200, json={"key": "/books/OL123M"})
    )

    async def fetch_edition():
        async with ingestion._source_client() as client:
            return await ingestion._request_openlibrary_edition(client, ISBN13)

    response = asyncio.run(fetch_edition())

    assert response.status_code == 200
    assert isbn_route.call_count == 1
    assert edition_route.call_count == 1
    assert isbn_route.calls[0].request.headers["host"] == "openlibrary.org"
    assert edition_route.calls[0].request.headers["host"] == "openlibrary.org"
    assert edition_route.calls[0].request.url.path == "/books/OL123M.json"


@pytest.mark.parametrize(
    "location",
    [
        "https://attacker.example/books/OL123M.json",
        "http://openlibrary.org/books/OL123M.json",
        "https://openlibrary.org:8443/books/OL123M.json",
        "https://user@openlibrary.org/books/OL123M.json",
    ],
)
@respx.mock
def test_openlibrary_isbn_redirect_rejects_unsafe_destinations(
    location, monkeypatch
):
    pin_openlibrary_dns(monkeypatch)
    isbn_url = f"https://{PINNED_ADDRESS}/isbn/{ISBN13}.json"
    route = respx.get(isbn_url).mock(
        return_value=httpx.Response(302, headers={"location": location})
    )

    async def fetch_edition():
        async with ingestion._source_client() as client:
            return await ingestion._request_openlibrary_edition(client, ISBN13)

    with pytest.raises(ValueError, match="unsafe redirect"):
        asyncio.run(fetch_edition())

    assert route.call_count == 1


@respx.mock
def test_openlibrary_isbn_redirect_stops_after_the_redirect_limit(monkeypatch):
    pin_openlibrary_dns(monkeypatch)
    isbn_url = f"https://{PINNED_ADDRESS}/isbn/{ISBN13}.json"
    edition_url = f"https://{PINNED_ADDRESS}/books/OL123M.json"
    isbn_route = respx.get(isbn_url).mock(
        return_value=httpx.Response(302, headers={"location": "/books/OL123M.json"})
    )
    edition_route = respx.get(edition_url).mock(
        return_value=httpx.Response(302, headers={"location": "/books/OL123M.json"})
    )

    async def fetch_edition():
        async with ingestion._source_client() as client:
            return await ingestion._request_openlibrary_edition(client, ISBN13)

    with pytest.raises(httpx.TooManyRedirects):
        asyncio.run(fetch_edition())

    assert isbn_route.call_count + edition_route.call_count == (
        ingestion.READ_WORK_IDENTITY_MAX_REDIRECTS + 1
    )


def test_edition_work_id_requires_the_requested_isbn_and_one_valid_work():
    valid_edition = {
        "isbn_13": [ISBN13],
        "works": [{"key": "/works/OL123W"}],
    }
    assert ingestion._openlibrary_work_from_edition(valid_edition, ISBN13) == "/works/OL123W"

    wrong_isbn = {**valid_edition, "isbn_13": ["9780061120084"]}
    assert ingestion._openlibrary_work_from_edition(wrong_isbn, ISBN13) == ""

    invalid_checksum = {**valid_edition, "isbn_13": ["9780593418575"]}
    assert ingestion._openlibrary_work_from_edition(invalid_checksum, ISBN13) == ""

    invalid_work = {**valid_edition, "works": [{"key": "/works/not-a-work"}]}
    assert ingestion._openlibrary_work_from_edition(invalid_work, ISBN13) == ""

    ambiguous_works = {
        **valid_edition,
        "works": [{"key": "/works/OL123W"}, {"key": "/works/OL456W"}],
    }
    assert ingestion._openlibrary_work_from_edition(ambiguous_works, ISBN13) == ""


def test_failed_lookup_timestamp_blocks_immediate_retry_but_allows_stale_retry(
    database, monkeypatch
):
    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE url='builtin://upcoming'"
        ).fetchone()[0]
        candidate_id = con.execute(
            "INSERT INTO candidates(title,author,source_url,source_id,score,status,normalized_key) "
            "VALUES(?,?,?,?,?,'new',?)",
            (
                "Another Book",
                "Retry Writer",
                "https://example.test/another-book",
                source_id,
                95,
                "another-book-retry-writer",
            ),
        ).lastrowid
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',provider='openlibrary',"
            "provider_id='/works/OL456W',work_id='/works/OL456W' WHERE candidate_id=?",
            (candidate_id,),
        )
        read_id = con.execute(
            "INSERT INTO reads(title,author,isbn,source) VALUES(?,?,?,'test')",
            ("A Different Edition", "Retry Writer", ISBN13),
        ).lastrowid

    attempts = []

    async def failed_lookup(_client, isbn13):
        attempts.append(isbn13)
        raise httpx.ConnectError("temporary Open Library failure")

    monkeypatch.setattr(ingestion, "_request_openlibrary_edition", failed_lookup)
    monkeypatch.setattr(covers, "OPEN_LIBRARY_MIN_REQUEST_INTERVAL_SECONDS", 0)

    first = asyncio.run(ingestion.refresh_read_work_identities())
    attempted_at = row(
        "SELECT openlibrary_lookup_attempted_at FROM reads WHERE id=?", (read_id,)
    )["openlibrary_lookup_attempted_at"]
    assert first == {"checked": 1, "matched": 0, "lookup_failures": 1, "remaining": 0}
    assert attempted_at
    assert attempts == [ISBN13]

    recent_retry = asyncio.run(ingestion.refresh_read_work_identities())
    assert recent_retry["checked"] == 0
    assert attempts == [ISBN13]

    with transaction() as con:
        con.execute(
            "UPDATE reads SET openlibrary_lookup_attempted_at='2000-01-01T00:00:00+00:00' WHERE id=?",
            (read_id,),
        )

    stale_retry = asyncio.run(ingestion.refresh_read_work_identities())
    assert stale_retry == {"checked": 1, "matched": 0, "lookup_failures": 1, "remaining": 0}
    assert attempts == [ISBN13, ISBN13]


def test_refresh_read_work_identities_resolves_coauthor_collisions_without_suffix_false_hits(
    database, monkeypatch
):
    secondary_isbn = "9780060853983"
    suffix_isbn = "9780307474278"
    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE url='builtin://upcoming'"
        ).fetchone()[0]
        con.execute("UPDATE candidates SET status='rejected'")
        cand_multi = con.execute(
            "INSERT INTO candidates(title,author,source_url,source_id,score,status,normalized_key) "
            "VALUES(?,?,?,?,?,'recommended',?)",
            (
                "The Golden Compass",
                "Philip Pullman & Chris Wormell",
                "https://example.test/golden-compass",
                source_id,
                96,
                "golden-compass-coauthor",
            ),
        ).lastrowid
        cand_secondary = con.execute(
            "INSERT INTO candidates(title,author,source_url,source_id,score,status,normalized_key) "
            "VALUES(?,?,?,?,?,'recommended',?)",
            (
                "Agnes Nutter Prophecies",
                "Terry Pratchett",
                "https://example.test/agnes-nutter",
                source_id,
                94,
                "agnes-nutter-secondary",
            ),
        ).lastrowid
        cand_suffix = con.execute(
            "INSERT INTO candidates(title,author,source_url,source_id,score,status,normalized_key) "
            "VALUES(?,?,?,?,?,'recommended',?)",
            (
                "Unrelated Work",
                "Walter M. Miller, Jr.",
                "https://example.test/unrelated-jr",
                source_id,
                92,
                "unrelated-jr",
            ),
        ).lastrowid
        for cid, work_id in (
            (cand_multi, "/works/OL111W"),
            (cand_secondary, "/works/OL222W"),
            (cand_suffix, "/works/OL333W"),
        ):
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',provider='openlibrary',"
                "provider_id=?,work_id=? WHERE candidate_id=?",
                (work_id, work_id, cid),
            )
        read_single = con.execute(
            "INSERT INTO reads(title,author,isbn,source) VALUES(?,?,?,'goodreads_rss')",
            ("Northern Lights", "Philip Pullman", ISBN13),
        ).lastrowid
        read_additional = con.execute(
            "INSERT INTO reads(title,author,additional_authors,isbn,source) "
            "VALUES(?,?,?,?,'goodreads_csv')",
            ("Good Omens", "Neil Gaiman", "Terry Pratchett", secondary_isbn),
        ).lastrowid
        read_suffix = con.execute(
            "INSERT INTO reads(title,author,isbn,source) VALUES(?,?,?,'goodreads_csv')",
            ("Slaughterhouse-Five", "Kurt Vonnegut, Jr.", suffix_isbn),
        ).lastrowid

    looked_up = []

    async def fake_edition_lookup(_client, isbn13):
        looked_up.append(isbn13)
        edition_map = {
            ISBN13: {
                "title": "Northern Lights",
                "authors": [{"name": "Philip Pullman"}],
                "isbn_13": [ISBN13],
                "works": [{"key": "/works/OL111W"}],
            },
            secondary_isbn: {
                "title": "Good Omens",
                "authors": [{"name": "Neil Gaiman"}, {"name": "Terry Pratchett"}],
                "isbn_13": [secondary_isbn],
                "works": [{"key": "/works/OL222W"}],
            },
        }
        return httpx.Response(
            200,
            json=edition_map[isbn13],
            request=httpx.Request("GET", f"https://openlibrary.org/isbn/{isbn13}.json"),
        )

    monkeypatch.setattr(ingestion, "_request_openlibrary_edition", fake_edition_lookup)
    monkeypatch.setattr(covers, "OPEN_LIBRARY_MIN_REQUEST_INTERVAL_SECONDS", 0)

    result = asyncio.run(ingestion.refresh_read_work_identities())
    assert result == {"checked": 2, "matched": 2, "lookup_failures": 0, "remaining": 0}
    assert set(looked_up) == {ISBN13, secondary_isbn}
    assert suffix_isbn not in looked_up
    assert row("SELECT openlibrary_work_id FROM reads WHERE id=?", (read_single,)) == {
        "openlibrary_work_id": "/works/OL111W"
    }
    assert row("SELECT openlibrary_work_id FROM reads WHERE id=?", (read_additional,)) == {
        "openlibrary_work_id": "/works/OL222W"
    }
    assert row(
        "SELECT json_extract(metadata_provenance,'$.work_lookup_authors') AS authors,metadata_checked_at "
        "FROM read_metadata WHERE read_id=?", (read_additional,),
    ) == {"authors": '["Neil Gaiman","Terry Pratchett"]', "metadata_checked_at": None}
    assert row("SELECT openlibrary_work_id FROM reads WHERE id=?", (read_suffix,)) == {
        "openlibrary_work_id": ""
    }


def test_isbnless_read_with_imported_work_id_is_selected_and_enriched_by_refresh_read_metadata(
    database, monkeypatch
):
    with transaction() as con:
        con.execute("DELETE FROM reads")

    openlibrary_csv = (
        "Work ID,Title,Authors,ISBN,Bookshelf,My Ratings,RatingsDate\n"
        "OL45804W,The Left Hand of Darkness,Ursula K. Le Guin,,Already Read,5,2025-02-10\n"
        ",ISBNless Without Work ID,Ursula K. Le Guin,,Already Read,4,2025-02-11\n"
    ).encode("utf-8")
    assert ingestion.import_csv(openlibrary_csv) == {
        "imported": 2,
        "source": "openlibrary_csv",
    }

    due_rows = ingestion._read_metadata_rows()
    assert [r["title"] for r in due_rows] == ["The Left Hand of Darkness"]
    assert ingestion.read_metadata_refresh_remaining() == 1

    called_works: list[str] = []

    async def fake_resolve_work_metadata(work_id, *, title="", author="", client=None):
        called_works.append(work_id)
        return {
            "work_id": work_id,
            "provider": "openlibrary",
            "provider_id": work_id,
            "catalog_title": title,
            "description": "A human envoy visits the winter planet Gethen.",
            "description_kind": "synopsis",
            "genres": ["Science fiction", "Hugo Award"],
            "cover_url": "https://covers.openlibrary.org/b/id/12345-L.jpg",
            "release_date": "1969",
            "date_kind": "first_published",
            "metadata_provenance": {
                "fetched_at": "2026-01-01T00:00:00+00:00",
                "fetch_trace": [
                    {
                        "provider": "openlibrary",
                        "provider_id": work_id,
                        "query_kind": "work",
                        "status": "matched",
                        "http_status": 200,
                        "matched_count": 1,
                    }
                ],
                "fields": {
                    "description": {
                        "provider": "openlibrary",
                        "provider_id": work_id,
                        "kind": "synopsis",
                    },
                    "genres": {
                        "sources": [
                            {"provider": "openlibrary", "provider_id": work_id}
                        ]
                    },
                    "cover": {
                        "provider": "openlibrary",
                        "provider_id": work_id,
                    },
                    "release_date": {
                        "provider": "openlibrary",
                        "provider_id": work_id,
                        "kind": "first_published",
                    },
                },
                "source_payloads": [
                    {
                        "provider": "openlibrary",
                        "provider_id": work_id,
                        "payload": {
                            "title": title,
                            "authors": [author],
                            "genres": ["Science fiction", "Hugo Award"],
                        },
                    }
                ],
            },
        }

    monkeypatch.setattr(
        ingestion, "resolve_openlibrary_work_metadata", fake_resolve_work_metadata
    )
    summary = asyncio.run(ingestion.refresh_read_metadata())
    assert summary == {"checked": 1, "updated": 1, "lookup_failures": 0, "remaining": 0}
    assert called_works == ["/works/OL45804W"]
    cached = row(
        "SELECT m.verified_work_id, m.identity_provider, m.description "
        "FROM read_metadata m JOIN reads r ON r.id = m.read_id "
        "WHERE r.title = 'The Left Hand of Darkness'"
    )
    assert cached == {
        "verified_work_id": "/works/OL45804W",
        "identity_provider": "openlibrary",
        "description": "A human envoy visits the winter planet Gethen.",
    }
    assert ingestion.read_metadata_refresh_remaining() == 0
    with transaction() as con:
        rated = [dict(item) for item in con.execute("SELECT * FROM reads ORDER BY id")]
        ingestion.attach_verified_read_subjects(con, rated)
        assert rated[0]["catalog_subjects"] == ["Science fiction", "Hugo Award"]
        assert "catalog_subjects" not in rated[1]
        con.execute("UPDATE read_metadata SET verified_work_id='/works/OL123W'")
        ingestion.attach_verified_read_subjects(con, rated)
        assert all("catalog_subjects" not in read for read in rated)


@respx.mock
def test_refresh_read_work_identities_verifies_title_and_author_and_preserves_read_metadata(
    database, monkeypatch
):
    pin_openlibrary_dns(monkeypatch)
    wrong_title_isbn = "9780143127550"
    wrong_author_isbn = "9780804172448"
    valid_work_author_isbn = "9780062316097"

    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE url='builtin://upcoming'"
        ).fetchone()[0]
        con.execute("DELETE FROM reads")
        con.execute("UPDATE candidates SET status='rejected'")
        for idx, (title, author, work_id) in enumerate(
            [
                ("Unread Book One", "Emily St. John Mandel", "/works/OL901W"),
                ("Unread Book Two", "Yuval Noah Harari", "/works/OL902W"),
            ],
            start=1,
        ):
            cid = con.execute(
                "INSERT INTO candidates(title,author,source_url,source_id,score,status,normalized_key) "
                "VALUES(?,?,?,?,?,'recommended',?)",
                (title, author, f"https://example.test/c-{idx}", source_id, 95, f"cand-{idx}"),
            ).lastrowid
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',provider='openlibrary',"
                "provider_id=?,work_id=? WHERE candidate_id=?",
                (work_id, work_id, cid),
            )

        r_wrong_title = con.execute(
            "INSERT INTO reads(title,author,isbn,rating,read_at,source) VALUES(?,?,?,?,?,'goodreads_csv')",
            ("Sea of Tranquility", "Emily St. John Mandel", wrong_title_isbn, 5.0, "2024-02-01"),
        ).lastrowid
        r_wrong_author = con.execute(
            "INSERT INTO reads(title,author,isbn,rating,read_at,source) VALUES(?,?,?,?,?,'goodreads_csv')",
            ("Station Eleven", "Emily St. John Mandel", wrong_author_isbn, 4.5, "2024-03-01"),
        ).lastrowid
        r_valid = con.execute(
            "INSERT INTO reads(title,author,isbn,rating,read_at,source) VALUES(?,?,?,?,?,'goodreads_csv')",
            ("Sapiens", "Yuval Noah Harari", valid_work_author_isbn, 4.0, "2024-04-01"),
        ).lastrowid
        for rid, isbn in ((r_wrong_title, wrong_title_isbn), (r_wrong_author, wrong_author_isbn)):
            con.execute(
                "INSERT INTO read_metadata(read_id,verified_work_id,identity_provider,identity_provider_id,"
                "identity_hash,description,description_kind,genres,metadata_checked_at) "
                "VALUES(?,'','google_books','gb-1','hash','Verified cached synopsis.','synopsis','[\"Fiction\"]','2026-10-01T00:00:00Z')",
                (rid,),
            )
            con.execute(
                "INSERT INTO metadata_field_provenance(entity_type,entity_id,field,provider,provider_id,confidence) "
                "VALUES('read',?,'description','google_books','gb-1',1.0)",
                (rid,),
            )

    slot_calls = []

    async def record_slot():
        slot_calls.append(1)

    monkeypatch.setattr(covers, "wait_for_openlibrary_request_slot", record_slot)

    respx.get(f"https://{PINNED_ADDRESS}/isbn/{wrong_title_isbn}.json").mock(
        return_value=httpx.Response(
            200,
            json={
                "title": "Completely Different Book",
                "authors": [{"key": "/authors/OL10A"}],
                "isbn_13": [wrong_title_isbn],
                "works": [{"key": "/works/OL777W"}],
            },
        )
    )
    respx.get(f"https://{PINNED_ADDRESS}/authors/OL10A.json").mock(
        return_value=httpx.Response(200, json={"name": "Emily St. John Mandel"})
    )
    respx.get(f"https://{PINNED_ADDRESS}/isbn/{wrong_author_isbn}.json").mock(
        return_value=httpx.Response(
            200,
            json={
                "title": "Station Eleven",
                "authors": [{"key": "/authors/OL20A"}],
                "isbn_13": [wrong_author_isbn],
                "works": [{"key": "/works/OL888W"}],
            },
        )
    )
    respx.get(f"https://{PINNED_ADDRESS}/authors/OL20A.json").mock(
        return_value=httpx.Response(200, json={"name": "Someone Else"})
    )
    respx.get(f"https://{PINNED_ADDRESS}/isbn/{valid_work_author_isbn}.json").mock(
        return_value=httpx.Response(
            200,
            json={
                "isbn_13": [valid_work_author_isbn],
                "works": [{"key": "/works/OL555W"}],
            },
        )
    )
    respx.get(f"https://{PINNED_ADDRESS}/works/OL555W.json").mock(
        return_value=httpx.Response(
            200,
            json={
                "key": "/works/OL555W",
                "title": "Sapiens",
                "authors": [{"author": {"key": "/authors/OL30A"}}],
            },
        )
    )
    respx.get(f"https://{PINNED_ADDRESS}/authors/OL30A.json").mock(
        return_value=httpx.Response(200, json={"name": "Yuval Noah Harari"})
    )

    stats = asyncio.run(ingestion.refresh_read_work_identities())
    assert stats == {"checked": 3, "matched": 1, "lookup_failures": 0, "remaining": 0}
    assert len(slot_calls) == 7  # 3 editions + 1 work + 3 authors all rate-limited and pinned

    assert row("SELECT openlibrary_work_id,title,author,isbn,rating,read_at FROM reads WHERE id=?", (r_wrong_title,)) == {
        "openlibrary_work_id": "",
        "title": "Sea of Tranquility",
        "author": "Emily St. John Mandel",
        "isbn": wrong_title_isbn,
        "rating": 5.0,
        "read_at": "2024-02-01",
    }
    assert row("SELECT openlibrary_work_id FROM reads WHERE id=?", (r_wrong_author,))["openlibrary_work_id"] == ""
    assert row("SELECT openlibrary_work_id FROM reads WHERE id=?", (r_valid,))["openlibrary_work_id"] == "/works/OL555W"

    # Verified read_metadata and metadata_field_provenance stay untouched when work identity mismatches.
    for rid in (r_wrong_title, r_wrong_author):
        assert row("SELECT description FROM read_metadata WHERE read_id=?", (rid,)) == {
            "description": "Verified cached synopsis."
        }
        assert (
            row(
                "SELECT COUNT(*) AS count FROM metadata_field_provenance WHERE entity_type='read' AND entity_id=?",
                (rid,),
            )["count"]
            == 1
        )


@respx.mock
def test_read_verification_preserves_work_id_and_accepts_folded_diacritics_subtitles_and_roles(
    database, monkeypatch
):
    pin_openlibrary_dns(monkeypatch)
    work_id = "/works/OL2468W"
    piranesi_isbn = "9781635575637"

    read = {
        "title": "Cien anos de soledad",
        "author": "Gabriel Garcia Marquez (Author)",
        "additional_authors": "",
        "openlibrary_work_id": work_id,
    }
    work_metadata = {
        "work_id": work_id,
        "provider": "openlibrary",
        "provider_id": work_id,
        "catalog_title": "Cien años de soledad",
        "catalog_author": "Gabriel García Márquez",
        "metadata_provenance": {
            "source_payloads": [
                {
                    "provider": "openlibrary",
                    "provider_id": work_id,
                    "payload": {
                        "title": "Cien años de soledad",
                        "authors": ["Gabriel García Márquez"],
                    },
                }
            ],
            "fetch_trace": [],
            "fields": {},
        },
    }
    assert ingestion._openlibrary_work_identity_match(work_metadata, read) == (
        True,
        True,
        True,
    )

    # _openlibrary_work_from_edition accepts folded diacritics, subtitles, and role tags,
    # while rejecting distinct sequels and conflicting given names.
    edition_payload = {
        "title": "Cien años de soledad",
        "isbn_13": ["9780060883287"],
        "works": [{"key": work_id}],
    }
    assert (
        ingestion._openlibrary_work_from_edition(
            edition_payload,
            "9780060883287",
            read=read,
            resolved_authors=["Gabriel García Márquez"],
        )
        == work_id
    )
    assert (
        ingestion._openlibrary_work_from_edition(
            {
                "title": "Dune: Messiah",
                "isbn_13": ["9780441172696"],
                "works": [{"key": "/works/OLDUNE2W"}],
            },
            "9780441172696",
            read={"title": "Dune", "author": "Frank Herbert"},
            resolved_authors=["Frank Herbert"],
        )
        == ""
    )
    assert (
        ingestion._openlibrary_work_from_edition(
            {
                "title": "Dune",
                "isbn_13": ["9780441172719"],
                "works": [{"key": "/works/OLDUNE1W"}],
            },
            "9780441172719",
            read={"title": "Dune", "author": "Frank Herbert"},
            resolved_authors=["Brian Herbert"],
        )
        == ""
    )

    # _verified_read_metadata ISBN branch accepts explicit genre subtitles, diacritics, and role tags.
    isbn_read = {
        "title": "Piranesi",
        "author": "Susanna Clarke (Author)",
        "additional_authors": "",
        "isbn": piranesi_isbn,
        "openlibrary_work_id": "",
    }
    isbn_metadata = {
        "description": "Piranesi's house is no ordinary building.",
        "description_kind": "synopsis",
        "genres": ["Fantasy"],
        "cover_url": "https://covers.openlibrary.org/b/id/100-L.jpg",
        "release_date": "2020-09-15",
        "date_kind": "day",
        "metadata_provenance": {
            "fetch_trace": [
                {
                    "provider": "openlibrary",
                    "provider_id": "/works/OLPIRW",
                    "query_kind": "isbn",
                    "status": "matched",
                }
            ],
            "source_payloads": [
                {
                    "provider": "openlibrary",
                    "provider_id": "/works/OLPIRW",
                    "payload": {
                        "title": "Piranesi: A Novel",
                        "authors": ["Susanna Clarke"],
                        "identifiers": [piranesi_isbn],
                    },
                }
            ],
            "fields": {
                "description": {
                    "provider": "openlibrary",
                    "provider_id": "/works/OLPIRW",
                    "kind": "synopsis",
                    "source_field": "description",
                }
            },
        },
    }
    verified_fields, evidence, verified_work_id = ingestion._verified_read_metadata(
        isbn_metadata, isbn_read
    )
    assert verified_fields["description"] == "Piranesi's house is no ordinary building."
    assert evidence["provider"] == "openlibrary"
    assert verified_work_id == ""

    # End-to-end refresh_read_metadata preserves openlibrary_work_id without clearing it
    # when the Open Library work author differs only by Latin diacritics / role tags.
    with transaction() as con:
        con.execute("DELETE FROM reads")
        read_id = con.execute(
            "INSERT INTO reads(title,author,isbn,openlibrary_work_id,rating,read_at,source) "
            "VALUES(?,?,?,?,?,?,'goodreads_csv')",
            (
                "Cien anos de soledad",
                "Gabriel Garcia Marquez (Author)",
                "",
                work_id,
                5.0,
                "2024-06-01",
            ),
        ).lastrowid

    clear_calls = []
    orig_clear = ingestion._clear_contradicted_read_work_id

    def spy_clear(*args, **kwargs):
        clear_calls.append(args)
        return orig_clear(*args, **kwargs)

    monkeypatch.setattr(ingestion, "_clear_contradicted_read_work_id", spy_clear)

    respx.get(f"https://{PINNED_ADDRESS}{work_id}.json").mock(
        return_value=httpx.Response(
            200,
            json={
                "key": work_id,
                "title": "Cien años de soledad",
                "description": {"value": "Seven generations of the Buendía family."},
                "authors": [{"author": {"key": "/authors/OL9999A"}}],
                "subjects": ["Fiction", "Magical realism"],
            },
        )
    )
    respx.get(f"https://{PINNED_ADDRESS}/authors/OL9999A.json").mock(
        return_value=httpx.Response(200, json={"name": "Gabriel García Márquez"})
    )

    stats = asyncio.run(ingestion.refresh_read_metadata(limit=5))
    assert stats["checked"] == 1
    assert stats["updated"] == 1
    assert clear_calls == []
    assert row("SELECT openlibrary_work_id FROM reads WHERE id=?", (read_id,)) == {
        "openlibrary_work_id": work_id
    }
    assert row("SELECT verified_work_id,description FROM read_metadata WHERE read_id=?", (read_id,)) == {
        "verified_work_id": work_id,
        "description": "Seven generations of the Buendía family.",
    }
    # Cached read metadata should not be marked due again on diacritic/role differences.
    assert ingestion.read_metadata_refresh_remaining() == 0




def _add_read_with_work_id(work_id: str) -> int:
    with transaction() as con:
        return int(
            con.execute(
                "INSERT INTO reads(title,author,rating,isbn,source,openlibrary_work_id) "
                "VALUES(?,?,?,?,?,?)",
                ("Sparse Book", "Test Author", 4, ISBN13, "manual", work_id),
            ).lastrowid
        )


def _age_metadata_check(read_id: int, **age) -> None:
    with transaction() as con:
        con.execute(
            "UPDATE read_metadata SET metadata_checked_at=? WHERE read_id=?",
            ((datetime.now(UTC) - timedelta(**age)).isoformat(), read_id),
        )


@respx.mock
def test_verified_work_without_details_is_not_looked_up_again_until_the_retry_window(
    database, monkeypatch
):
    """A match with no description, genres, cover or date must not loop forever."""
    pin_openlibrary_dns(monkeypatch)
    read_id = _add_read_with_work_id("/works/OL77W")
    work = respx.get(f"https://{PINNED_ADDRESS}/works/OL77W.json").mock(
        return_value=httpx.Response(
            200,
            json={
                "key": "/works/OL77W",
                "title": "Sparse Book",
                "authors": [{"author": {"key": "/authors/OL77A"}}],
            },
        )
    )
    respx.get(f"https://{PINNED_ADDRESS}/authors/OL77A.json").mock(
        return_value=httpx.Response(
            200, json={"key": "/authors/OL77A", "name": "Test Author"}
        )
    )

    # The first refresh and the later re-verification must both settle.
    for expected_calls in (1, 2):
        result = asyncio.run(ingestion.refresh_read_metadata())
        assert (result["checked"], result["remaining"]) == (1, 0)
        assert work.call_count == expected_calls
        _age_metadata_check(read_id, days=2)
        assert ingestion.read_metadata_refresh_remaining() == 0
        _age_metadata_check(read_id, days=31)
        assert ingestion.read_metadata_refresh_remaining() == 1


@pytest.mark.parametrize(
    "provenance",
    [
        "{}",
        "[]",
        '{"source_payloads":[{"provider":"openlibrary","provider_id":"/works/OL77W",'
        '"payload":{"title":"Another Book","authors":["Someone Else"]}}]}',
        '{"fetch_trace":[{"provider":"openlibrary","query_kind":"verified_work_id",'
        '"status":"matched"}]}',
    ],
)
@pytest.mark.parametrize("cached_work_id", ["/works/OL77W", "/works/OL88W", ""])
def test_any_completed_lookup_waits_before_the_same_book_is_retried(
    database, provenance, cached_work_id
):
    """Whatever a lookup saved, an unchanged book is never due again immediately."""
    read_id = _add_read_with_work_id("/works/OL77W")
    read = row("SELECT * FROM reads WHERE id=?", (read_id,))
    with transaction() as con:
        con.execute(
            "INSERT INTO read_metadata(read_id,verified_work_id,identity_hash,"
            "metadata_provenance,metadata_checked_at) VALUES(?,?,?,?,?)",
            (
                read_id,
                cached_work_id,
                read_metadata_identity_hash(read),
                provenance,
                datetime.now(UTC).isoformat(),
            ),
        )
    assert ingestion.read_metadata_refresh_remaining() == 0

    with transaction() as con:
        con.execute("UPDATE reads SET title='Corrected title' WHERE id=?", (read_id,))
    assert ingestion.read_metadata_refresh_remaining() == 1


def test_rejected_work_id_is_not_reassigned_immediately(database):
    """Otherwise the two lookup jobs could hand the same bad ID back and forth."""
    read_id = _add_read_with_work_id("/works/OL77W")
    with transaction() as con:
        source_id = con.execute(
            "INSERT INTO sources(name,kind,url,enabled) VALUES('Test','web','https://example.com/x',1)"
        ).lastrowid
        candidate_id = con.execute(
            "INSERT INTO candidates(title,author,status,normalized_key,source_id) "
            "VALUES('Different Book','Test Author','recommended','different',?)",
            (source_id,),
        ).lastrowid
        con.execute(
            "INSERT OR REPLACE INTO candidate_quality(candidate_id,quality_status,openlibrary_work_id) "
            "VALUES(?,'accepted','/works/OL99W')",
            (candidate_id,),
        )
    with transaction() as con:
        con.execute("UPDATE reads SET openlibrary_work_id='' WHERE id=?", (read_id,))
    # Without a rejection this book is a normal target for the ID job.
    assert ingestion.read_work_identities_refresh_remaining() == 1

    with transaction() as con:
        con.execute(
            "UPDATE reads SET openlibrary_work_id='/works/OL77W' WHERE id=?", (read_id,)
        )
    read = row("SELECT * FROM reads WHERE id=?", (read_id,))
    assert ingestion._clear_contradicted_read_work_id(dict(read))
    assert ingestion.read_work_identities_refresh_remaining() == 0
