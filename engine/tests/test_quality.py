import asyncio
import json
from pathlib import Path
from datetime import UTC, datetime

import httpx
import pytest
import respx

from afterword_engine.covers import GOOGLE_BOOKS_SEARCH, OPEN_LIBRARY_SEARCH
from afterword_engine.config import settings
from afterword_engine.database import initialize, row, rows, transaction
from afterword_engine.isbn import normalize_isbn_identifier
from afterword_engine.quality import (
    APPLE_BOOKS_SEARCH,
    CATALOG_QUARANTINE_RETRY_DAYS,
    QUALITY_VERSION,
    _apple_books_match,
    _author_similarity,
    _dedupe_and_hide,
    _fetch_catalog_json,
    _google_books_match,
    _open_library_match,
    _provider_match,
    _select_best_provider_match,
    _store_result,
    audit_candidates,
    candidate_quality_audit_candidates,
    canonical_isbn,
    has_candidate_quality_audit_candidates,
    local_flags,
)
from afterword_engine.scoring import score_all


@pytest.fixture()
def database(tmp_path: Path):
    settings.db = str(tmp_path / "quality.db")
    initialize()
    return settings.db


def add_candidate(
    title,
    author,
    *,
    source_url="https://example.com/book",
    status="new",
    isbn13="",
    isbn10="",
):
    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE url='builtin://upcoming'"
        ).fetchone()[0]
        return con.execute(
            "INSERT INTO candidates(title,author,source_url,source_id,status,isbn13,isbn10,normalized_key) VALUES(?,?,?,?,?,?,?,?)",
            (title, author, source_url, source_id, status, isbn13, isbn10, f"quality-{title}-{author}"),
        ).lastrowid


def test_isbn_validation_and_local_quality(database):
    assert canonical_isbn("978-0-06-112008-4") == "9780061120084"
    assert canonical_isbn("9780061120085") == ""
    assert normalize_isbn_identifier("0-306-40615-2") == "0306406152"
    assert normalize_isbn_identifier("9780061120085") == "9780061120085"
    assert "unknown_author" in local_flags({"title": "A Book", "author": "Unknown author"})
    assert "noise_title" in local_flags({"title": "Coming soon", "author": "A Writer"})
    assert _author_similarity("A Writer", "B Writer") < 0.65
    assert _author_similarity("J.R.R. Tolkien", "John Ronald Tolkien") >= 0.65


@respx.mock
def test_audit_accepts_catalog_match_and_persists_identifier(database):
    candidate_id = add_candidate("A Book", "A Writer")
    with transaction() as con:
        con.execute("UPDATE candidates SET genres=? WHERE id=?", ('["Source genre"]', candidate_id))
    respx.get(OPEN_LIBRARY_SEARCH).mock(
        return_value=httpx.Response(
            200,
            json={
                "docs": [
                    {
                        "key": "/works/OL1W",
                        "title": "A Book",
                        "author_name": ["A Writer"],
                        "isbn": ["0307474275"],
                        "first_publish_year": 2010,
                        "first_sentence": ["A checked catalog summary."],
                        "subject": ["Literary fiction", "Family life"],
                    }
                ]
            },
        )
    )
    respx.get(GOOGLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"items": []}))

    result = asyncio.run(audit_candidates(only_pending=False))
    quality = row("SELECT * FROM candidate_quality WHERE candidate_id=?", (candidate_id,))
    assert result["audited"] >= 1
    assert quality["quality_status"] == "accepted"
    assert quality["isbn13"] == "9780307474278"
    assert quality["work_id"] == "/works/OL1W"
    assert row("SELECT status FROM candidates WHERE id=?", (candidate_id,))["status"] == "new"
    candidate = row("SELECT description,release_date,date_kind,genres FROM candidates WHERE id=?", (candidate_id,))
    assert candidate["description"] == "A checked catalog summary."
    assert candidate["release_date"] == "2010-01-01"
    assert candidate["date_kind"] == "year"
    assert json.loads(candidate["genres"]) == ["Source genre", "Literary fiction", "Family life"]
    provenance = rows(
        "SELECT field,provider,provider_id,source_payload FROM metadata_field_provenance WHERE entity_type='candidate' AND entity_id=?",
        (candidate_id,),
    )
    assert {item["field"] for item in provenance} >= {"description", "genres"}
    description_source = next(item for item in provenance if item["field"] == "description")
    assert description_source["provider"] == "openlibrary"
    assert description_source["provider_id"] == "/works/OL1W"
    assert json.loads(description_source["source_payload"])["payload"]["opening_sentence"] == "A checked catalog summary."


@pytest.mark.usefixtures("google_books_key")
@respx.mock
def test_audit_tries_source_isbn_before_title_author_search(database):
    candidate_id = add_candidate(
        "Recovered Book",
        "A Writer",
        isbn13="9780307474278",
        isbn10="0307474275",
    )
    def openlibrary_response(request):
        return httpx.Response(
            200,
            json={
                "docs": [
                    {
                        "key": "/works/OLISBN",
                        "title": "Recovered Book",
                        "author_name": ["A Writer"],
                        "isbn": ["0307474275"],
                        "first_publish_year": 2010,
                    }
                ]
            },
        )

    def google_response(request):
        if request.url.params.get("q", "").startswith("isbn:"):
            info = {
                "title": "Recovered Book",
                "authors": ["A Writer"],
                "description": "Wrong ISBN metadata must be rejected.",
                "industryIdentifiers": [{"type": "ISBN_13", "identifier": "9780061120084"}],
            }
            return httpx.Response(200, json={"items": [{"id": "wrong-volume", "volumeInfo": info}]})
        info = {
            "title": "Recovered Book",
            "authors": ["A Writer"],
            "description": "Verified fallback synopsis.",
            "categories": ["Historical fiction"],
            "publishedDate": "2010",
            "imageLinks": {"thumbnail": "https://books.google.com/books/content?id=verified-volume"},
        }
        return httpx.Response(200, json={"items": [{"id": "verified-volume", "volumeInfo": info}]})

    isbn_route = respx.get(OPEN_LIBRARY_SEARCH).mock(side_effect=openlibrary_response)
    google_route = respx.get(GOOGLE_BOOKS_SEARCH).mock(side_effect=google_response)

    asyncio.run(audit_candidates(only_pending=False))

    quality = row("SELECT * FROM candidate_quality WHERE candidate_id=?", (candidate_id,))
    candidate = row("SELECT * FROM candidates WHERE id=?", (candidate_id,))
    assert quality["quality_status"] == "accepted"
    assert quality["isbn13"] == "9780307474278"
    assert quality["provider"] == "openlibrary"
    assert quality["provider_id"] == "/works/OLISBN"
    assert quality["metadata_provider"] == "google_books"
    assert quality["metadata_provider_id"] == "verified-volume"
    assert candidate["description"] == "Verified fallback synopsis."
    assert "Wrong ISBN metadata" not in candidate["description"]
    isbn_call = next(
        call
        for call in isbn_route.calls
        if call.request.url.params.get("isbn") == "9780307474278"
    )
    assert "title" not in isbn_call.request.url.params
    assert any(
        call.request.url.params.get("title") == "Recovered Book"
        for call in isbn_route.calls
    )
    assert any(call.request.url.params.get("q", "").startswith("isbn:") for call in google_route.calls)
    assert any(call.request.url.params.get("q", "").startswith("intitle:") for call in google_route.calls)


@respx.mock
def test_provider_unavailable_quarantine_retries_after_backoff(database):
    candidate_id = add_candidate(
        "Rate Limited Candidate",
        "A Writer",
        isbn13="9780307474278",
        isbn10="0307474275",
    )
    respx.get(OPEN_LIBRARY_SEARCH).mock(return_value=httpx.Response(429, json={"error": "rate limited"}))
    respx.get(GOOGLE_BOOKS_SEARCH).mock(return_value=httpx.Response(429, json={"error": "quota"}))

    asyncio.run(audit_candidates(only_pending=False))
    quality = row("SELECT quality_status,flags_json,audited_at FROM candidate_quality WHERE candidate_id=?", (candidate_id,))
    assert quality["quality_status"] == "quarantine"
    assert "catalog_provider_unavailable" in json.loads(quality["flags_json"])
    assert asyncio.run(audit_candidates(only_pending=True))["audited"] == 0

    with transaction() as con:
        con.execute(
            "UPDATE candidate_quality SET audited_at='2000-01-01 00:00:00' WHERE candidate_id=?",
            (candidate_id,),
        )
    assert asyncio.run(audit_candidates(only_pending=True))["audited"] >= 1
    quality = row("SELECT audited_at FROM candidate_quality WHERE candidate_id=?", (candidate_id,))
    assert datetime.fromisoformat(quality["audited_at"]) > datetime(2000, 1, 1)
    assert asyncio.run(audit_candidates(only_pending=True))["audited"] == 0


def test_bounded_quality_recovery_selects_due_rows_and_skips_curated(database):
    assert QUALITY_VERSION == "candidate-quality-v7"
    old_accepted = add_candidate("Old Accepted ISBN", "A Writer", isbn13="9780307474278")
    old_quarantine = add_candidate("Old Quarantine ISBN", "A Writer", isbn10="0307474275")
    quality_isbn_accepted = add_candidate("Old Accepted Quality ISBN", "A Writer")
    quality_isbn_quarantine = add_candidate("Old Quarantine Quality ISBN", "A Writer")
    other_stamp_catalog_accepted = add_candidate("Other Stamp Catalog Accepted Without ISBN", "A Writer")
    v4_no_isbn_catalog_accepted = add_candidate("V4 Catalog Accepted Without ISBN", "A Writer")
    v4_no_isbn_unattributed = add_candidate("V4 Unattributed Accepted Without ISBN", "A Writer")
    v4_no_isbn_quarantine = add_candidate("V4 Quarantine Without ISBN", "A Writer")
    expired_v4_no_isbn_quarantine = add_candidate("Expired V4 Quarantine Without ISBN", "A Writer")
    expired_current_quarantine = add_candidate("Expired Current Quarantine", "A Writer")
    fresh_current_quarantine = add_candidate("Fresh Current Quarantine", "A Writer")
    invalid_isbn = add_candidate("Invalid ISBN", "A Writer", isbn13="9780307474279")
    current_accepted = add_candidate("Current Accepted Without ISBN", "A Writer")
    curated = add_candidate("Curated Seed", "A Writer", isbn13="9780307474278")
    expired_outage = add_candidate("Expired Outage", "A Writer")
    expired_accepted_outage = add_candidate("Expired Accepted Outage", "A Writer")
    fresh_outage = add_candidate("Fresh Outage", "A Writer", isbn13="9780307474278")
    fresh_accepted_outage = add_candidate("Fresh Accepted Outage", "A Writer")
    pending = add_candidate("Pending Without ISBN", "A Writer")
    legacy_pending = add_candidate("Legacy Pending Without ISBN", "A Writer")
    reference_time = datetime(2026, 10, 2, tzinfo=UTC)

    with transaction() as con:
        for candidate_id, status, version in (
            (old_accepted, "accepted", "candidate-quality-v3"),
            (old_quarantine, "quarantine", "candidate-quality-v2"),
            (quality_isbn_accepted, "accepted", "candidate-quality-v3"),
            (quality_isbn_quarantine, "quarantine", "candidate-quality-v2"),
            (other_stamp_catalog_accepted, "accepted", "candidate-quality-v8"),
            (v4_no_isbn_catalog_accepted, "accepted", "candidate-quality-v4"),
            (v4_no_isbn_unattributed, "accepted", "candidate-quality-v4"),
            (v4_no_isbn_quarantine, "quarantine", "candidate-quality-v4"),
            (expired_v4_no_isbn_quarantine, "quarantine", "candidate-quality-v4"),
            (expired_current_quarantine, "quarantine", QUALITY_VERSION),
            (fresh_current_quarantine, "quarantine", QUALITY_VERSION),
            (invalid_isbn, "accepted", "candidate-quality-v3"),
            (current_accepted, "accepted", QUALITY_VERSION),
            (curated, "accepted", "builtin-curated-v1"),
            (expired_outage, "quarantine", QUALITY_VERSION),
            (expired_accepted_outage, "accepted", QUALITY_VERSION),
            (fresh_outage, "quarantine", QUALITY_VERSION),
            (fresh_accepted_outage, "accepted", QUALITY_VERSION),
            (pending, "pending", QUALITY_VERSION),
            (legacy_pending, "accepted", "legacy-pending-audit-v1"),
        ):
            con.execute(
                "UPDATE candidate_quality SET quality_status=?,audit_version=? WHERE candidate_id=?",
                (status, version, candidate_id),
            )
        for cat_cid, work_id in (
            (other_stamp_catalog_accepted, "/works/OLV8W"),
            (v4_no_isbn_catalog_accepted, "/works/OLV4W"),
        ):
            con.execute(
                "UPDATE candidate_quality SET provider='openlibrary',provider_id=? WHERE candidate_id=?",
                (work_id, cat_cid),
            )
        for fresh_quar_cid in (v4_no_isbn_quarantine, fresh_current_quarantine):
            con.execute(
                "UPDATE candidate_quality SET flags_json=?,audited_at=? WHERE candidate_id=?",
                ('["catalog_unmatched"]', "2026-09-25 12:00:00", fresh_quar_cid),
            )
        for expired_quar_cid in (expired_v4_no_isbn_quarantine, expired_current_quarantine):
            con.execute(
                "UPDATE candidate_quality SET flags_json=?,audited_at=? WHERE candidate_id=?",
                ('["catalog_unmatched"]', "2026-09-10 12:00:00", expired_quar_cid),
            )
        for outage_cid in (expired_outage, expired_accepted_outage):
            con.execute(
                "UPDATE candidate_quality SET flags_json=?,audited_at=? WHERE candidate_id=?",
                ('["catalog_provider_unavailable"]', "2026-09-30T22:00:00+00:00", outage_cid),
            )
        for fresh_cid in (fresh_outage, fresh_accepted_outage):
            con.execute(
                "UPDATE candidate_quality SET flags_json=?,audited_at=? WHERE candidate_id=?",
                ('["catalog_provider_unavailable"]', "2026-10-01T12:00:00+00:00", fresh_cid),
            )
        con.execute(
            "UPDATE candidate_quality SET isbn13=? WHERE candidate_id=?",
            ("9780307474278", quality_isbn_accepted),
        )
        con.execute(
            "UPDATE candidate_quality SET isbn10=? WHERE candidate_id=?",
            ("0307474275", quality_isbn_quarantine),
        )
        source_id = con.execute("SELECT id FROM sources WHERE url='builtin://upcoming'").fetchone()[0]
        for index in range(55):
            cursor = con.execute(
                "INSERT INTO candidates(title,author,source_url,source_id,status,normalized_key) VALUES(?,?,?,?,?,?)",
                (
                    f"Pending batch {index}",
                    "A Writer",
                    "https://example.com/book",
                    source_id,
                    "new",
                    f"quality-pending-batch-{index}",
                ),
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='pending',audit_version=? WHERE candidate_id=?",
                (QUALITY_VERSION, cursor.lastrowid),
            )

    selected = candidate_quality_audit_candidates(limit=50, now=reference_time)
    selected_ids = {int(item["id"]) for item in selected}
    assert {
        old_accepted,
        old_quarantine,
        quality_isbn_accepted,
        quality_isbn_quarantine,
        other_stamp_catalog_accepted,
        v4_no_isbn_catalog_accepted,
        expired_v4_no_isbn_quarantine,
        expired_current_quarantine,
        expired_outage,
        expired_accepted_outage,
        pending,
        legacy_pending,
    } <= selected_ids
    selected_by_id = {int(item["id"]): item for item in selected}
    assert selected_by_id[quality_isbn_accepted]["isbn13"] == ""
    assert selected_by_id[quality_isbn_quarantine]["isbn10"] == ""
    assert invalid_isbn not in selected_ids
    assert v4_no_isbn_unattributed not in selected_ids
    assert v4_no_isbn_quarantine not in selected_ids
    assert fresh_current_quarantine not in selected_ids
    assert current_accepted not in selected_ids
    assert curated not in selected_ids
    assert fresh_outage not in selected_ids
    assert fresh_accepted_outage not in selected_ids

    manual_retry_ids = {
        int(item["id"])
        for item in candidate_quality_audit_candidates(
            limit=50, now=reference_time, include_quarantined=True
        )
    }
    assert {v4_no_isbn_quarantine, fresh_current_quarantine} <= manual_retry_ids
    assert curated not in manual_retry_ids
    assert invalid_isbn not in manual_retry_ids
    assert len(candidate_quality_audit_candidates(limit=500, now=reference_time)) == 50
    assert has_candidate_quality_audit_candidates(now=reference_time)


@respx.mock
def test_audit_quarantines_unmatched_candidate_and_hides_it(database):
    candidate_id = add_candidate("No Catalog Match", "A Writer")
    respx.get(OPEN_LIBRARY_SEARCH).mock(return_value=httpx.Response(200, json={"docs": []}))
    respx.get(GOOGLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"items": []}))
    respx.get(APPLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"results": []}))

    asyncio.run(audit_candidates(only_pending=False))
    quality = row("SELECT * FROM candidate_quality WHERE candidate_id=?", (candidate_id,))
    assert quality["quality_status"] == "quarantine"
    assert "catalog_unmatched" in json.loads(quality["flags_json"])
    from afterword_engine.main import recommendation_list

    assert candidate_id not in {item["id"] for item in recommendation_list(limit=None)}


def test_quality_dedupes_accepted_rows_by_shared_work_and_isbn(database):
    first = add_candidate("First Edition", "A Writer")
    same_work = add_candidate("Second Edition", "A Writer")
    same_isbn = add_candidate("Catalog Alias", "Another Author")
    with transaction() as con:
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.7,"
            "provider='openlibrary',work_id='/works/OL123W' WHERE candidate_id=?",
            (first,),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.9,"
            "provider='openlibrary',work_id='/works/OL123W',isbn13='9780306406157',"
            "isbn_verified=1 "
            "WHERE candidate_id=?",
            (same_work,),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.8,"
            "isbn13='9780306406157',isbn_verified=1 WHERE candidate_id=?",
            (same_isbn,),
        )
        con.execute("UPDATE candidates SET isbn13='9780306406157' WHERE id=?", (first,))
        changed = _dedupe_and_hide(con)

    assert changed == 2
    assert row("SELECT status FROM candidates WHERE id=?", (first,))["status"] == "hidden"
    assert row("SELECT quality_status FROM candidate_quality WHERE candidate_id=?", (first,))["quality_status"] == "accepted"
    assert row("SELECT status FROM candidates WHERE id=?", (same_work,))["status"] == "new"
    assert row("SELECT status FROM candidates WHERE id=?", (same_isbn,))["status"] == "hidden"
    assert row("SELECT quality_status FROM candidate_quality WHERE candidate_id=?", (same_isbn,))["quality_status"] == "accepted"


@respx.mock
def test_initialize_backfills_quarantined_amazon_candidate_for_retry(database):
    candidate_id = add_candidate(
        "Legacy Upcoming Book",
        "A Writer",
        source_url="https://www.amazon.com/gp/product/0061120081?tag=bookward",
    )
    with transaction() as con:
        source_id = con.execute(
            "INSERT INTO sources(name,url) VALUES(?,?) RETURNING id",
            ("Legacy Amazon source", "https://example.com/legacy-amazon"),
        ).fetchone()[0]
        con.execute("UPDATE candidates SET source_id=? WHERE id=?", (source_id, candidate_id))
        con.execute(
            "UPDATE candidate_quality SET quality_status='quarantine',audit_version='candidate-quality-v1' WHERE candidate_id=?",
            (candidate_id,),
        )

    initialize()
    candidate = row("SELECT * FROM candidates WHERE id=?", (candidate_id,))
    quality = row("SELECT * FROM candidate_quality WHERE candidate_id=?", (candidate_id,))
    assert candidate["isbn13"] == "9780061120084"
    assert candidate["isbn10"] == "0061120081"
    assert quality["quality_status"] == "quarantine"

    respx.get(OPEN_LIBRARY_SEARCH).mock(
        return_value=httpx.Response(
            200,
            json={
                "docs": [
                    {
                        "key": "/works/OLLEGACY",
                        "title": "Legacy Upcoming Book",
                        "author_name": ["A Writer"],
                    }
                ]
            },
        )
    )
    result = asyncio.run(audit_candidates(only_pending=True))
    quality = row("SELECT * FROM candidate_quality WHERE candidate_id=?", (candidate_id,))
    assert result["accepted"] >= 1
    assert quality["quality_status"] == "accepted"


@respx.mock
def test_isbn_recovery_does_not_reaudit_accepted_candidates(database):
    quarantined_id = add_candidate(
        "Recoverable Book",
        "A Writer",
        isbn13="9780307474278",
        isbn10="0307474275",
    )
    accepted_id = add_candidate("Already Accepted", "A Different Writer")
    with transaction() as con:
        con.execute(
            "UPDATE candidate_quality SET quality_status='quarantine',audit_version='candidate-quality-v1' WHERE candidate_id=?",
            (quarantined_id,),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',audit_version=? WHERE candidate_id=?",
            (QUALITY_VERSION, accepted_id),
        )
    accepted_before = row("SELECT * FROM candidate_quality WHERE candidate_id=?", (accepted_id,))

    isbn_route = respx.get(OPEN_LIBRARY_SEARCH).mock(
        return_value=httpx.Response(
            200,
            json={
                "docs": [
                    {
                        "key": "/works/OLRECOVERED",
                        "title": "Recoverable Book",
                        "author_name": ["A Writer"],
                    }
                ]
            },
        )
    )

    result = asyncio.run(audit_candidates(only_pending=True))

    assert result["audited"] == 1
    assert row("SELECT quality_status FROM candidate_quality WHERE candidate_id=?", (quarantined_id,))["quality_status"] == "accepted"
    accepted_quality = row("SELECT * FROM candidate_quality WHERE candidate_id=?", (accepted_id,))
    assert accepted_quality["quality_status"] == "accepted"
    assert accepted_quality["audit_version"] == accepted_before["audit_version"]
    assert any(call.request.url.params.get("isbn") == "9780307474278" for call in isbn_route.calls)


def test_audit_rejects_malformed_candidate_without_catalog_request(database):
    with transaction() as con:
        con.execute("DELETE FROM candidates")
    candidate_id = add_candidate("Coming soon", "Unknown author")
    result = asyncio.run(audit_candidates(only_pending=False))
    assert result["audited"] == 1
    quality = row("SELECT * FROM candidate_quality WHERE candidate_id=?", (candidate_id,))
    assert quality["quality_status"] == "rejected"
    assert row("SELECT status FROM candidates WHERE id=?", (candidate_id,))["status"] == "rejected"


@pytest.mark.usefixtures("google_books_key")
@respx.mock
def test_audit_circuit_breaks_google_books_rate_limit(database):
    first_id = add_candidate("Unmatched One", "Author One")
    second_id = add_candidate("Unmatched Two", "Author Two")
    with transaction() as con:
        con.execute(
            "UPDATE candidate_quality SET quality_status='pending' WHERE candidate_id IN (?,?)",
            (first_id, second_id),
        )
    respx.get(OPEN_LIBRARY_SEARCH).mock(return_value=httpx.Response(200, json={"docs": []}))
    gb_route = respx.get(GOOGLE_BOOKS_SEARCH).mock(return_value=httpx.Response(429))

    result = asyncio.run(audit_candidates(only_pending=True))
    assert result["audited"] == 2
    assert result["quarantine"] == 2
    assert len(gb_route.calls) == 1
    for cid in (first_id, second_id):
        flags = json.loads(row("SELECT flags_json FROM candidate_quality WHERE candidate_id=?", (cid,))["flags_json"])
        assert "catalog_provider_rate_limited" not in flags


@respx.mock
def test_audit_matches_format_and_parenthetical_series_suffixes(database):
    audiobook_id = add_candidate("Greenlights (Unabridged)", "Matthew McConaughey")
    series_id = add_candidate("The Fellowship of the Ring (Lord of the Rings)", "J. R. R. Tolkien")
    with transaction() as con:
        con.execute(
            "UPDATE candidate_quality SET quality_status='pending' WHERE candidate_id IN (?,?)",
            (audiobook_id, series_id),
        )

    def ol_handler(request):
        title = request.url.params.get("title", "")
        if "Greenlights" in title:
            return httpx.Response(200, json={"docs": [{"key": "/works/OLGREEN", "title": "Greenlights", "author_name": ["Matthew McConaughey"]}]})
        if "Fellowship" in title:
            return httpx.Response(200, json={"docs": [{"key": "/works/OLFOTR", "title": "The Fellowship of the Ring", "author_name": ["J. R. R. Tolkien"]}]})
        return httpx.Response(200, json={"docs": []})

    ol_route = respx.get(OPEN_LIBRARY_SEARCH).mock(side_effect=ol_handler)
    respx.get(GOOGLE_BOOKS_SEARCH).mock(return_value=httpx.Response(429))

    result = asyncio.run(audit_candidates(only_pending=True))
    assert result["accepted"] == 2
    assert all("Unabridged" not in call.request.url.params.get("title", "") for call in ol_route.calls)


def test_audit_skips_disabled_source_candidates(database):
    with transaction() as con:
        con.execute(
            "INSERT INTO sources(name,url,enabled,lifecycle) VALUES('Disabled','https://example.com/disabled',0,'permanent')"
        )
        disabled_source_id = con.execute("SELECT id FROM sources WHERE name='Disabled'").fetchone()[0]
        cursor = con.execute(
            "INSERT INTO candidates(title,author,source_url,source_id,status,normalized_key) VALUES(?,?,?,?,?,?)",
            ("Disabled Book", "Some Author", "https://example.com/disabled/1", disabled_source_id, "new", "disabled-book-1"),
        )
        disabled_cid = cursor.lastrowid
        con.execute(
            "UPDATE candidate_quality SET quality_status='pending',audit_version=? WHERE candidate_id=?",
            (QUALITY_VERSION, disabled_cid),
        )

    selected_ids = {int(item["id"]) for item in candidate_quality_audit_candidates(limit=50)}
    assert disabled_cid not in selected_ids


@pytest.mark.usefixtures("google_books_key")
@respx.mock
def test_audit_recovers_candidate_via_apple_books_when_google_books_rate_limited(database):
    candidate_id = add_candidate("Find Me Where It Ends", "Cassandra Khaw")
    with transaction() as con:
        con.execute("UPDATE sources SET enabled=1 WHERE url='builtin://upcoming'")
        con.execute(
            "UPDATE candidate_quality SET quality_status='pending',audit_version=? WHERE candidate_id=?",
            (QUALITY_VERSION, candidate_id),
        )
    respx.get(OPEN_LIBRARY_SEARCH).mock(return_value=httpx.Response(200, json={"docs": []}))
    respx.get(GOOGLE_BOOKS_SEARCH).mock(return_value=httpx.Response(503))
    respx.get(APPLE_BOOKS_SEARCH).mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    {
                        "trackId": 6758952748,
                        "trackName": "Find Me Where It Ends",
                        "artistName": "Cassandra Khaw",
                        "description": "A haunting contemporary horror novel.",
                        "genres": ["Horror", "Books", "Sci-Fi & Fantasy"],
                        "releaseDate": "2026-10-06T07:00:00Z",
                        "artworkUrl100": "https://is1-ssl.mzstatic.com/image/thumb/Publication211/v4/8c/c0/68/test.jpg/100x100bb.jpg",
                    }
                ]
            },
        )
    )

    result = asyncio.run(audit_candidates(only_pending=True))
    quality = row("SELECT * FROM candidate_quality WHERE candidate_id=?", (candidate_id,))
    candidate = row("SELECT * FROM candidates WHERE id=?", (candidate_id,))
    assert result["accepted"] == 1
    assert quality["quality_status"] == "accepted"
    assert quality["provider"] == "apple_books"
    assert quality["provider_id"] == "6758952748"
    assert quality["work_id"] == "6758952748"
    assert "catalog_primary_unavailable" in json.loads(quality["flags_json"])
    assert candidate["release_date"] == "2026-10-06"
    assert "600x600bb" in candidate["cover_url"]


@pytest.mark.usefixtures("google_books_key")
@respx.mock
def test_google_books_override_preserves_openlibrary_work_id_for_read_overlap_dedupe(database):
    from afterword_engine.quality import _dedupe_and_hide

    candidate_id = add_candidate("The Dispossessed", "Ursula K. Le Guin")
    with transaction() as con:
        con.execute("UPDATE sources SET enabled=1 WHERE url='builtin://upcoming'")
        con.execute(
            "UPDATE candidate_quality SET quality_status='pending',audit_version=? WHERE candidate_id=?",
            (QUALITY_VERSION, candidate_id),
        )

    respx.get(OPEN_LIBRARY_SEARCH).mock(
        return_value=httpx.Response(
            200,
            json={
                "docs": [
                    {
                        "key": "/works/OL59863W",
                        "title": "The Dispossessed",
                        "author_name": ["Ursula Le Guin"],
                        "first_publish_year": 1974,
                        "isbn": ["9780060512750"],
                    }
                ]
            },
        )
    )
    respx.get(GOOGLE_BOOKS_SEARCH).mock(
        return_value=httpx.Response(
            200,
            json={
                "items": [
                    {
                        "id": "gb-vol-dispossessed",
                        "volumeInfo": {
                            "title": "The Dispossessed",
                            "authors": ["Ursula K. Le Guin"],
                            "description": "A physicist travels between twin worlds in search of a unified theory of time.",
                            "publishedDate": "2014-10-14",
                            "categories": ["Science Fiction"],
                            "industryIdentifiers": [
                                {"type": "ISBN_13", "identifier": "9780061054884"},
                            ],
                            "imageLinks": {
                                "thumbnail": "https://books.google.com/books/content?id=gb-vol-dispossessed"
                            },
                        },
                    }
                ]
            },
        )
    )

    result = asyncio.run(audit_candidates(only_pending=True))
    assert result["accepted"] == 1
    quality = row("SELECT * FROM candidate_quality WHERE candidate_id=?", (candidate_id,))
    assert quality["provider"] == "google_books"
    assert quality["provider_id"] == "gb-vol-dispossessed"
    assert quality["work_id"] == ""
    assert quality["openlibrary_work_id"] == "/works/OL59863W"
    assert quality["isbn_verified"] == 0

    candidate = row("SELECT * FROM candidates WHERE id=?", (candidate_id,))
    assert candidate["release_date"] == "1974-01-01"

    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,rating,source,openlibrary_work_id) "
            "VALUES('Les Dépossédés','U. Le Guin',5,'goodreads_csv','/works/OL59863W')"
        )
        deduped = _dedupe_and_hide(con)
    assert deduped == 1
    assert row("SELECT status FROM candidates WHERE id=?", (candidate_id,))["status"] == "hidden"
    assert row("SELECT quality_status FROM candidate_quality WHERE candidate_id=?", (candidate_id,))["quality_status"] == "accepted"
    assert "read_overlap" in json.loads(
        row("SELECT flags_json FROM candidate_quality WHERE candidate_id=?", (candidate_id,))["flags_json"]
    )


@pytest.mark.usefixtures("google_books_key")
@respx.mock
def test_google_only_reissue_isbn_recovers_openlibrary_work_id_and_work_date_for_read_dedupe(database):
    from afterword_engine.database import persist_metadata_field_provenance
    from afterword_engine.quality import _dedupe_and_hide

    reissue_isbn = "9780063999992"
    source_dated_isbn = "9780441007318"
    ol_verified_isbn = "9781416556961"

    reissue_id = add_candidate("The Dispossessed", "Ursula K. Le Guin", isbn13=reissue_isbn)
    source_dated_id = add_candidate(
        "The Left Hand of Darkness",
        "Ursula K. Le Guin",
        isbn13=source_dated_isbn,
    )
    ol_verified_id = add_candidate(
        "The Lathe of Heaven",
        "Ursula K. Le Guin",
        isbn13=ol_verified_isbn,
    )
    with transaction() as con:
        source_id = con.execute("SELECT id FROM sources WHERE url='builtin://upcoming'").fetchone()[0]
        con.execute("UPDATE sources SET enabled=1 WHERE id=?", (source_id,))
        con.execute(
            "UPDATE candidates SET release_date='2026-10-14',date_kind='day' WHERE id=?",
            (reissue_id,),
        )
        persist_metadata_field_provenance(
            con,
            "candidate",
            reissue_id,
            "release_date",
            {
                "metadata_provenance": {
                    "fields": {
                        "release_date": {
                            "provider": "google_books",
                            "provider_id": "gb-reissue-dispossessed",
                            "kind": "day",
                        }
                    },
                    "fetch_trace": [],
                    "source_payloads": [],
                }
            },
            default_provider="google_books",
            default_provider_id="gb-reissue-dispossessed",
        )
        con.execute(
            "UPDATE candidates SET release_date='2026-11-01',date_kind='source' WHERE id=?",
            (source_dated_id,),
        )
        persist_metadata_field_provenance(
            con,
            "candidate",
            source_dated_id,
            "release_date",
            {
                "metadata_provenance": {
                    "fields": {
                        "release_date": {
                            "provider": "source",
                            "provider_id": str(source_id),
                            "kind": "source_item",
                        }
                    },
                    "fetch_trace": [],
                    "source_payloads": [],
                }
            },
            default_provider="source",
            default_provider_id=str(source_id),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='pending',audit_version=? "
            "WHERE candidate_id IN (?,?,?)",
            (QUALITY_VERSION, reissue_id, source_dated_id, ol_verified_id),
        )

    def ol_handler(request):
        isbn = request.url.params.get("isbn", "")
        title = request.url.params.get("title", "")
        if isbn == ol_verified_isbn:
            return httpx.Response(
                200,
                json={
                    "docs": [
                        {
                            "key": "/works/OL59852W",
                            "title": "The Lathe of Heaven",
                            "author_name": ["Ursula K. Le Guin"],
                            "isbn": [ol_verified_isbn],
                            "first_publish_year": 1971,
                        }
                    ]
                },
            )
        if isbn:
            return httpx.Response(200, json={"docs": []})
        if "Dispossessed" in title:
            return httpx.Response(
                200,
                json={
                    "docs": [
                        {
                            "key": "/works/OL59863W",
                            "title": "The Dispossessed",
                            "author_name": ["Ursula K. Le Guin"],
                            "first_publish_year": 1974,
                            "isbn": ["9780060512750"],
                            "subject": ["Juvenile Fiction"],
                            "cover_i": 99999,
                        }
                    ]
                },
            )
        if "Left Hand" in title:
            return httpx.Response(
                200,
                json={
                    "docs": [
                        {
                            "key": "/works/OL59864W",
                            "title": "The Left Hand of Darkness",
                            "author_name": ["Ursula K. Le Guin"],
                            "first_publish_date": "1969-03-01",
                            "isbn": ["9780441478125"],
                        }
                    ]
                },
            )
        if "Lathe" in title:
            return httpx.Response(
                200,
                json={
                    "docs": [
                        {
                            "key": "/works/OL999999W",
                            "title": "The Lathe of Heaven",
                            "author_name": ["Ursula K. Le Guin"],
                            "first_publish_year": 2025,
                            "isbn": ["9780061120084"],
                        }
                    ]
                },
            )
        return httpx.Response(200, json={"docs": []})

    def gb_handler(request):
        q = request.url.params.get("q", "")
        if f"isbn:{reissue_isbn}" in q:
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "id": "gb-reissue-dispossessed",
                            "volumeInfo": {
                                "title": "The Dispossessed",
                                "authors": ["Ursula K. Le Guin"],
                                "description": "A physicist travels between twin worlds in search of a unified theory of time.",
                                "publishedDate": "2026-10-14",
                                "categories": ["Science Fiction"],
                                "industryIdentifiers": [
                                    {"type": "ISBN_13", "identifier": reissue_isbn},
                                ],
                                "imageLinks": {
                                    "thumbnail": "https://books.google.com/books/content?id=gb-reissue-dispossessed"
                                },
                            },
                        }
                    ]
                },
            )
        if f"isbn:{source_dated_isbn}" in q:
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "id": "gb-reissue-lefthand",
                            "volumeInfo": {
                                "title": "The Left Hand of Darkness",
                                "authors": ["Ursula K. Le Guin"],
                                "description": "An envoy visits the winter planet Gethen to invite its nations into an interstellar league.",
                                "publishedDate": "2026-11-01",
                                "categories": ["Science Fiction"],
                                "industryIdentifiers": [
                                    {"type": "ISBN_13", "identifier": source_dated_isbn},
                                ],
                                "imageLinks": {
                                    "thumbnail": "https://books.google.com/books/content?id=gb-reissue-lefthand"
                                },
                            },
                        }
                    ]
                },
            )
        return httpx.Response(200, json={"items": []})

    respx.get(OPEN_LIBRARY_SEARCH).mock(side_effect=ol_handler)
    respx.get(GOOGLE_BOOKS_SEARCH).mock(side_effect=gb_handler)

    result = asyncio.run(audit_candidates(only_pending=True))
    assert result["accepted"] == 3

    reissue_q = row("SELECT * FROM candidate_quality WHERE candidate_id=?", (reissue_id,))
    assert reissue_q["provider"] == "google_books"
    assert reissue_q["provider_id"] == "gb-reissue-dispossessed"
    assert reissue_q["openlibrary_work_id"] == "/works/OL59863W"
    assert reissue_q["isbn13"] == reissue_isbn
    assert reissue_q["isbn_verified"] == 1

    reissue_cand = row("SELECT * FROM candidates WHERE id=?", (reissue_id,))
    assert reissue_cand["release_date"] == "1974-01-01"
    assert reissue_cand["date_kind"] == "year"
    assert reissue_cand["cover_url"] == "https://books.google.com/books/content?id=gb-reissue-dispossessed"
    reissue_genres = {item.casefold() for item in json.loads(reissue_cand["genres"])}
    assert "science fiction" in reissue_genres
    assert "juvenile fiction" not in reissue_genres

    source_dated_q = row("SELECT * FROM candidate_quality WHERE candidate_id=?", (source_dated_id,))
    source_dated_cand = row("SELECT * FROM candidates WHERE id=?", (source_dated_id,))
    assert source_dated_q["openlibrary_work_id"] == "/works/OL59864W"
    assert source_dated_cand["release_date"] == "2026-11-01"
    assert source_dated_cand["date_kind"] == "source"

    ol_verified_q = row("SELECT * FROM candidate_quality WHERE candidate_id=?", (ol_verified_id,))
    ol_verified_cand = row("SELECT * FROM candidates WHERE id=?", (ol_verified_id,))
    assert ol_verified_q["openlibrary_work_id"] == "/works/OL59852W"
    assert ol_verified_cand["release_date"] == "1971-01-01"

    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,rating,source,openlibrary_work_id) "
            "VALUES('Les Dépossédés','U. Le Guin',5,'goodreads_csv','/works/OL59863W')"
        )
        deduped = _dedupe_and_hide(con)
    assert deduped == 1
    assert row("SELECT status FROM candidates WHERE id=?", (reissue_id,))["status"] == "hidden"
    assert "read_overlap" in json.loads(
        row("SELECT flags_json FROM candidate_quality WHERE candidate_id=?", (reissue_id,))["flags_json"]
    )


@respx.mock
def test_unverified_title_search_box_set_isbn_keeps_unread_sequels_eligible(database):
    box_set_isbn = "9780345538376"
    with transaction() as con:
        con.execute("UPDATE sources SET enabled=1 WHERE url='builtin://upcoming'")
        con.execute(
            "INSERT INTO reads(title,author,rating,isbn,source) VALUES(?,?,5,?,'goodreads_csv')",
            ("A Game of Thrones", "George R. R. Martin", box_set_isbn),
        )

    unread_sequel_id = add_candidate("A Clash of Kings", "George R. R. Martin")
    second_sequel_id = add_candidate("A Storm of Swords", "George R. R. Martin")
    verified_duplicate_id = add_candidate(
        "A Game of Thrones (Box Set Edition)",
        "George R. R. Martin",
        isbn13=box_set_isbn,
    )
    with transaction() as con:
        con.execute(
            "UPDATE candidate_quality SET quality_status='pending',audit_version=? "
            "WHERE candidate_id IN (?,?,?)",
            (QUALITY_VERSION, unread_sequel_id, second_sequel_id, verified_duplicate_id),
        )

    def ol_handler(request):
        isbn = request.url.params.get("isbn", "")
        title = request.url.params.get("title", "")
        if isbn == box_set_isbn:
            return httpx.Response(
                200,
                json={
                    "docs": [
                        {
                            "key": "/works/OL257943W",
                            "title": "A Game of Thrones",
                            "author_name": ["George R. R. Martin"],
                            "isbn": [box_set_isbn],
                        }
                    ]
                },
            )
        if "Clash" in title:
            return httpx.Response(
                200,
                json={
                    "docs": [
                        {
                            "key": "/works/OL257942W",
                            "title": "A Clash of Kings",
                            "author_name": ["George R. R. Martin"],
                            "isbn": [box_set_isbn],
                        }
                    ]
                },
            )
        if "Storm" in title:
            return httpx.Response(
                200,
                json={
                    "docs": [
                        {
                            "key": "/works/OL257958W",
                            "title": "A Storm of Swords",
                            "author_name": ["George R. R. Martin"],
                            "isbn": [box_set_isbn],
                        }
                    ]
                },
            )
        return httpx.Response(200, json={"docs": []})

    respx.get(OPEN_LIBRARY_SEARCH).mock(side_effect=ol_handler)
    respx.get(GOOGLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"items": []}))

    asyncio.run(audit_candidates(only_pending=True))

    clash_q = row("SELECT * FROM candidate_quality WHERE candidate_id=?", (unread_sequel_id,))
    storm_q = row("SELECT * FROM candidate_quality WHERE candidate_id=?", (second_sequel_id,))
    dup_q = row("SELECT * FROM candidate_quality WHERE candidate_id=?", (verified_duplicate_id,))
    assert clash_q["isbn13"] == box_set_isbn
    assert clash_q["isbn_verified"] == 0
    assert clash_q["quality_status"] == "accepted"
    assert storm_q["isbn13"] == box_set_isbn
    assert storm_q["isbn_verified"] == 0
    assert storm_q["quality_status"] == "accepted"
    assert row("SELECT status FROM candidates WHERE id=?", (unread_sequel_id,))["status"] == "new"
    assert row("SELECT status FROM candidates WHERE id=?", (second_sequel_id,))["status"] == "new"

    assert dup_q["isbn_verified"] == 0
    assert dup_q["quality_status"] == "rejected"
    assert "read_overlap" in json.loads(dup_q["flags_json"])
    assert row("SELECT status FROM candidates WHERE id=?", (verified_duplicate_id,))["status"] == "rejected"


@respx.mock
def test_audit_rejects_non_equivalent_catalog_isbn10_pairing_for_source_isbn13(database):
    mismatched_id = add_candidate("Station Eleven", "Emily St. John Mandel", isbn13="9780804172448")
    equivalent_id = add_candidate("Sea of Tranquility", "Emily St. John Mandel", isbn13="9780143127550")
    with transaction() as con:
        con.execute("UPDATE sources SET enabled=1 WHERE url='builtin://upcoming'")
        con.execute(
            "UPDATE candidate_quality SET quality_status='pending',audit_version=? WHERE candidate_id IN (?,?)",
            (QUALITY_VERSION, mismatched_id, equivalent_id),
        )

    def ol_handler(request):
        isbn = request.url.params.get("isbn", "")
        if isbn == "9780804172448":
            return httpx.Response(
                200,
                json={
                    "docs": [
                        {
                            "key": "/works/OL17078986W",
                            "title": "Station Eleven",
                            "author_name": ["Emily St. John Mandel"],
                            "isbn": ["9780804172448", "0307474275"],
                        }
                    ]
                },
            )
        if isbn == "9780143127550":
            return httpx.Response(
                200,
                json={
                    "docs": [
                        {
                            "key": "/works/OL24636892W",
                            "title": "Sea of Tranquility",
                            "author_name": ["Emily St. John Mandel"],
                            "isbn": ["9780143127550", "0143127551"],
                        }
                    ]
                },
            )
        return httpx.Response(200, json={"docs": []})

    respx.get(OPEN_LIBRARY_SEARCH).mock(side_effect=ol_handler)
    respx.get(GOOGLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"items": []}))

    asyncio.run(audit_candidates(only_pending=True))
    mismatched_q = row("SELECT * FROM candidate_quality WHERE candidate_id=?", (mismatched_id,))
    assert mismatched_q["isbn13"] == "9780804172448"
    assert mismatched_q["isbn10"] == ""
    assert mismatched_q["isbn_verified"] == 1

    equivalent_q = row("SELECT * FROM candidate_quality WHERE candidate_id=?", (equivalent_id,))
    assert equivalent_q["isbn13"] == "9780143127550"
    assert equivalent_q["isbn10"] == "0143127551"
    assert equivalent_q["isbn_verified"] == 1


def test_bounded_v6_recovery_skips_already_verified_v5_rows_with_work_id_and_reaudits_v4(database):
    legacy_google = add_candidate("Legacy Google Match", "A Writer")
    legacy_ol_v4_needs_pollution_check = add_candidate(
        "Legacy OL v4 Needs Pollution Check", "A Writer", isbn13="9780307474278"
    )
    legacy_ol_verified_v5 = add_candidate("Legacy OL Verified v5", "A Writer", isbn13="9780307474278")
    legacy_ol_no_isbn_v5 = add_candidate("Legacy OL v5 Without ISBN", "A Writer")
    legacy_ol_unverified_isbn_v5 = add_candidate("Legacy OL v5 Unverified Catalog ISBN", "A Writer")
    with transaction() as con:
        con.execute("UPDATE sources SET enabled=1 WHERE url='builtin://upcoming'")
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',audit_version='candidate-quality-v5',"
            "provider='google_books',provider_id='gb-legacy',work_id='gb-legacy',openlibrary_work_id='' "
            "WHERE candidate_id=?",
            (legacy_google,),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',audit_version='candidate-quality-v4',"
            "provider='openlibrary',provider_id='/works/OL999W',work_id='/works/OL999W',"
            "openlibrary_work_id='/works/OL999W',isbn13='9780307474278',isbn_verified=1 WHERE candidate_id=?",
            (legacy_ol_v4_needs_pollution_check,),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',audit_version='candidate-quality-v5',"
            "provider='openlibrary',provider_id='/works/OL998W',work_id='/works/OL998W',"
            "openlibrary_work_id='/works/OL998W',isbn13='9780307474278',isbn_verified=1 WHERE candidate_id=?",
            (legacy_ol_verified_v5,),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',audit_version='candidate-quality-v5',"
            "provider='openlibrary',provider_id='/works/OL997W',work_id='/works/OL997W',"
            "openlibrary_work_id='/works/OL997W',isbn13='',isbn10='',isbn_verified=0 WHERE candidate_id=?",
            (legacy_ol_no_isbn_v5,),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',audit_version='candidate-quality-v5',"
            "provider='openlibrary',provider_id='/works/OL996W',work_id='/works/OL996W',"
            "openlibrary_work_id='/works/OL996W',isbn13='9780345538376',isbn_verified=0 WHERE candidate_id=?",
            (legacy_ol_unverified_isbn_v5,),
        )

    selected_ids = {int(item["id"]) for item in candidate_quality_audit_candidates(limit=50)}
    assert legacy_google in selected_ids
    assert legacy_ol_unverified_isbn_v5 in selected_ids
    assert legacy_ol_v4_needs_pollution_check in selected_ids
    assert legacy_ol_verified_v5 not in selected_ids
    assert legacy_ol_no_isbn_v5 not in selected_ids


@respx.mock
def test_audit_populates_missing_work_dates_and_preserves_source_and_mixed_provenance(database):
    from afterword_engine.database import connect, persist_metadata_field_provenance
    from afterword_engine.publication_year_metadata import attach_publication_years

    undated_id = add_candidate("Classic Undated Reissue", "Agatha Christie")
    source_kind_id = add_candidate("Classic Source Date", "Dorothy L. Sayers")
    mixed_prov_id = add_candidate("Classic Mixed Provenance", "Ngaio Marsh")
    manual_id = add_candidate("Manual Classic", "Margery Allingham")

    with transaction() as con:
        source_id = con.execute("SELECT id FROM sources WHERE url='builtin://upcoming'").fetchone()[0]
        con.execute(
            "UPDATE candidates SET release_date='2023-12-25',date_kind='source' WHERE id=?",
            (source_kind_id,),
        )
        persist_metadata_field_provenance(
            con,
            "candidate",
            source_kind_id,
            "release_date",
            {
                "metadata_provenance": {
                    "fields": {
                        "release_date": {
                            "provider": "source",
                            "provider_id": str(source_id),
                            "kind": "source_item",
                        }
                    },
                    "fetch_trace": [],
                    "source_payloads": [],
                }
            },
            default_provider="source",
            default_provider_id=str(source_id),
        )
        # Mixed provenance set on release_date (source + google_books), with
        # empty description so _store_result runs the selected_fields write path.
        con.execute(
            "UPDATE candidates SET description='',release_date='2020-05-10',date_kind='day' WHERE id=?",
            (mixed_prov_id,),
        )
        for prov_name, prov_id, kind in (
            ("source", str(source_id), "source_item"),
            ("google_books", "gb-mixed-1", "day"),
        ):
            persist_metadata_field_provenance(
                con,
                "candidate",
                mixed_prov_id,
                "release_date",
                {
                    "metadata_provenance": {
                        "fields": {
                            "release_date": {
                                "provider": prov_name,
                                "provider_id": prov_id,
                                "kind": kind,
                            }
                        },
                        "fetch_trace": [],
                        "source_payloads": [],
                    }
                },
                default_provider=prov_name,
                default_provider_id=prov_id,
            )
        con.execute(
            "UPDATE candidates SET release_date='1999-01-01',date_kind='manual' WHERE id=?",
            (manual_id,),
        )

    def openlibrary_side_effect(request):
        title = request.url.params.get("title", "")
        if "Undated" in title:
            return httpx.Response(200, json={"docs": [{
                "key": "/works/OL471579W",
                "title": "Classic Undated Reissue",
                "author_name": ["Agatha Christie"],
                "first_publish_year": 1934,
                "description": "Original 1934 mystery novel.",
                "subject": ["Mystery"],
            }]})
        if "Source Date" in title:
            return httpx.Response(200, json={"docs": [{
                "key": "/works/OL193500W",
                "title": "Classic Source Date",
                "author_name": ["Dorothy L. Sayers"],
                "first_publish_date": "1935-10-01",
                "description": "Original 1935 mystery novel.",
                "subject": ["Mystery"],
            }]})
        if "Mixed" in title:
            return httpx.Response(200, json={"docs": [{
                "key": "/works/OL193700W",
                "title": "Classic Mixed Provenance",
                "author_name": ["Ngaio Marsh"],
                "first_publish_year": 1937,
                "description": "Original 1937 mystery novel.",
                "subject": ["Mystery"],
            }]})
        return httpx.Response(200, json={"docs": [{
            "key": "/works/OL193600W",
            "title": "Manual Classic",
            "author_name": ["Margery Allingham"],
            "first_publish_year": 1936,
            "description": "Original 1936 mystery novel.",
            "subject": ["Mystery"],
        }]})

    respx.get(OPEN_LIBRARY_SEARCH).mock(side_effect=openlibrary_side_effect)
    respx.get(GOOGLE_BOOKS_SEARCH).mock(
        return_value=httpx.Response(200, json={"items": [{
            "id": "reissue-vol",
            "volumeInfo": {
                "title": "Classic Undated Reissue",
                "authors": ["Agatha Christie"],
                "publishedDate": "2023-12-25",
            },
        }]})
    )
    respx.get(APPLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"results": []}))

    asyncio.run(audit_candidates(only_pending=False))

    cand_undated = row("SELECT id,release_date,date_kind FROM candidates WHERE id=?", (undated_id,))
    cand_source = row("SELECT id,release_date,date_kind FROM candidates WHERE id=?", (source_kind_id,))
    cand_mixed = row("SELECT id,description,release_date,date_kind FROM candidates WHERE id=?", (mixed_prov_id,))
    cand_manual = row("SELECT id,release_date,date_kind FROM candidates WHERE id=?", (manual_id,))

    assert cand_undated["release_date"] == "1934-01-01"
    assert cand_undated["date_kind"] == "year"
    assert cand_source["release_date"] == "2023-12-25"
    assert cand_source["date_kind"] == "source"
    assert cand_mixed["description"] == "Original 1937 mystery novel."
    assert cand_mixed["release_date"] == "2020-05-10"
    assert cand_mixed["date_kind"] == "day"
    assert cand_manual["release_date"] == "1999-01-01"
    assert cand_manual["date_kind"] == "manual"

    undated_prov = rows(
        "SELECT provider,provider_id,source_payload FROM metadata_field_provenance "
        "WHERE entity_type='candidate' AND entity_id=? AND field='release_date'",
        (undated_id,),
    )
    assert len(undated_prov) == 1
    assert undated_prov[0]["provider"] == "openlibrary"
    assert undated_prov[0]["provider_id"] == "/works/OL471579W"
    assert json.loads(undated_prov[0]["source_payload"])["field_provenance"]["source_field"] == "first_publish_year"

    source_prov = rows(
        "SELECT provider FROM metadata_field_provenance "
        "WHERE entity_type='candidate' AND entity_id=? AND field='release_date'",
        (source_kind_id,),
    )
    assert [item["provider"] for item in source_prov] == ["source"]

    mixed_prov = rows(
        "SELECT provider,provider_id FROM metadata_field_provenance "
        "WHERE entity_type='candidate' AND entity_id=? AND field='release_date' ORDER BY provider",
        (mixed_prov_id,),
    )
    assert [(item["provider"], item["provider_id"]) for item in mixed_prov] == [
        ("google_books", "gb-mixed-1"),
        ("source", str(source_id)),
    ]
    assert {item["provider"] for item in mixed_prov} == {"google_books", "source"}

    # Both undated candidates (via release_date + OL provenance) and candidates
    # that gained Open Library description provenance resolve verified work years
    # without rewriting existing source release_date values, activating the
    # batch ranker's publication-era gate (ranking.py).
    from types import SimpleNamespace
    from afterword_engine import publication_era_signal
    from afterword_engine.ranking import rank_candidates

    items = [
        {**dict(cand_undated), "title": "Classic Undated Reissue", "author": "Agatha Christie"},
        {**dict(cand_mixed), "title": "Classic Mixed Provenance", "author": "Ngaio Marsh"},
    ]
    with connect() as con:
        attach_publication_years(con, [], items)
    assert items[0]["first_publication_year"] == 1934
    assert items[0]["publication_work_id"] == "/works/OL471579W"
    assert items[1]["first_publication_year"] == 1937
    assert items[1]["publication_work_id"] == "/works/OL193700W"

    reads = [{"id": 1, "title": "Modern Thriller", "author": "Contemporary Writer", "rating": 5}]
    vectors = [[1.0, 0.0]]
    cand_vectors = [[1.0, 0.0], [1.0, 0.0]]
    baseline = rank_candidates(reads, vectors, items, cand_vectors, publication_era=False)
    orig_fit = publication_era_signal.fit_publication_era_signal
    publication_era_signal.fit_publication_era_signal = lambda *_: SimpleNamespace(
        adjustment=lambda year: -1.5 if year and year < 1950 else 0.0,
        diagnostics={"enabled": True, "reason": "validated"},
    )
    try:
        era_ranked = rank_candidates(reads, vectors, items, cand_vectors)
    finally:
        publication_era_signal.fit_publication_era_signal = orig_fit
    assert [entry["score"] for entry in era_ranked] == [
        round(entry["score"] - 1.5, 1) for entry in baseline
    ]


@pytest.mark.usefixtures("google_books_key")
def test_fetch_catalog_json_registers_trace_before_await_and_handles_json_edges():
    observed_mid_flight: list[dict[str, object]] = []

    async def run():
        async with httpx.AsyncClient() as client:
            trace: list[dict[str, object]] = []

            async def inspect_then_fail(req_client, url, *, params):
                assert req_client is client
                assert url == OPEN_LIBRARY_SEARCH
                assert params == {"title": "Probe"}
                observed_mid_flight.extend(dict(entry) for entry in trace)
                raise httpx.ConnectError("offline")

            failed = await _fetch_catalog_json(
                client,
                OPEN_LIBRARY_SEARCH,
                provider="openlibrary",
                query_kind="title_author",
                params={"title": "Probe"},
                trace=trace,
                request=inspect_then_fail,
            )
            assert failed is None
            assert len(observed_mid_flight) == 1
            assert observed_mid_flight[0]["status"] == "request_error"
            assert "http_status" not in observed_mid_flight[0]
            assert trace[0]["status"] == "request_error"
            assert trace[0]["error_type"] == "ConnectError"

        def transport_handler(request: httpx.Request) -> httpx.Response:
            mode = request.url.params.get("title") or request.url.params.get("q") or request.url.params.get("term")
            if "invalid-json" in str(mode):
                return httpx.Response(200, content=b"{not-valid-json")
            if "null-json" in str(mode):
                return httpx.Response(200, content=b"null")
            return httpx.Response(200, content=b"[]")

        async with httpx.AsyncClient(transport=httpx.MockTransport(transport_handler)) as mock_client:
            for provider_fn, expected_provider in (
                (_open_library_match, "openlibrary"),
                (_google_books_match, "google_books"),
                (_apple_books_match, "apple_books"),
            ):
                bad_trace: list[dict[str, object]] = []
                assert await provider_fn("invalid-json", "A Writer", mock_client, trace=bad_trace) is None
                assert bad_trace[0]["provider"] == expected_provider
                assert bad_trace[0]["http_status"] == 200
                assert bad_trace[0]["status"] == "invalid_json"
                assert "error_type" not in bad_trace[0]

                for non_dict_title in ("null-json", "list-json"):
                    empty_trace: list[dict[str, object]] = []
                    assert await provider_fn(non_dict_title, "A Writer", mock_client, trace=empty_trace) is None
                    assert empty_trace[0]["status"] == "no_match"
                    assert empty_trace[0]["matched_count"] == 0

    asyncio.run(run())


@pytest.mark.usefixtures("google_books_key")
@pytest.mark.parametrize(
    ("provider_fn", "status_code", "payload", "expected_status"),
    [
        (_open_library_match, 429, {"error": "throttled"}, "rate_limited"),
        (_open_library_match, 403, {"error": "throttled"}, "credential_error"),
        (_open_library_match, 503, {"error": "throttled"}, "server_error"),
        (_google_books_match, 429, {"error": "throttled"}, "rate_limit_paused"),
        (
            _google_books_match,
            403,
            {
                "error": {
                    "code": 403,
                    "message": "Quota exceeded for quota metric",
                    "errors": [{"reason": "rateLimitExceeded"}],
                }
            },
            "rate_limit_paused",
        ),
        (
            _google_books_match,
            403,
            {
                "error": {
                    "code": 403,
                    "message": "Daily Limit Exceeded",
                    "errors": [{"reason": "quotaExceeded"}],
                }
            },
            "quota_paused",
        ),
        (_google_books_match, 403, {"error": "throttled"}, "credential_error"),
        (_google_books_match, 503, {"error": "throttled"}, "server_error"),
        (_apple_books_match, 403, {"error": "throttled"}, "rate_limited"),
        (_apple_books_match, 429, {"error": "throttled"}, "rate_limited"),
        (_apple_books_match, 503, {"error": "throttled"}, "server_error"),
    ],
)
def test_provider_match_rate_limit_status_sets(provider_fn, status_code, payload, expected_status):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status_code, json=payload)

    async def run():
        trace: list[dict[str, object]] = []
        kwargs = {"google_books_api_key": "secret-google-key"} if provider_fn is _google_books_match else {}
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            result = await provider_fn("A Book", "A Writer", client, trace=trace, **kwargs)
        assert result is None
        assert len(trace) == 1
        if expected_status not in {"quota_paused", "rate_limit_paused"}:
            assert trace[0]["http_status"] == status_code
        assert trace[0]["status"] == expected_status
        assert "secret-google-key" not in json.dumps(trace)

    asyncio.run(run())


def test_select_best_provider_match_four_tuple_ranking_and_ties():
    def candidate(
        provider_id: str,
        *,
        catalog_title: str = "A Book",
        description: str = "Short synopsis.",
        description_kind: str = "synopsis",
        genres: list[str] | None = None,
    ):
        return _provider_match(
            provider="openlibrary",
            provider_id=provider_id,
            work_id=provider_id,
            title="A Book",
            author="A Writer",
            catalog_title=catalog_title,
            catalog_author="A Writer",
            description=description,
            description_kind=description_kind,
            description_source_field="description" if description_kind == "synopsis" else "first_sentence",
            genres=genres or [],
            source_payload={"key": provider_id, "identifiers": ["9780307474278"]},
        )

    # 1. quality_score dominates synopsis/heuristic/genre advantages.
    trace_score: dict[str, object] = {}
    best_score = _select_best_provider_match(
        [
            candidate("lower-score", catalog_title="A Book Subtitle", description="Longer synopsis." * 20, genres=["Fiction", "Drama"]),
            candidate("exact-score", catalog_title="A Book", description="Brief.", description_kind="opening_sentence"),
        ],
        trace_score,
        isbn="9780307474278",
    )
    assert best_score is not None and best_score["provider_id"] == "exact-score"
    assert trace_score["identifier_verified"] is True

    # 2. description_kind == "synopsis" beats non-synopsis at equal quality_score.
    best_kind = _select_best_provider_match(
        [
            candidate("opening", description="Long opening sentence. " * 25, description_kind="opening_sentence", genres=["Fiction", "Drama"]),
            candidate("synopsis", description="Short synopsis.", description_kind="synopsis"),
        ],
        {},
    )
    assert best_kind is not None and best_kind["provider_id"] == "synopsis"

    # 3. description_content_quality_heuristic breaks synopsis ties before genre count.
    best_heuristic = _select_best_provider_match(
        [
            candidate("shorter-synopsis", description="Brief synopsis.", genres=["Fiction", "Drama", "Mystery"]),
            candidate("longer-synopsis", description="Detailed synopsis content. " * 10, genres=["Fiction"]),
        ],
        {},
    )
    assert best_heuristic is not None and best_heuristic["provider_id"] == "longer-synopsis"

    # 4. len(genres) breaks ties when score, kind, and heuristic match; strict > keeps first on full ties.
    tie_trace: dict[str, object] = {}
    best_tie = _select_best_provider_match(
        [
            candidate("fewer-genres", description="Identical synopsis.", genres=["Fiction"]),
            candidate("first-tied-winner", description="Identical synopsis.", genres=["Fiction", "Mystery"]),
            candidate("second-tied-loser", description="Identical synopsis.", genres=["History", "Drama"]),
        ],
        tie_trace,
    )
    assert best_tie is not None and best_tie["provider_id"] == "first-tied-winner"
    assert tie_trace["matched_count"] == 3
    assert best_tie["metadata_provenance"]["fetch_trace"] == [tie_trace]


def test_apple_books_trace_keys_and_early_guards():
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if "NoMatchBook" in request.url.params.get("term", ""):
            return httpx.Response(200, json={"results": []})
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "trackId": 101,
                        "trackName": "Apple Match",
                        "artistName": "A Writer",
                        "description": "Same synopsis.",
                        "genres": ["Books", "Fiction"],
                    },
                    {
                        "trackId": 202,
                        "trackName": "Apple Match",
                        "artistName": "A Writer",
                        "description": "Same synopsis.",
                        "genres": ["Books", "Mystery"],
                    },
                ]
            },
        )

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            guard_trace: list[dict[str, object]] = []
            assert await _apple_books_match("Apple Match", "A Writer", client, isbn="9780307474278", trace=guard_trace) is None
            assert await _apple_books_match("   ", "   ", client, trace=guard_trace) is None
            assert guard_trace == []
            assert calls == []

            matched_trace: list[dict[str, object]] = []
            match = await _apple_books_match("Apple Match", "A Writer", client, media="audiobook", trace=matched_trace)
            assert match is not None
            assert match["provider_id"] == "101"
            assert set(matched_trace[0].keys()) == {
                "provider",
                "fetched_at",
                "query_kind",
                "status",
                "http_status",
                "matched_count",
                "provider_id",
                "available_fields",
            }
            assert matched_trace[0]["query_kind"] == "title_author_audiobook"
            assert matched_trace[0]["status"] == "matched"
            assert matched_trace[0]["matched_count"] == 2
            assert match["metadata_provenance"]["fetch_trace"] == [matched_trace[0]]

            no_match_trace: list[dict[str, object]] = []
            assert await _apple_books_match("NoMatchBook", "A Writer", client, trace=no_match_trace) is None
            assert set(no_match_trace[0].keys()) == {
                "provider",
                "fetched_at",
                "query_kind",
                "status",
                "http_status",
                "matched_count",
            }
            assert no_match_trace[0]["status"] == "no_match"
            assert no_match_trace[0]["matched_count"] == 0

    asyncio.run(run())


@respx.mock
def test_audit_quarantines_homonym_author_without_attaching_wrong_work(database):
    candidate_id = add_candidate("Home", "Marilynne Robinson")
    with transaction() as con:
        con.execute(
            "UPDATE candidate_quality SET quality_status='pending',audit_version=? WHERE candidate_id=?",
            (QUALITY_VERSION, candidate_id),
        )
    assert _author_similarity("Marilynne Robinson", "Michael Robinson") < 0.65

    respx.get(OPEN_LIBRARY_SEARCH).mock(
        return_value=httpx.Response(
            200,
            json={
                "docs": [
                    {
                        "key": "/works/OLHOMONYMW",
                        "title": "Home",
                        "author_name": ["Michael Robinson"],
                        "isbn": ["9780061120084"],
                        "description": "Unrelated homonym book blurb.",
                        "first_publish_year": 2014,
                        "subject": ["Biography"],
                    }
                ]
            },
        )
    )
    respx.get(GOOGLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"items": []}))
    respx.get(APPLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"results": []}))

    result = asyncio.run(audit_candidates(only_pending=True))
    quality = row("SELECT * FROM candidate_quality WHERE candidate_id=?", (candidate_id,))
    candidate = row("SELECT * FROM candidates WHERE id=?", (candidate_id,))

    assert result["quarantine"] == 1
    assert quality["quality_status"] == "quarantine"
    assert quality["author_match"] < 0.65
    assert "catalog_match_ambiguous" in json.loads(quality["flags_json"])
    assert quality["provider"] == ""
    assert quality["provider_id"] == ""
    assert quality["work_id"] == ""
    assert quality["isbn13"] == ""
    assert candidate["description"] == ""
    assert candidate["release_date"] is None


@respx.mock
def test_audit_rejects_derivatives_and_foreign_language_records(database):
    parenthetical_id = add_candidate("Fourth Wing", "Rebecca Yarros")
    prefix_id = add_candidate("Tomorrow, and Tomorrow, and Tomorrow", "Gabrielle Zevin")
    spanish_id = add_candidate("The Shadow Wind", "Carlos Writer")
    with transaction() as con:
        con.execute(
            "UPDATE candidate_quality SET quality_status='pending',audit_version=? WHERE candidate_id IN (?,?,?)",
            (QUALITY_VERSION, parenthetical_id, prefix_id, spanish_id),
        )

    def ol_handler(request):
        assert "language" in request.url.params.get("fields", "").split(",")
        title = request.url.params.get("title", "")
        if "Fourth Wing" in title:
            return httpx.Response(
                200,
                json={
                    "docs": [
                        {
                            "key": "/works/OLGUIDE1W",
                            "title": "Fourth Wing (Summary & Study Guide)",
                            "author_name": ["Rebecca Yarros"],
                            "description": "Chapter-by-chapter study guide.",
                            "language": ["eng"],
                        }
                    ]
                },
            )
        if "Tomorrow" in title:
            return httpx.Response(
                200,
                json={
                    "docs": [
                        {
                            "key": "/works/OLGUIDE2W",
                            "title": "Summary of Tomorrow, and Tomorrow, and Tomorrow",
                            "author_name": ["Gabrielle Zevin"],
                            "description": "Quick summary and analysis.",
                            "language": ["eng"],
                        }
                    ]
                },
            )
        return httpx.Response(
            200,
            json={
                "docs": [
                    {
                        "key": "/works/OLSPANISHW",
                        "title": "The Shadow Wind",
                        "author_name": ["Carlos Writer"],
                        "description": "Una novela en español.",
                        "language": ["spa"],
                    }
                ]
            },
        )

    def gb_handler(request):
        q = request.url.params.get("q", "")
        if "Shadow Wind" in q:
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "id": "spanish-vol",
                            "volumeInfo": {
                                "title": "The Shadow Wind",
                                "authors": ["Carlos Writer"],
                                "description": "Edición española.",
                                "language": "es",
                            },
                        }
                    ]
                },
            )
        return httpx.Response(200, json={"items": []})

    respx.get(OPEN_LIBRARY_SEARCH).mock(side_effect=ol_handler)
    respx.get(GOOGLE_BOOKS_SEARCH).mock(side_effect=gb_handler)
    respx.get(APPLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"results": []}))

    result = asyncio.run(audit_candidates(only_pending=True))
    assert result["audited"] == 3
    assert result["quarantine"] == 3
    for cid in (parenthetical_id, prefix_id, spanish_id):
        quality = row("SELECT * FROM candidate_quality WHERE candidate_id=?", (cid,))
        candidate = row("SELECT * FROM candidates WHERE id=?", (cid,))
        assert quality["quality_status"] == "quarantine"
        assert candidate["description"] == ""


@respx.mock
def test_v5_reaudit_quarantine_clears_catalog_fields_and_preserves_source_fields(database):
    catalog_polluted_id = add_candidate("Home", "Marilynne Robinson")
    source_curated_id = add_candidate("Home", "Marilynne R. Author")
    with transaction() as con:
        source_id = str(con.execute("SELECT id FROM sources WHERE url='builtin://upcoming'").fetchone()[0])
        con.execute(
            "UPDATE candidates SET description=?,cover_url=?,release_date=?,date_kind=?,genres=? WHERE id=?",
            (
                "Polluted homonym synopsis.",
                "https://covers.openlibrary.org/b/id/999-L.jpg",
                "2014-01-01",
                "year",
                json.dumps(["Literary fiction", "Biography"]),
                catalog_polluted_id,
            ),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',audit_version='candidate-quality-v4',"
            "provider='openlibrary',provider_id='/works/OLHOMONYMW',work_id='/works/OLHOMONYMW',"
            "metadata_provider='openlibrary',metadata_provider_id='/works/OLHOMONYMW' WHERE candidate_id=?",
            (catalog_polluted_id,),
        )
        con.execute(
            "INSERT INTO metadata_field_provenance(entity_type,entity_id,field,provider,provider_id,confidence,source_payload) "
            "VALUES('candidate',?,'genres','source',?,1.0,'{}')",
            (catalog_polluted_id, source_id),
        )
        for field, payload in (
            ("description", {"payload": {"description": "Polluted homonym synopsis."}}),
            ("cover_url", {"payload": {"cover_id": "999"}}),
            ("release_date", {"payload": {"publication_date": "2014"}}),
            ("genres", {"payload": {"genres": ["Biography"]}}),
        ):
            con.execute(
                "INSERT INTO metadata_field_provenance(entity_type,entity_id,field,provider,provider_id,confidence,source_payload) "
                "VALUES('candidate',?,?,'openlibrary','/works/OLHOMONYMW',0.94,?)",
                (catalog_polluted_id, field, json.dumps(payload)),
            )

        con.execute(
            "UPDATE candidates SET description=?,cover_url=?,release_date=?,date_kind=?,genres=? WHERE id=?",
            (
                "Curated feed blurb from discovery source.",
                "https://covers.openlibrary.org/b/id/111-L.jpg",
                "2008-09-02",
                "source",
                json.dumps(["Literary fiction"]),
                source_curated_id,
            ),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',audit_version='candidate-quality-v4',"
            "provider='openlibrary',provider_id='/works/OLHOMONYM2W',work_id='/works/OLHOMONYM2W' WHERE candidate_id=?",
            (source_curated_id,),
        )
        for field in ("description", "cover_url", "release_date", "genres"):
            con.execute(
                "INSERT INTO metadata_field_provenance(entity_type,entity_id,field,provider,provider_id,confidence,source_payload) "
                "VALUES('candidate',?,?,'source',?,1.0,'{}')",
                (source_curated_id, field, source_id),
            )

    selected_ids = {int(item["id"]) for item in candidate_quality_audit_candidates(limit=50)}
    assert {catalog_polluted_id, source_curated_id} <= selected_ids

    respx.get(OPEN_LIBRARY_SEARCH).mock(
        return_value=httpx.Response(
            200,
            json={
                "docs": [
                    {
                        "key": "/works/OLHOMONYMW",
                        "title": "Home",
                        "author_name": ["Michael Robinson"],
                        "description": "Polluted homonym synopsis.",
                    }
                ]
            },
        )
    )
    respx.get(GOOGLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"items": []}))
    respx.get(APPLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"results": []}))

    result = asyncio.run(audit_candidates(only_pending=True))
    assert result["quarantine"] == 2

    polluted_after = row("SELECT * FROM candidates WHERE id=?", (catalog_polluted_id,))
    polluted_quality = row("SELECT * FROM candidate_quality WHERE candidate_id=?", (catalog_polluted_id,))
    assert polluted_quality["quality_status"] == "quarantine"
    assert polluted_quality["audit_version"] == QUALITY_VERSION
    assert polluted_quality["work_id"] == ""
    assert polluted_quality["metadata_provider"] == ""
    assert polluted_after["description"] == ""
    assert polluted_after["cover_url"] == ""
    assert polluted_after["release_date"] is None
    assert json.loads(polluted_after["genres"]) == ["Literary fiction"]
    remaining_prov = rows(
        "SELECT field,provider FROM metadata_field_provenance WHERE entity_type='candidate' AND entity_id=?",
        (catalog_polluted_id,),
    )
    assert remaining_prov == [{"field": "genres", "provider": "source"}]

    curated_after = row("SELECT * FROM candidates WHERE id=?", (source_curated_id,))
    assert curated_after["description"] == "Curated feed blurb from discovery source."
    assert curated_after["cover_url"] == "https://covers.openlibrary.org/b/id/111-L.jpg"
    assert curated_after["release_date"] == "2008-09-02"
    assert json.loads(curated_after["genres"]) == ["Literary fiction"]


def test_store_result_replaces_polluted_v4_catalog_description_keeps_source_and_updates_embeddings(database):
    verified_synopsis = (
        "Twenty-year-old Violet Sorrengail was supposed to enter the Scribe Quadrant, "
        "living a quiet life among books and history."
    )
    assert len(verified_synopsis) == 121
    polluted_blurb = (
        "Resumen completo y guía de estudio de Alas de Sangre: análisis detallado de capítulos, "
        "personajes, temas principales y preguntas de discusión para estudiantes y clubes de lectura "
        "que buscan comprender cada escena de esta edición especial en español ya"
    )
    assert len(polluted_blurb) == 251

    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected'")
        con.execute("DELETE FROM reads")
        read_id = con.execute(
            "INSERT INTO reads(title,author,rating,source) VALUES(?,?,?,?)",
            ("Dragonflight", "Anne McCaffrey", 5.0, "test"),
        ).lastrowid
        source_id = str(con.execute("SELECT id FROM sources WHERE url='builtin://upcoming'").fetchone()[0])

    catalog_cid = add_candidate("Fourth Wing", "Rebecca Yarros", isbn13="9781649374042", status="recommended")
    source_cid = add_candidate("Source Curated Fantasy", "Rebecca Yarros", status="recommended")

    with transaction() as con:
        con.execute(
            "UPDATE candidates SET description=?,genres=? WHERE id=?",
            (polluted_blurb, json.dumps(["Fantasy", "Study Aids"]), catalog_cid),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',audit_version='candidate-quality-v4',"
            "provider='google_books',provider_id='spanish-guide',metadata_provider='google_books',"
            "metadata_provider_id='spanish-guide',isbn13='9781649374042' WHERE candidate_id=?",
            (catalog_cid,),
        )
        con.execute(
            "INSERT INTO metadata_field_provenance(entity_type,entity_id,field,provider,provider_id,confidence,source_payload) "
            "VALUES('candidate',?,'description','google_books','spanish-guide',0.95,?)",
            (catalog_cid, json.dumps({"payload": {"description": polluted_blurb}})),
        )
        con.execute(
            "INSERT INTO metadata_field_provenance(entity_type,entity_id,field,provider,provider_id,confidence,source_payload) "
            "VALUES('candidate',?,'genres','google_books','spanish-guide',0.95,?)",
            (catalog_cid, json.dumps({"payload": {"genres": ["Fantasy", "Study Aids"]}})),
        )

        con.execute(
            "UPDATE candidates SET description=?,genres=? WHERE id=?",
            ("Editorial source description that must remain intact.", json.dumps(["Fantasy"]), source_cid),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',audit_version='candidate-quality-v4',"
            "provider='openlibrary',provider_id='/works/OLSOURCEW' WHERE candidate_id=?",
            (source_cid,),
        )
        con.execute(
            "INSERT INTO metadata_field_provenance(entity_type,entity_id,field,provider,provider_id,confidence,source_payload) "
            "VALUES('candidate',?,'description','source',?,1.0,'{}')",
            (source_cid, source_id),
        )

    class TrackingEmbedder:
        name, model = "test", "v5-refresh"

        def __init__(self):
            self.calls: list[str] = []

        async def embed(self, texts):
            self.calls.extend(texts)
            return [[1.0, 0.2] if "Violet Sorrengail" in text else [0.2, 1.0] for text in texts]

    embedder = TrackingEmbedder()
    assert asyncio.run(score_all(embedder=embedder)) == 2
    initial_hashes = {
        (item["entity_type"], int(item["entity_id"])): item["content_hash"]
        for item in rows("SELECT entity_type,entity_id,content_hash FROM embeddings WHERE backend='test' AND model='v5-refresh'")
    }
    embedder.calls.clear()

    clean_catalog_result = {
        "quality_status": "accepted",
        "quality_score": 1.0,
        "title_match": 1.0,
        "author_match": 1.0,
        "flags": [],
        "provider": "openlibrary",
        "provider_id": "/works/OLFOURTHWINGW",
        "work_id": "/works/OLFOURTHWINGW",
        "isbn13": "9781649374042",
        "isbn10": "1649374046",
        "description": verified_synopsis,
        "description_kind": "synopsis",
        "description_provider": "openlibrary",
        "description_provider_id": "/works/OLFOURTHWINGW",
        "genres": ["Fantasy"],
        "genres_provider": "openlibrary",
        "genres_provider_id": "/works/OLFOURTHWINGW",
        "metadata_provenance": {
            "fetched_at": "2026-11-01T00:00:00Z",
            "fields": {
                "description": {"provider": "openlibrary", "provider_id": "/works/OLFOURTHWINGW", "kind": "synopsis"},
                "genres": {"provider": "openlibrary", "provider_id": "/works/OLFOURTHWINGW", "kind": "subjects"},
            },
            "source_payloads": [
                {
                    "provider": "openlibrary",
                    "provider_id": "/works/OLFOURTHWINGW",
                    "payload": {"description": verified_synopsis, "genres": ["Fantasy"]},
                }
            ],
        },
    }

    with transaction() as con:
        catalog_candidate = dict(con.execute("SELECT * FROM candidates WHERE id=?", (catalog_cid,)).fetchone())
        source_candidate = dict(con.execute("SELECT * FROM candidates WHERE id=?", (source_cid,)).fetchone())
        assert _store_result(con, catalog_candidate, clean_catalog_result) is True
        assert _store_result(con, source_candidate, clean_catalog_result) is False

    updated_catalog = row("SELECT description,genres FROM candidates WHERE id=?", (catalog_cid,))
    updated_source = row("SELECT description,genres FROM candidates WHERE id=?", (source_cid,))
    assert updated_catalog["description"] == verified_synopsis
    assert json.loads(updated_catalog["genres"]) == ["Fantasy"]
    assert updated_source["description"] == "Editorial source description that must remain intact."
    desc_prov = rows(
        "SELECT provider,provider_id FROM metadata_field_provenance "
        "WHERE entity_type='candidate' AND entity_id=? AND field='description'",
        (catalog_cid,),
    )
    assert desc_prov == [{"provider": "openlibrary", "provider_id": "/works/OLFOURTHWINGW"}]

    assert asyncio.run(score_all(embedder=embedder)) == 2
    assert len(embedder.calls) == 1
    assert verified_synopsis in embedder.calls[0]
    refreshed_hashes = {
        (item["entity_type"], int(item["entity_id"])): item["content_hash"]
        for item in rows("SELECT entity_type,entity_id,content_hash FROM embeddings WHERE backend='test' AND model='v5-refresh'")
    }
    assert refreshed_hashes[("candidate", catalog_cid)] != initial_hashes[("candidate", catalog_cid)]
    assert refreshed_hashes[("candidate", source_cid)] == initial_hashes[("candidate", source_cid)]
    assert refreshed_hashes[("read", read_id)] == initial_hashes[("read", read_id)]


@respx.mock
def test_total_provider_outage_on_prior_version_accepted_preserves_status_and_metadata(database):
    candidate_id = add_candidate(
        "Outage Resilient Book",
        "A Writer",
        isbn13="9780307474278",
        status="recommended",
    )
    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected' WHERE id!=?", (candidate_id,))
        con.execute(
            "UPDATE candidates SET description=?,cover_url=?,release_date=?,date_kind=?,genres=? WHERE id=?",
            (
                "Verified v4 synopsis that must survive an outage.",
                "https://covers.openlibrary.org/b/id/777-L.jpg",
                "2021-05-04",
                "day",
                json.dumps(["Literary fiction"]),
                candidate_id,
            ),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',quality_score=1.0,"
            "audit_version='candidate-quality-v4',audited_at='2026-09-01 00:00:00',"
            "provider='openlibrary',provider_id='/works/OLPRIORW',work_id='/works/OLPRIORW',"
            "isbn13='9780307474278',metadata_provider='openlibrary',metadata_provider_id='/works/OLPRIORW' "
            "WHERE candidate_id=?",
            (candidate_id,),
        )
        for field, payload in (
            ("description", {"payload": {"description": "Verified v4 synopsis that must survive an outage."}}),
            ("cover_url", {"payload": {"cover_id": "777"}}),
            ("release_date", {"payload": {"publication_date": "2021-05-04"}}),
            ("genres", {"payload": {"genres": ["Literary fiction"]}}),
        ):
            con.execute(
                "INSERT INTO metadata_field_provenance(entity_type,entity_id,field,provider,provider_id,confidence,source_payload) "
                "VALUES('candidate',?,?,'openlibrary','/works/OLPRIORW',1.0,?)",
                (candidate_id, field, json.dumps(payload)),
            )

    respx.get(OPEN_LIBRARY_SEARCH).mock(return_value=httpx.Response(503, json={"error": "unavailable"}))
    respx.get(GOOGLE_BOOKS_SEARCH).mock(return_value=httpx.Response(503, json={"error": "unavailable"}))
    respx.get(APPLE_BOOKS_SEARCH).mock(return_value=httpx.Response(503, json={"error": "unavailable"}))

    result = asyncio.run(audit_candidates(only_pending=True))
    assert result["audited"] == 1
    assert result["accepted"] == 1
    assert result["quarantine"] == 0

    after_candidate = row("SELECT * FROM candidates WHERE id=?", (candidate_id,))
    after_quality = row("SELECT * FROM candidate_quality WHERE candidate_id=?", (candidate_id,))
    assert after_quality["quality_status"] == "accepted"
    assert after_quality["provider"] == "openlibrary"
    assert after_quality["work_id"] == "/works/OLPRIORW"
    assert after_quality["audit_version"] == QUALITY_VERSION
    assert "catalog_provider_unavailable" in json.loads(after_quality["flags_json"])
    assert after_candidate["description"] == "Verified v4 synopsis that must survive an outage."
    assert after_candidate["cover_url"] == "https://covers.openlibrary.org/b/id/777-L.jpg"
    assert after_candidate["release_date"] == "2021-05-04"
    assert json.loads(after_candidate["genres"]) == ["Literary fiction"]
    assert len(
        rows(
            "SELECT field FROM metadata_field_provenance WHERE entity_type='candidate' AND entity_id=?",
            (candidate_id,),
        )
    ) == 4

    # Not immediately retried before backoff expires, but retried after 24h.
    assert candidate_quality_audit_candidates(limit=10) == []
    with transaction() as con:
        con.execute(
            "UPDATE candidate_quality SET audited_at='2000-01-01 00:00:00' WHERE candidate_id=?",
            (candidate_id,),
        )
    assert [int(item["id"]) for item in candidate_quality_audit_candidates(limit=10)] == [candidate_id]


@respx.mock
def test_partial_outage_sparse_accepted_match_preserves_prior_fields_and_reaudits_after_backoff(database):
    candidate_id = add_candidate(
        "Partial Outage Book",
        "A Writer",
        isbn13="9780307474278",
        status="recommended",
    )
    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected' WHERE id!=?", (candidate_id,))
        con.execute(
            "UPDATE candidates SET description=?,cover_url=?,release_date=?,date_kind=?,genres=? WHERE id=?",
            (
                "Rich Open Library synopsis from v4.",
                "https://covers.openlibrary.org/b/id/888-L.jpg",
                "2020-08-18",
                "day",
                json.dumps(["Science fiction", "Space opera"]),
                candidate_id,
            ),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',quality_score=1.0,"
            "audit_version='candidate-quality-v4',audited_at='2026-09-01 00:00:00',"
            "provider='openlibrary',provider_id='/works/OLRICH1W',work_id='/works/OLRICH1W',"
            "isbn13='9780307474278',metadata_provider='openlibrary',metadata_provider_id='/works/OLRICH1W' "
            "WHERE candidate_id=?",
            (candidate_id,),
        )
        for field, payload in (
            ("description", {"payload": {"description": "Rich Open Library synopsis from v4."}}),
            ("cover_url", {"payload": {"cover_id": "888"}}),
            ("release_date", {"payload": {"publication_date": "2020-08-18"}}),
            ("genres", {"payload": {"genres": ["Science fiction", "Space opera"]}}),
        ):
            con.execute(
                "INSERT INTO metadata_field_provenance(entity_type,entity_id,field,provider,provider_id,confidence,source_payload) "
                "VALUES('candidate',?,?,'openlibrary','/works/OLRICH1W',1.0,?)",
                (candidate_id, field, json.dumps(payload)),
            )

    ol_healthy = [False]

    def ol_handler(_request):
        if not ol_healthy[0]:
            raise httpx.ReadTimeout("Open Library timed out")
        return httpx.Response(
            200,
            json={
                "docs": [
                    {
                        "key": "/works/OLRICH1W",
                        "title": "Partial Outage Book",
                        "author_name": ["A Writer"],
                        "isbn": ["9780307474278"],
                        "description": "Updated verified v5 Open Library synopsis after recovery.",
                        "cover_i": 999,
                        "first_publish_date": "2020-08-18",
                        "subject": ["Science fiction", "Hard science fiction"],
                        "language": ["eng"],
                    }
                ]
            },
        )

    def gb_sparse_handler(_request):
        return httpx.Response(
            200,
            json={
                "items": [
                    {
                        "id": "gb-sparse-vol",
                        "volumeInfo": {
                            "title": "Partial Outage Book",
                            "authors": ["A Writer"],
                            "industryIdentifiers": [
                                {"type": "ISBN_13", "identifier": "9780307474278"}
                            ],
                            "language": "en",
                        },
                    }
                ]
            },
        )

    respx.get(OPEN_LIBRARY_SEARCH).mock(side_effect=ol_handler)
    respx.get(GOOGLE_BOOKS_SEARCH).mock(side_effect=gb_sparse_handler)

    # 1. During Open Library timeout, Google Books returns an accepted sparse record.
    first = asyncio.run(audit_candidates(only_pending=True))
    assert first["audited"] == 1
    assert first["accepted"] == 1
    assert first["enriched"] == 0

    during_outage_candidate = row("SELECT * FROM candidates WHERE id=?", (candidate_id,))
    during_outage_quality = row("SELECT * FROM candidate_quality WHERE candidate_id=?", (candidate_id,))
    assert during_outage_quality["quality_status"] == "accepted"
    assert during_outage_quality["audit_version"] == QUALITY_VERSION
    assert "catalog_provider_unavailable" in json.loads(during_outage_quality["flags_json"])
    assert during_outage_candidate["description"] == "Rich Open Library synopsis from v4."
    assert during_outage_candidate["cover_url"] == "https://covers.openlibrary.org/b/id/888-L.jpg"
    assert during_outage_candidate["release_date"] == "2020-08-18"
    assert json.loads(during_outage_candidate["genres"]) == ["Science fiction", "Space opera"]
    assert {
        item["field"]
        for item in rows(
            "SELECT field FROM metadata_field_provenance WHERE entity_type='candidate' AND entity_id=?",
            (candidate_id,),
        )
    } == {"description", "cover_url", "release_date", "genres"}

    # 2. Not re-selected before the 24h provider backoff expires.
    assert candidate_quality_audit_candidates(limit=10) == []

    # 3. After 24h backoff expires, the v5 accepted row IS re-audited, refreshes metadata,
    #    and clears catalog_provider_unavailable so it does not loop forever.
    with transaction() as con:
        con.execute(
            "UPDATE candidate_quality SET audited_at='2000-01-01 00:00:00' WHERE candidate_id=?",
            (candidate_id,),
        )
    assert [int(item["id"]) for item in candidate_quality_audit_candidates(limit=10)] == [candidate_id]

    ol_healthy[0] = True
    recovered = asyncio.run(audit_candidates(only_pending=True))
    assert recovered["audited"] == 1
    assert recovered["accepted"] == 1
    assert recovered["enriched"] == 1

    after_recovery_candidate = row("SELECT * FROM candidates WHERE id=?", (candidate_id,))
    after_recovery_quality = row("SELECT * FROM candidate_quality WHERE candidate_id=?", (candidate_id,))
    assert after_recovery_quality["quality_status"] == "accepted"
    assert json.loads(after_recovery_quality["flags_json"]) == []
    assert after_recovery_candidate["description"] == "Updated verified v5 Open Library synopsis after recovery."
    assert after_recovery_candidate["cover_url"] == "https://covers.openlibrary.org/b/id/999-L.jpg"
    assert json.loads(after_recovery_candidate["genres"]) == ["Science fiction", "Hard science fiction"]
    assert candidate_quality_audit_candidates(limit=10) == []


@respx.mock
def test_unmatched_and_ambiguous_quarantine_preserve_catalog_fields_unlike_explicit_pollution(database):
    unmatched_id = add_candidate("Obscure Small Press Novel", "Clara Vance", status="saved")
    ambiguous_id = add_candidate("Collected Essays", "Clara Vance", status="saved")
    polluted_id = add_candidate("Starlight Atlas", "Clara Vance", status="saved")
    with transaction() as con:
        con.execute(
            "UPDATE candidates SET status='rejected' WHERE id NOT IN (?,?,?)",
            (unmatched_id, ambiguous_id, polluted_id),
        )
        for cid in (unmatched_id, ambiguous_id, polluted_id):
            con.execute(
                "UPDATE candidates SET description=?,cover_url=?,release_date=?,date_kind=?,genres=? WHERE id=?",
                (
                    f"Existing catalog description for {cid}.",
                    f"https://covers.openlibrary.org/b/id/{cid}00-L.jpg",
                    "2019-03-15",
                    "day",
                    json.dumps(["Essays"]),
                    cid,
                ),
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',audit_version='candidate-quality-v4',"
                "provider='openlibrary',provider_id='/works/OLPRIORW',work_id='/works/OLPRIORW',"
                "metadata_provider='openlibrary',metadata_provider_id='/works/OLPRIORW' WHERE candidate_id=?",
                (cid,),
            )
            for field, payload in (
                ("description", {"payload": {"description": f"Existing catalog description for {cid}."}}),
                ("cover_url", {"payload": {"cover_id": f"{cid}00"}}),
                ("release_date", {"payload": {"publication_date": "2019-03-15"}}),
                ("genres", {"payload": {"genres": ["Essays"]}}),
            ):
                con.execute(
                    "INSERT INTO metadata_field_provenance(entity_type,entity_id,field,provider,provider_id,confidence,source_payload) "
                    "VALUES('candidate',?,?,'openlibrary','/works/OLPRIORW',0.9,?)",
                    (cid, field, json.dumps(payload)),
                )

    def ol_handler(request):
        title = request.url.params.get("title", "")
        if "Obscure Small Press" in title:
            return httpx.Response(200, json={"docs": []})
        if "Collected Essays" in title:
            return httpx.Response(
                200,
                json={
                    "docs": [
                        {
                            "key": "/works/OLSUBTITLEW",
                            "title": "Collected Essays on Modern Architecture and Urban Memory",
                            "author_name": ["Clara Vance"],
                            "language": ["eng"],
                        }
                    ]
                },
            )
        return httpx.Response(
            200,
            json={
                "docs": [
                    {
                        "key": "/works/OLGUIDE99W",
                        "title": "Study Guide: Starlight Atlas",
                        "author_name": ["Clara Vance"],
                        "language": ["eng"],
                    }
                ]
            },
        )

    respx.get(OPEN_LIBRARY_SEARCH).mock(side_effect=ol_handler)
    respx.get(GOOGLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"items": []}))
    respx.get(APPLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"results": []}))

    outcome = asyncio.run(audit_candidates(only_pending=True))
    assert outcome["quarantine"] == 3

    for preserved_cid, expected_flag in (
        (unmatched_id, "catalog_unmatched"),
        (ambiguous_id, "catalog_match_ambiguous"),
    ):
        cand = row("SELECT * FROM candidates WHERE id=?", (preserved_cid,))
        qual = row("SELECT * FROM candidate_quality WHERE candidate_id=?", (preserved_cid,))
        flags = json.loads(qual["flags_json"])
        assert qual["quality_status"] == "quarantine"
        assert expected_flag in flags
        assert cand["description"] == f"Existing catalog description for {preserved_cid}."
        assert cand["cover_url"] == f"https://covers.openlibrary.org/b/id/{preserved_cid}00-L.jpg"
        assert cand["release_date"] == "2019-03-15"
        assert json.loads(cand["genres"]) == ["Essays"]
        assert len(
            rows(
                "SELECT field FROM metadata_field_provenance WHERE entity_type='candidate' AND entity_id=?",
                (preserved_cid,),
            )
        ) == 4

    polluted_cand = row("SELECT * FROM candidates WHERE id=?", (polluted_id,))
    polluted_qual = row("SELECT * FROM candidate_quality WHERE candidate_id=?", (polluted_id,))
    assert "catalog_derivative_edition" in json.loads(polluted_qual["flags_json"])
    assert polluted_cand["description"] == ""
    assert polluted_cand["cover_url"] == ""
    assert polluted_cand["release_date"] is None
    assert json.loads(polluted_cand["genres"]) == []
    assert rows(
        "SELECT field FROM metadata_field_provenance WHERE entity_type='candidate' AND entity_id=?",
        (polluted_id,),
    ) == []


@respx.mock
def test_legacy_description_without_provenance_is_preserved_when_cover_came_from_catalog(database):
    sparse_accepted_id = add_candidate("Legacy Blurb Book", "Marilynne Robinson", isbn13="9780307474278")
    polluted_homonym_id = add_candidate("Home", "Marilynne Robinson")
    with transaction() as con:
        con.execute(
            "UPDATE candidates SET status='rejected' WHERE id NOT IN (?,?)",
            (sparse_accepted_id, polluted_homonym_id),
        )
        for cid in (sparse_accepted_id, polluted_homonym_id):
            con.execute(
                "UPDATE candidates SET description=?,cover_url=? WHERE id=?",
                (
                    "Source-scraped description saved before provenance tracking.",
                    "https://covers.openlibrary.org/b/id/555-L.jpg",
                    cid,
                ),
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',audit_version='candidate-quality-v4',"
                "provider='openlibrary',provider_id='/works/OLLEGACYCOV',work_id='/works/OLLEGACYCOV',"
                "metadata_provider='openlibrary',metadata_provider_id='/works/OLLEGACYCOV' WHERE candidate_id=?",
                (cid,),
            )
            # Only cover_url has catalog provenance; description has NO provenance row.
            con.execute(
                "INSERT INTO metadata_field_provenance(entity_type,entity_id,field,provider,provider_id,confidence,source_payload) "
                "VALUES('candidate',?,'cover_url','openlibrary','/works/OLLEGACYCOV',0.95,'{}')",
                (cid,),
            )

    def ol_handler(request):
        isbn = request.url.params.get("isbn", "")
        title = request.url.params.get("title", "")
        if isbn == "9780307474278" or "Legacy Blurb Book" in title:
            return httpx.Response(
                200,
                json={
                    "docs": [
                        {
                            "key": "/works/OLLEGACYCOV",
                            "title": "Legacy Blurb Book",
                            "author_name": ["Marilynne Robinson"],
                            "isbn": ["9780307474278"],
                            "language": ["eng"],
                        }
                    ]
                },
            )
        return httpx.Response(
            200,
            json={
                "docs": [
                    {
                        "key": "/works/OLHOMONYM9W",
                        "title": "Home",
                        "author_name": ["Michael Robinson"],
                        "description": "Wrong homonym blurb.",
                        "language": ["eng"],
                    }
                ]
            },
        )

    respx.get(OPEN_LIBRARY_SEARCH).mock(side_effect=ol_handler)
    respx.get(GOOGLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"items": []}))
    respx.get(APPLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"results": []}))

    result = asyncio.run(audit_candidates(only_pending=True))
    assert result["accepted"] == 1
    assert result["quarantine"] == 1

    accepted_after = row("SELECT description,cover_url FROM candidates WHERE id=?", (sparse_accepted_id,))
    assert accepted_after["description"] == "Source-scraped description saved before provenance tracking."
    assert accepted_after["cover_url"] == ""

    homonym_after = row("SELECT description,cover_url FROM candidates WHERE id=?", (polluted_homonym_id,))
    assert homonym_after["description"] == "Source-scraped description saved before provenance tracking."
    assert homonym_after["cover_url"] == ""


@respx.mock
def test_audit_count_only_dry_run_time_budget_progress_and_endpoints(database, monkeypatch):
    from afterword_engine import main as engine_main
    from afterword_engine import quality as quality_mod

    def valid_isbn13(idx: int) -> str:
        prefix = f"978030747{idx:03d}"
        checksum = (10 - sum(int(ch) * (1 if pos % 2 == 0 else 3) for pos, ch in enumerate(prefix)) % 10) % 10
        return f"{prefix}{checksum}"

    cids = []
    isbn_to_idx: dict[str, int] = {}
    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected'")
    for idx in range(15):
        isbn = valid_isbn13(idx)
        isbn_to_idx[isbn] = idx
        cid = add_candidate(f"Timed Book {idx}", "A Writer", isbn13=isbn)
        cids.append(cid)
    already_current_cid = add_candidate("Already Current Accepted", "A Writer")
    curated_cid = add_candidate("Curated Accepted", "A Writer")
    with transaction() as con:
        for idx, cid in enumerate(cids):
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',audit_version='candidate-quality-v4',"
                "provider='openlibrary',provider_id=?,work_id=? WHERE candidate_id=?",
                (f"/works/OLOLD{idx}W", f"OLOLD{idx}W", cid),
            )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',audit_version=?,"
            "provider='openlibrary',provider_id='/works/OLCURW',work_id='OLCURW' WHERE candidate_id=?",
            (QUALITY_VERSION, already_current_cid),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',audit_version='builtin-curated-v1' WHERE candidate_id=?",
            (curated_cid,),
        )

    # 1. count_only makes zero HTTP requests, mutates nothing, and reports due rows even when only_pending=False.
    def ol_handler(request: httpx.Request) -> httpx.Response:
        isbn = request.url.params.get("isbn", "")
        idx = isbn_to_idx.get(isbn, 0)
        return httpx.Response(
            200,
            json={
                "docs": [
                    {
                        "key": f"/works/OLTIMED{idx}W",
                        "title": f"Timed Book {idx}",
                        "author_name": ["A Writer"],
                        "isbn": [isbn or valid_isbn13(idx)],
                        "description": "Fresh synopsis.",
                        "language": ["eng"],
                    }
                ]
            },
        )

    ol_route = respx.get(OPEN_LIBRARY_SEARCH).mock(side_effect=ol_handler)
    respx.get(GOOGLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"items": []}))
    respx.get(APPLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"results": []}))

    count_report = asyncio.run(engine_main.candidate_audit(payload=None, dry_run=False, count_only=True, only_pending=True, limit=10))
    assert count_report["count_only"] is True
    assert count_report["due"] == 15
    assert count_report["selected"] == 10
    assert count_report["remaining"] == 5
    assert count_report["breakdown"] == {"prior_version_isbn": 15}
    assert len(ol_route.calls) == 0

    full_count_report = asyncio.run(
        engine_main.candidate_audit(payload=None, dry_run=False, count_only=True, only_pending=False)
    )
    assert full_count_report["count_only"] is True
    assert full_count_report["only_pending"] is False
    assert full_count_report["due"] == 15
    assert full_count_report["selected"] == 15
    assert full_count_report["remaining"] == 0
    assert len(ol_route.calls) == 0

    summary = engine_main.candidate_quality()
    assert summary["due"] == 15
    assert summary["due_breakdown"] == {"prior_version_isbn": 15}
    assert summary["quarantine_retry_days"] == CATALOG_QUARANTINE_RETRY_DAYS

    # 2. dry_run previews enrichments without mutating SQLite rows.
    dry_report = asyncio.run(
        engine_main.candidate_audit(payload=None, dry_run=True, count_only=False, only_pending=True, limit=5)
    )
    assert dry_report["dry_run"] is True
    assert dry_report["audited"] == 5
    assert dry_report["enriched"] == 0
    assert dry_report["would_enrich"] >= 1
    assert row("SELECT description FROM candidates WHERE id=?", (cids[0],))["description"] == ""
    assert row("SELECT audit_version FROM candidate_quality WHERE candidate_id=?", (cids[0],))["audit_version"] == "candidate-quality-v4"

    # 3. Wall-clock max_duration_seconds bounds sub-batches and updates running job progress.
    with transaction() as con:
        con.execute(
            "INSERT INTO jobs(id,kind,status,progress) VALUES('job-progress-1','candidate_quality_recovery','running',0)"
        )
    fake_now = [100.0]

    def fake_monotonic():
        return fake_now[0]

    monkeypatch.setattr(quality_mod, "_audit_monotonic", fake_monotonic)
    progress_events: list[dict[str, object]] = []

    def on_progress(snapshot):
        progress_events.append(snapshot)
        fake_now[0] += 35.0

    bounded = asyncio.run(
        audit_candidates(
            only_pending=True,
            limit=15,
            max_duration_seconds=30.0,
            progress_callback=on_progress,
        )
    )
    assert bounded["audited"] == quality_mod.QUALITY_AUDIT_SUBBATCH_SIZE
    assert bounded["timed_out"] is True
    assert bounded["remaining"] == 5
    assert len(progress_events) == 1
    job_progress = row("SELECT progress FROM jobs WHERE id='job-progress-1'")["progress"]
    assert 0.6 <= job_progress < 1.0

    # 4. Continuous recovery chain defers immediate followup once chain budget is exhausted.
    chain_clock = [500.0]
    monkeypatch.setattr(engine_main, "_recovery_clock", lambda: chain_clock[0])
    engine_main._set_quality_recovery_settings(
        **{
            engine_main.QUALITY_RECOVERY_CHAIN_STARTED_AT_KEY: "",
            engine_main.QUALITY_RECOVERY_CHAIN_DEFERRED_UNTIL_KEY: "",
            engine_main.QUALITY_RETRY_QUARANTINED_BEFORE_KEY: "",
        }
    )

    async def fast_score(*_args, **_kwargs):
        return 0

    async def fake_bounded_audit(*, only_pending=False, limit=None):
        assert only_pending is True
        chain_clock[0] += engine_main.QUALITY_RECOVERY_CHAIN_BUDGET_SECONDS + 5.0
        return {"audited": 1, "accepted": 1, "quarantine": 0, "rejected": 0, "enriched": 0}

    monkeypatch.setattr(engine_main, "score_all", fast_score)
    monkeypatch.setattr(engine_main, "audit_candidates", fake_bounded_audit)
    with transaction() as con:
        con.execute("DELETE FROM jobs WHERE kind='candidate_quality_recovery'")

    recovery_outcome = asyncio.run(engine_main.handle_job("candidate_quality_recovery"))
    assert recovery_outcome["followup_deferred"] is True
    assert row("SELECT COUNT(*) AS count FROM jobs WHERE kind='candidate_quality_recovery' AND status='queued'")["count"] == 0

    # While still inside the cooldown window, the periodic scheduler will not immediately re-queue.
    monkeypatch.setattr(engine_main, "candidate_metadata_refresh_remaining", lambda: 0)
    monkeypatch.setattr(engine_main, "read_metadata_refresh_remaining", lambda: 0)
    assert "candidate_quality_recovery" not in engine_main._queue_due_enrichment_retries()

    # Once the cooldown window elapses, the periodic scheduler starts a fresh bounded recovery window.
    chain_clock[0] += engine_main.ENRICHMENT_RETRY_POLL_SECONDS + 1.0
    requeued = engine_main._queue_due_enrichment_retries()
    assert "candidate_quality_recovery" in requeued


@pytest.mark.usefixtures("google_books_key")
@respx.mock
def test_partial_outage_non_empty_surviving_description_preserves_existing_description(database):
    existing_cid = add_candidate("Home", "Marilynne Robinson", isbn13="9780312428549")
    empty_cid = add_candidate("Lila", "Marilynne Robinson", isbn13="9780374187613")
    with transaction() as con:
        con.execute(
            "UPDATE candidates SET status='rejected' WHERE id NOT IN (?,?)",
            (existing_cid, empty_cid),
        )
        con.execute(
            "UPDATE candidates SET description=?,cover_url=?,release_date=?,date_kind='published',genres=? WHERE id=?",
            (
                "Rich existing Open Library synopsis that must survive partial outage.",
                "https://covers.openlibrary.org/b/id/901-L.jpg",
                "2008-09-02",
                '["Literary fiction"]',
                existing_cid,
            ),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',audit_version='candidate-quality-v4',"
            "provider='openlibrary',provider_id='/works/OLHOME1W',work_id='/works/OLHOME1W',"
            "isbn10='0312428545',metadata_provider='openlibrary',metadata_provider_id='/works/OLHOME1W' WHERE candidate_id=?",
            (existing_cid,),
        )
        for field in ("description", "cover_url", "release_date", "genres"):
            con.execute(
                "INSERT INTO metadata_field_provenance(entity_type,entity_id,field,provider,provider_id,confidence,source_payload) "
                "VALUES('candidate',?,?, 'openlibrary','/works/OLHOME1W',0.95,'{}')",
                (existing_cid, field),
            )

    def gb_handler(request: httpx.Request) -> httpx.Response:
        query = request.url.params.get("q", "")
        if "9780312428549" in query or "Home" in query:
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "id": "GBHOME1",
                            "volumeInfo": {
                                "title": "Home",
                                "authors": ["Marilynne Robinson"],
                                "description": "Short surviving Google blurb during partial outage.",
                                "publishedDate": "2009",
                                "language": "en",
                                "industryIdentifiers": [{"type": "ISBN_13", "identifier": "9780312428549"}],
                                "imageLinks": {"thumbnail": "http://books.google.com/books/content?id=GBHOME1&img=1"},
                            },
                        }
                    ]
                },
            )
        return httpx.Response(
            200,
            json={
                "items": [
                    {
                        "id": "GBLILA1",
                        "volumeInfo": {
                            "title": "Lila",
                            "authors": ["Marilynne Robinson"],
                            "description": "Surviving Google blurb fills an empty candidate.",
                            "publishedDate": "2014-10-07",
                            "language": "en",
                            "industryIdentifiers": [{"type": "ISBN_13", "identifier": "9780374187613"}],
                        },
                    }
                ]
            },
        )

    ol_route = respx.get(OPEN_LIBRARY_SEARCH).mock(return_value=httpx.Response(503, json={"error": "down"}))
    respx.get(GOOGLE_BOOKS_SEARCH).mock(side_effect=gb_handler)
    respx.get(APPLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"results": []}))

    report = asyncio.run(audit_candidates(only_pending=True))
    assert report["accepted"] == 2

    preserved_cand = row("SELECT * FROM candidates WHERE id=?", (existing_cid,))
    preserved_qual = row("SELECT * FROM candidate_quality WHERE candidate_id=?", (existing_cid,))
    assert preserved_qual["quality_status"] == "accepted"
    assert preserved_qual["audit_version"] == QUALITY_VERSION
    assert "catalog_provider_unavailable" in json.loads(preserved_qual["flags_json"])
    assert preserved_cand["description"] == "Rich existing Open Library synopsis that must survive partial outage."
    assert preserved_cand["cover_url"] == "https://covers.openlibrary.org/b/id/901-L.jpg"
    assert preserved_cand["release_date"] == "2008-09-02"
    assert preserved_qual["isbn10"] == "0312428545"
    assert preserved_qual["metadata_provider"] == "openlibrary"
    desc_prov = row(
        "SELECT provider,provider_id FROM metadata_field_provenance "
        "WHERE entity_type='candidate' AND entity_id=? AND field='description'",
        (existing_cid,),
    )
    assert desc_prov["provider"] == "openlibrary"
    assert desc_prov["provider_id"] == "/works/OLHOME1W"

    filled_cand = row("SELECT description FROM candidates WHERE id=?", (empty_cid,))
    assert filled_cand["description"] == "Surviving Google blurb fills an empty candidate."

    # Once the 24h outage backoff expires and Open Library recovers, canonical metadata reconciles cleanly.
    with transaction() as con:
        con.execute(
            "UPDATE candidate_quality SET audited_at='2000-01-01 00:00:00' WHERE candidate_id=?",
            (existing_cid,),
        )
    ol_route.mock(
        return_value=httpx.Response(
            200,
            json={
                "docs": [
                    {
                        "key": "/works/OLHOME1W",
                        "title": "Home",
                        "author_name": ["Marilynne Robinson"],
                        "isbn": ["9780312428549"],
                        "description": "Updated canonical Open Library synopsis after recovery when both providers are healthy.",
                        "language": ["eng"],
                    }
                ]
            },
        )
    )
    recovered = asyncio.run(audit_candidates(only_pending=True))
    assert recovered["accepted"] >= 1
    reconciled_cand = row("SELECT description FROM candidates WHERE id=?", (existing_cid,))
    reconciled_qual = row("SELECT flags_json FROM candidate_quality WHERE candidate_id=?", (existing_cid,))
    assert "catalog_provider_unavailable" not in json.loads(reconciled_qual["flags_json"])
    assert (
        reconciled_cand["description"]
        == "Updated canonical Open Library synopsis after recovery when both providers are healthy."
    )


@respx.mock
def test_quarantined_false_negative_recovers_after_cooldown_or_manual_retry(database, monkeypatch):
    from afterword_engine import main as engine_main

    v6_quarantined = add_candidate("Unindexed Forthcoming Novel", "Marilynne Robinson")
    v4_no_isbn_quarantined = add_candidate("Misflagged Prior Novel", "Marilynne Robinson")
    with transaction() as con:
        con.execute(
            "UPDATE candidates SET status='rejected' WHERE id NOT IN (?,?)",
            (v6_quarantined, v4_no_isbn_quarantined),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='quarantine',audit_version=?,"
            "flags_json=?,audited_at='2026-10-01 12:00:00' WHERE candidate_id=?",
            (QUALITY_VERSION, '["catalog_unmatched"]', v6_quarantined),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='quarantine',audit_version='candidate-quality-v4',"
            "flags_json=?,audited_at='2026-10-01 12:00:00' WHERE candidate_id=?",
            ('["catalog_homonym_author"]', v4_no_isbn_quarantined),
        )

    # Not selected within the 14-day quarantine cooldown window.
    early_ids = {
        int(item["id"])
        for item in candidate_quality_audit_candidates(
            now=datetime(2026, 10, 8, tzinfo=UTC)
        )
    }
    assert v6_quarantined not in early_ids
    assert v4_no_isbn_quarantined not in early_ids

    # Automatically selected once CATALOG_QUARANTINE_RETRY_DAYS (14d) has elapsed.
    due_after_cooldown_ids = {
        int(item["id"])
        for item in candidate_quality_audit_candidates(
            now=datetime(2026, 10, 16, tzinfo=UTC)
        )
    }
    assert {v6_quarantined, v4_no_isbn_quarantined} <= due_after_cooldown_ids

    async def fast_score(*_args, **_kwargs):
        return 0

    monkeypatch.setattr(engine_main, "score_all", fast_score)
    ol_route = respx.get(OPEN_LIBRARY_SEARCH).mock(return_value=httpx.Response(200, json={"docs": []}))
    respx.get(GOOGLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"items": []}))
    respx.get(APPLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"results": []}))

    # Direct audit_candidates(retry_quarantined=True) uses a single start cutoff so still-quarantined rows report remaining == 0.
    direct_retry = asyncio.run(audit_candidates(retry_quarantined=True))
    assert direct_retry["audited"] == 2
    assert direct_retry["quarantine"] == 2
    assert direct_retry["remaining"] == 0

    # Manual retry=True via endpoint resets stale idle chain_started_at and re-audits quarantined rows without looping infinitely.
    engine_main._set_quality_recovery_settings(
        **{engine_main.QUALITY_RECOVERY_CHAIN_STARTED_AT_KEY: "1.000000"}
    )
    queued = asyncio.run(engine_main.candidate_audit(payload=None, retry=True))
    assert queued["retry_quarantined"] is True
    assert row(
        "SELECT value FROM settings WHERE key=?",
        (engine_main.QUALITY_RECOVERY_CHAIN_STARTED_AT_KEY,),
    )["value"] == ""
    with transaction() as con:
        con.execute("UPDATE jobs SET status='running' WHERE id=?", (queued["job_id"],))
    outcome_still_missing = asyncio.run(engine_main.handle_job("candidate_quality_recovery"))
    with transaction() as con:
        con.execute("UPDATE jobs SET status='complete' WHERE id=?", (queued["job_id"],))
    assert outcome_still_missing["audited"] == 2
    assert outcome_still_missing["quarantine"] == 2
    assert row(
        "SELECT COUNT(*) AS count FROM jobs WHERE kind='candidate_quality_recovery' AND status='queued'"
    )["count"] == 0

    # Once catalog records appear, manual retry promotes both false negatives to accepted.
    def ol_found(request: httpx.Request) -> httpx.Response:
        title = request.url.params.get("title", "")
        if "Unindexed Forthcoming Novel" in title:
            return httpx.Response(
                200,
                json={
                    "docs": [
                        {
                            "key": "/works/OLFORTH1W",
                            "title": "Unindexed Forthcoming Novel",
                            "author_name": ["Marilynne Robinson"],
                            "description": "Newly indexed work.",
                            "language": ["eng"],
                        }
                    ]
                },
            )
        return httpx.Response(
            200,
            json={
                "docs": [
                    {
                        "key": "/works/OLPRIOR1W",
                        "title": "Misflagged Prior Novel",
                        "author_name": ["Marilynne Robinson"],
                        "description": "Recovered false-negative work.",
                        "language": ["eng"],
                    }
                ]
            },
        )

    ol_route.mock(side_effect=ol_found)
    asyncio.run(engine_main.candidate_audit(payload=None, retry=True))
    outcome_recovered = asyncio.run(engine_main.handle_job("candidate_quality_recovery"))
    assert outcome_recovered["accepted"] == 2
    for cid in (v6_quarantined, v4_no_isbn_quarantined):
        assert row("SELECT quality_status FROM candidate_quality WHERE candidate_id=?", (cid,))["quality_status"] == "accepted"


def test_recovery_chain_budget_persists_across_simulated_restarts(database, monkeypatch):
    from afterword_engine import main as engine_main
    from afterword_engine.database import private_setting

    cid = add_candidate("Persistent Budget Book", "A Writer", isbn13="9780307474278")
    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected' WHERE id!=?", (cid,))
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',audit_version='candidate-quality-v4',"
            "provider='openlibrary',provider_id='/works/OLPERSIST1W' WHERE candidate_id=?",
            (cid,),
        )
        con.execute("DELETE FROM jobs WHERE kind='candidate_quality_recovery'")

    clock = [1000.0]
    monkeypatch.setattr(engine_main, "_recovery_clock", lambda: clock[0])
    monkeypatch.setattr(engine_main, "candidate_metadata_refresh_remaining", lambda: 0)
    monkeypatch.setattr(engine_main, "read_metadata_refresh_remaining", lambda: 0)
    engine_main._set_quality_recovery_settings(
        **{
            engine_main.QUALITY_RECOVERY_CHAIN_STARTED_AT_KEY: "",
            engine_main.QUALITY_RECOVERY_CHAIN_DEFERRED_UNTIL_KEY: "",
            engine_main.QUALITY_RETRY_QUARANTINED_BEFORE_KEY: "",
        }
    )

    async def fast_score(*_args, **_kwargs):
        return 0

    step_durations = [70.0, 65.0]

    async def fake_step_audit(*, only_pending=False, limit=None):
        assert only_pending is True
        clock[0] += step_durations.pop(0)
        return {"audited": 1, "accepted": 0, "quarantine": 0, "rejected": 0, "enriched": 0}

    monkeypatch.setattr(engine_main, "score_all", fast_score)
    monkeypatch.setattr(engine_main, "audit_candidates", fake_step_audit)

    # Batch 1 consumes 70s (< 120s budget): follow-up is queued and started_at is persisted in SQLite.
    batch1 = asyncio.run(engine_main.handle_job("candidate_quality_recovery"))
    assert batch1["followup_deferred"] is False
    assert private_setting(engine_main.QUALITY_RECOVERY_CHAIN_STARTED_AT_KEY) == "1000.000000"
    assert row(
        "SELECT COUNT(*) AS count FROM jobs WHERE kind='candidate_quality_recovery' AND status='queued'"
    )["count"] == 1

    # Simulate a process restart 5s later: queued job cleared and startup recovery check runs.
    clock[0] = 1075.0
    with transaction() as con:
        con.execute("DELETE FROM jobs WHERE kind='candidate_quality_recovery'")
    startup_queued = engine_main._queue_due_enrichment_retries()
    assert "candidate_quality_recovery" in startup_queued
    # The unfinished chain's start timestamp survives across the restart!
    assert private_setting(engine_main.QUALITY_RECOVERY_CHAIN_STARTED_AT_KEY) == "1000.000000"

    # Batch 2 consumes 65s (1140 - 1000 = 140s >= 120s continuous budget across the restart): deferred!
    with transaction() as con:
        con.execute("DELETE FROM jobs WHERE kind='candidate_quality_recovery'")
    batch2 = asyncio.run(engine_main.handle_job("candidate_quality_recovery"))
    assert batch2["followup_deferred"] is True
    assert private_setting(engine_main.QUALITY_RECOVERY_CHAIN_STARTED_AT_KEY) == ""
    deferred_until = float(private_setting(engine_main.QUALITY_RECOVERY_CHAIN_DEFERRED_UNTIL_KEY))
    assert deferred_until == pytest.approx(1140.0 + engine_main.ENRICHMENT_RETRY_POLL_SECONDS)

    # Another restart during the cooldown window still honors deferred_until from SQLite.
    clock[0] = 1200.0
    assert "candidate_quality_recovery" not in engine_main._queue_due_enrichment_retries()

    # After the cooldown window elapses, recovery resumes cleanly.
    clock[0] = deferred_until + 1.0
    assert "candidate_quality_recovery" in engine_main._queue_due_enrichment_retries()


@respx.mock
def test_audit_matches_apple_books_audiobooks_and_filters_container_genres(database):
    sci_fi_id = add_candidate("The Ministry of Time (Unabridged)", "Kaliane Bradley")
    generic_genre_id = add_candidate("Orbital", "Samantha Harvey")
    with transaction() as con:
        con.execute("UPDATE sources SET enabled=1 WHERE url='builtin://upcoming'")
        con.execute(
            "UPDATE candidate_quality SET quality_status='pending',audit_version=? WHERE candidate_id IN (?,?)",
            (QUALITY_VERSION, sci_fi_id, generic_genre_id),
        )

    respx.get(OPEN_LIBRARY_SEARCH).mock(return_value=httpx.Response(200, json={"docs": []}))
    respx.get(GOOGLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"items": []}))

    def apple_handler(request):
        media = request.url.params.get("media")
        term = request.url.params.get("term", "")
        if media == "ebook":
            return httpx.Response(200, json={"results": []})
        if "Ministry of Time" in term:
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "wrapperType": "audiobook",
                            "collectionId": 1729854123,
                            "collectionName": "The Ministry of Time (Unabridged)",
                            "artistName": "Kaliane Bradley",
                            "description": "A time-travel romance and thriller.",
                            "primaryGenreName": "Sci-Fi & Fantasy",
                            "releaseDate": "2024-05-07T07:00:00Z",
                            "artworkUrl100": "https://is1-ssl.mzstatic.com/image/thumb/Music112/v4/aa/bb/cc/cover.jpg/100x100bb.jpg",
                        }
                    ]
                },
            )
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "wrapperType": "audiobook",
                        "collectionId": 1700009999,
                        "collectionName": "Orbital",
                        "artistName": "Samantha Harvey",
                        "description": "Six astronauts orbit Earth over twenty-four hours.",
                        "genres": ["Audiobooks", "Books"],
                        "primaryGenreName": "Audiobooks",
                        "releaseDate": "2023-11-09T08:00:00Z",
                    }
                ]
            },
        )

    respx.get(APPLE_BOOKS_SEARCH).mock(side_effect=apple_handler)

    result = asyncio.run(audit_candidates(only_pending=True))
    assert result["accepted"] == 2

    sci_fi_quality = row("SELECT * FROM candidate_quality WHERE candidate_id=?", (sci_fi_id,))
    sci_fi_candidate = row("SELECT * FROM candidates WHERE id=?", (sci_fi_id,))
    assert sci_fi_quality["quality_status"] == "accepted"
    assert sci_fi_quality["provider"] == "apple_books"
    assert sci_fi_quality["provider_id"] == "1729854123"
    assert sci_fi_quality["work_id"] == "1729854123"
    assert json.loads(sci_fi_quality["flags_json"]) == []
    assert json.loads(sci_fi_candidate["genres"]) == ["Sci-Fi & Fantasy"]
    assert "600x600bb" in sci_fi_candidate["cover_url"]

    generic_quality = row("SELECT * FROM candidate_quality WHERE candidate_id=?", (generic_genre_id,))
    generic_candidate = row("SELECT * FROM candidates WHERE id=?", (generic_genre_id,))
    assert generic_quality["work_id"] == "1700009999"
    assert json.loads(generic_candidate["genres"]) == []


@pytest.mark.usefixtures("google_books_key")
@respx.mock
def test_audit_dedupes_cross_feed_duplicates_sharing_apple_books_work_id(database):
    ebook_feed_id = add_candidate("Glass Peninsula", "Maren Solis")
    audio_feed_id = add_candidate("Glass Peninsula: Special Audio Edition", "Maren Solis")
    with transaction() as con:
        con.execute("UPDATE sources SET enabled=1 WHERE url='builtin://upcoming'")
        con.execute(
            "UPDATE candidate_quality SET quality_status='pending',audit_version=? WHERE candidate_id IN (?,?)",
            (QUALITY_VERSION, ebook_feed_id, audio_feed_id),
        )

    respx.get(OPEN_LIBRARY_SEARCH).mock(return_value=httpx.Response(200, json={"docs": []}))
    respx.get(GOOGLE_BOOKS_SEARCH).mock(return_value=httpx.Response(503))
    respx.get(APPLE_BOOKS_SEARCH).mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    {
                        "collectionId": 1888777666,
                        "collectionName": "Glass Peninsula: Special Audio Edition",
                        "artistName": "Maren Solis",
                        "description": "An island mystery.",
                        "primaryGenreName": "Mystery & Thrillers",
                        "releaseDate": "2026-06-01T07:00:00Z",
                    },
                    {
                        "trackId": 1888777666,
                        "trackName": "Glass Peninsula",
                        "artistName": "Maren Solis",
                        "description": "An island mystery with full synopsis.",
                        "genres": ["Mysteries & Thrillers", "Books"],
                        "releaseDate": "2026-06-01T07:00:00Z",
                    },
                ]
            },
        )
    )

    result = asyncio.run(audit_candidates(only_pending=True))
    assert result["accepted"] == 2
    assert result["deduped"] >= 1
    ebook_cand = row("SELECT status FROM candidates WHERE id=?", (ebook_feed_id,))
    audio_cand = row("SELECT status FROM candidates WHERE id=?", (audio_feed_id,))
    ebook_q = row("SELECT quality_status,flags_json FROM candidate_quality WHERE candidate_id=?", (ebook_feed_id,))
    audio_q = row("SELECT quality_status,flags_json FROM candidate_quality WHERE candidate_id=?", (audio_feed_id,))
    assert ebook_cand["status"] == "new"
    assert ebook_q["quality_status"] == "accepted"
    assert audio_cand["status"] == "hidden"
    assert audio_q["quality_status"] == "accepted"
    audio_flags = json.loads(audio_q["flags_json"])
    assert "duplicate_identity" in audio_flags
    assert "catalog_primary_unavailable" in audio_flags

    from afterword_engine.main import recommendation_list

    assert audio_feed_id not in {item["id"] for item in recommendation_list(status="decisions", limit=None)}


@pytest.mark.usefixtures("google_books_key")
@respx.mock
def test_audit_skips_apple_books_for_isbn_when_primaries_healthy_but_falls_back_during_outage(database):
    healthy_isbn_id = add_candidate(
        "Healthy Primary Unmatched ISBN",
        "Cassandra Khaw",
        isbn13="9780307474278",
        isbn10="0307474275",
    )
    with transaction() as con:
        con.execute("UPDATE sources SET enabled=1 WHERE url='builtin://upcoming'")
        con.execute(
            "UPDATE candidate_quality SET quality_status='pending',audit_version=? WHERE candidate_id=?",
            (QUALITY_VERSION, healthy_isbn_id),
        )

    ol_route = respx.get(OPEN_LIBRARY_SEARCH).mock(return_value=httpx.Response(200, json={"docs": []}))
    gb_route = respx.get(GOOGLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"items": []}))

    def apple_handler(request):
        term = request.url.params.get("term", "")
        if "Healthy Primary Unmatched ISBN" in term:
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "trackId": 6758952747,
                            "trackName": "Healthy Primary Unmatched ISBN",
                            "artistName": "Cassandra Khaw",
                            "description": "Matched via Apple Books fallback when primary ISBN and title queries miss.",
                        }
                    ]
                },
            )
        if "Outage ISBN Candidate" in term:
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "trackId": 6758952748,
                            "trackName": "Outage ISBN Candidate",
                            "artistName": "Cassandra Khaw",
                            "description": "Matched via Apple fallback during Google Books outage.",
                        }
                    ]
                },
            )
        return httpx.Response(200, json={"results": []})

    apple_route = respx.get(APPLE_BOOKS_SEARCH).mock(side_effect=apple_handler)

    healthy_result = asyncio.run(audit_candidates(only_pending=True))
    healthy_quality = row("SELECT * FROM candidate_quality WHERE candidate_id=?", (healthy_isbn_id,))
    assert healthy_result["accepted"] == 1
    assert len(apple_route.calls) == 1
    assert healthy_quality["quality_status"] == "accepted"
    assert healthy_quality["provider"] == "apple_books"
    assert healthy_quality["provider_id"] == "6758952747"
    assert healthy_quality["work_id"] == "6758952747"
    assert healthy_quality["isbn13"] == "9780307474278"
    assert healthy_quality["isbn10"] == "0307474275"
    assert healthy_quality["isbn_verified"] == 0
    assert json.loads(healthy_quality["flags_json"]) == []

    outage_isbn_id = add_candidate(
        "Outage ISBN Candidate",
        "Cassandra Khaw",
        isbn13="9780061120084",
        isbn10="0061120081",
    )
    with transaction() as con:
        con.execute(
            "UPDATE candidate_quality SET quality_status='pending',audit_version=? WHERE candidate_id=?",
            (QUALITY_VERSION, outage_isbn_id),
        )
    ol_route.mock(return_value=httpx.Response(200, json={"docs": []}))
    gb_route.mock(return_value=httpx.Response(503))

    outage_result = asyncio.run(audit_candidates(only_pending=True))
    outage_quality = row("SELECT * FROM candidate_quality WHERE candidate_id=?", (outage_isbn_id,))
    assert outage_result["accepted"] == 1
    assert len(apple_route.calls) == 2
    assert outage_quality["quality_status"] == "accepted"
    assert outage_quality["provider"] == "apple_books"
    assert outage_quality["provider_id"] == "6758952748"
    assert outage_quality["work_id"] == "6758952748"
    assert outage_quality["isbn13"] == "9780061120084"
    assert outage_quality["isbn10"] == "0061120081"
    assert outage_quality["isbn_verified"] == 0
    assert "catalog_primary_unavailable" in json.loads(outage_quality["flags_json"])


@respx.mock
def test_complete_frontlist_isbn_runs_title_and_apple_fallbacks_and_preserves_source_health(database):
    from afterword_engine.main import _reconcile_post_audit_sources
    from afterword_engine.quality import _candidate_fields_complete

    with transaction() as con:
        web_source_id = con.execute(
            "INSERT INTO sources(name,url,kind,enabled,last_status) "
            "VALUES('Publisher Frontlist','https://www.penguinrandomhouse.com/frontlist','web',1,'ok:3')"
        ).lastrowid

    def insert_complete_frontlist_candidate(title: str, author: str, *, isbn13: str, isbn10: str = "") -> int:
        with transaction() as con:
            cid = con.execute(
                """INSERT INTO candidates(
                    title,author,description,cover_url,release_date,date_kind,genres,
                    isbn13,isbn10,source_url,source_id,status,normalized_key
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,'new',?)""",
                (
                    title,
                    author,
                    "A complete publisher-supplied frontlist synopsis for an upcoming hardcover novel.",
                    "https://images.penguinrandomhouse.com/cover/frontlist.jpg",
                    "2027-04-06",
                    "source",
                    '["Literary fiction"]',
                    isbn13,
                    isbn10,
                    "https://www.penguinrandomhouse.com/books/999/frontlist/",
                    web_source_id,
                    f"{title.lower().replace(' ', '-')}-{author.lower().replace(' ', '-')}",
                ),
            ).lastrowid
            con.execute(
                "INSERT OR IGNORE INTO candidate_sources(candidate_id,source_id) VALUES(?,?)",
                (cid, web_source_id),
            )
            con.execute(
                "INSERT OR REPLACE INTO candidate_quality(candidate_id,quality_status,audit_version) "
                "VALUES(?,'pending',?)",
                (cid, QUALITY_VERSION),
            )
        stored = row("SELECT * FROM candidates WHERE id=?", (cid,))
        assert _candidate_fields_complete(stored) is True
        return int(cid)

    stage2_unverified_id = insert_complete_frontlist_candidate(
        "Upcoming Stage Two Work",
        "N. K. Jemisin",
        isbn13="9780316509886",
        isbn10="0316509884",
    )
    stage2_verified_id = insert_complete_frontlist_candidate(
        "Upcoming Stage Two Verified ISBN",
        "Emily St. John Mandel",
        isbn13="9780593321447",
        isbn10="0593321448",
    )
    stage3_apple_id = insert_complete_frontlist_candidate(
        "Upcoming Apple Frontlist",
        "Rebecca Roanhorse",
        isbn13="9781982195991",
    )

    def ol_handler(request):
        if request.url.params.get("isbn"):
            return httpx.Response(200, json={"docs": []})
        title = request.url.params.get("title", "")
        if "Upcoming Stage Two Work" in title:
            return httpx.Response(
                200,
                json={
                    "docs": [
                        {
                            "key": "/works/OL888001W",
                            "title": "Upcoming Stage Two Work",
                            "author_name": ["N. K. Jemisin"],
                            "first_publish_year": 2027,
                            "isbn": ["9780316509879"],
                        }
                    ]
                },
            )
        if "Upcoming Stage Two Verified ISBN" in title:
            return httpx.Response(
                200,
                json={
                    "docs": [
                        {
                            "key": "/works/OL888002W",
                            "title": "Upcoming Stage Two Verified ISBN",
                            "author_name": ["Emily St. John Mandel"],
                            "first_publish_year": 2027,
                            "isbn": ["9780593321447"],
                        }
                    ]
                },
            )
        return httpx.Response(200, json={"docs": []})

    def apple_handler(request):
        term = request.url.params.get("term", "")
        if "Upcoming Apple Frontlist" in term and request.url.params.get("media") == "ebook":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "trackId": 1999888777,
                            "trackName": "Upcoming Apple Frontlist",
                            "artistName": "Rebecca Roanhorse",
                            "description": "Apple Books pre-order listing.",
                            "genres": ["Sci-Fi & Fantasy", "Books"],
                            "releaseDate": "2027-04-06T07:00:00Z",
                        }
                    ]
                },
            )
        return httpx.Response(200, json={"results": []})

    respx.get(OPEN_LIBRARY_SEARCH).mock(side_effect=ol_handler)
    respx.get(GOOGLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"items": []}))
    respx.get(APPLE_BOOKS_SEARCH).mock(side_effect=apple_handler)

    audit_result = asyncio.run(audit_candidates(only_pending=True))
    assert audit_result["accepted"] == 3
    assert audit_result["quarantine"] == 0

    assert _reconcile_post_audit_sources() == []
    assert row("SELECT last_status FROM sources WHERE id=?", (web_source_id,))["last_status"] == "ok:3"

    q_stage2_unverified = row("SELECT * FROM candidate_quality WHERE candidate_id=?", (stage2_unverified_id,))
    assert q_stage2_unverified["quality_status"] == "accepted"
    assert q_stage2_unverified["provider"] == "openlibrary"
    assert q_stage2_unverified["openlibrary_work_id"] == "/works/OL888001W"
    assert q_stage2_unverified["isbn13"] == "9780316509886"
    assert q_stage2_unverified["isbn10"] == "0316509884"
    assert q_stage2_unverified["isbn_verified"] == 0
    assert row("SELECT release_date,date_kind FROM candidates WHERE id=?", (stage2_unverified_id,)) == {
        "release_date": "2027-04-06",
        "date_kind": "source",
    }

    q_stage2_verified = row("SELECT * FROM candidate_quality WHERE candidate_id=?", (stage2_verified_id,))
    assert q_stage2_verified["quality_status"] == "accepted"
    assert q_stage2_verified["openlibrary_work_id"] == "/works/OL888002W"
    assert q_stage2_verified["isbn13"] == "9780593321447"
    assert q_stage2_verified["isbn10"] == "0593321448"
    assert q_stage2_verified["isbn_verified"] == 1

    q_stage3_apple = row("SELECT * FROM candidate_quality WHERE candidate_id=?", (stage3_apple_id,))
    assert q_stage3_apple["quality_status"] == "accepted"
    assert q_stage3_apple["provider"] == "apple_books"
    assert q_stage3_apple["work_id"] == "1999888777"
    assert q_stage3_apple["isbn13"] == "9781982195991"
    assert q_stage3_apple["isbn_verified"] == 0
    assert json.loads(q_stage3_apple["flags_json"]) == []


@respx.mock
def test_audit_classifies_apple_books_429_and_503_as_retryable_outages(database):
    first_429_id = add_candidate("Apple Rate Limited One", "Author One")
    second_429_id = add_candidate("Apple Rate Limited Two", "Author Two")
    with transaction() as con:
        con.execute("UPDATE sources SET enabled=1 WHERE url='builtin://upcoming'")
        con.execute(
            "UPDATE candidate_quality SET quality_status='pending',audit_version=? WHERE candidate_id IN (?,?)",
            (QUALITY_VERSION, first_429_id, second_429_id),
        )

    respx.get(OPEN_LIBRARY_SEARCH).mock(return_value=httpx.Response(200, json={"docs": []}))
    respx.get(GOOGLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"items": []}))
    apple_route = respx.get(APPLE_BOOKS_SEARCH).mock(return_value=httpx.Response(429))

    result = asyncio.run(audit_candidates(only_pending=True))
    assert result["quarantine"] == 2
    assert len(apple_route.calls) == 1
    for cid in (first_429_id, second_429_id):
        flags = json.loads(row("SELECT flags_json FROM candidate_quality WHERE candidate_id=?", (cid,))["flags_json"])
        assert "catalog_provider_unavailable" in flags
        assert "catalog_provider_rate_limited" in flags
        assert "catalog_unmatched" not in flags

    service_503_id = add_candidate("Apple Unavailable Three", "Author Three")
    with transaction() as con:
        con.execute(
            "UPDATE candidate_quality SET quality_status='pending',audit_version=? WHERE candidate_id=?",
            (QUALITY_VERSION, service_503_id),
        )
    apple_route.mock(return_value=httpx.Response(503))

    result_503 = asyncio.run(audit_candidates(only_pending=True))
    assert result_503["audited"] == 1
    assert result_503["quarantine"] == 1
    flags_503 = json.loads(
        row("SELECT flags_json FROM candidate_quality WHERE candidate_id=?", (service_503_id,))["flags_json"]
    )
    assert flags_503 == ["catalog_provider_unavailable"]

    assert candidate_quality_audit_candidates(limit=50) == []
    with transaction() as con:
        con.execute(
            "UPDATE candidate_quality SET audited_at='2000-01-01 00:00:00' WHERE candidate_id IN (?,?,?)",
            (first_429_id, second_429_id, service_503_id),
        )
    due_ids = {int(item["id"]) for item in candidate_quality_audit_candidates(limit=50)}
    assert {first_429_id, second_429_id, service_503_id} <= due_ids


@pytest.mark.usefixtures("google_books_key")
@respx.mock
def test_apple_books_outage_fallback_backfills_primary_identifiers_after_recovery(database):
    backfill_id = add_candidate("Recoverable Primary Work", "Clara Vance")
    apple_only_id = add_candidate("Apple Exclusive Audiobook", "Devon Hart")
    legacy_apple_id = add_candidate("Legacy Empty Work ID", "Elena Rostova")
    with transaction() as con:
        con.execute("UPDATE sources SET enabled=1 WHERE url='builtin://upcoming'")
        con.execute(
            "UPDATE candidate_quality SET quality_status='pending',audit_version=? WHERE candidate_id IN (?,?)",
            (QUALITY_VERSION, backfill_id, apple_only_id),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',provider='apple_books',"
            "provider_id='555444333',work_id='',audit_version=?,audited_at='2026-10-01T00:00:00+00:00' "
            "WHERE candidate_id=?",
            (QUALITY_VERSION, legacy_apple_id),
        )

    ol_route = respx.get(OPEN_LIBRARY_SEARCH).mock(return_value=httpx.Response(200, json={"docs": []}))
    gb_route = respx.get(GOOGLE_BOOKS_SEARCH).mock(return_value=httpx.Response(503))

    def apple_initial(request):
        term = request.url.params.get("term", "")
        media = request.url.params.get("media", "")
        if "Recoverable Primary Work" in term and media == "ebook":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "trackId": 111222333,
                            "trackName": "Recoverable Primary Work",
                            "artistName": "Clara Vance",
                            "description": "Apple fallback description.",
                            "genres": ["Fiction", "Books"],
                            "releaseDate": "2026-04-14T07:00:00Z",
                        }
                    ]
                },
            )
        if "Apple Exclusive Audiobook" in term and media == "audiobook":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "collectionId": 999888777,
                            "collectionName": "Apple Exclusive Audiobook",
                            "artistName": "Devon Hart",
                            "primaryGenreName": "Mystery & Thrillers",
                        }
                    ]
                },
            )
        if "Legacy Empty Work ID" in term and media == "ebook":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "trackId": 555444333,
                            "trackName": "Legacy Empty Work ID",
                            "artistName": "Elena Rostova",
                        }
                    ]
                },
            )
        return httpx.Response(200, json={"results": []})

    respx.get(APPLE_BOOKS_SEARCH).mock(side_effect=apple_initial)

    first_run = asyncio.run(audit_candidates(only_pending=True))
    assert first_run["accepted"] == 3
    for cid in (backfill_id, apple_only_id):
        q_row = row("SELECT * FROM candidate_quality WHERE candidate_id=?", (cid,))
        assert q_row["quality_status"] == "accepted"
        assert q_row["provider"] == "apple_books"
        assert "catalog_primary_unavailable" in json.loads(q_row["flags_json"])

    # Not eligible before CATALOG_PROVIDER_RETRY_HOURS.
    assert candidate_quality_audit_candidates(limit=50) == []

    # Advance past retry window and bring Open Library / Google Books back online.
    with transaction() as con:
        con.execute(
            "UPDATE candidate_quality SET audited_at='2000-01-01 00:00:00' WHERE candidate_id IN (?,?,?)",
            (backfill_id, apple_only_id, legacy_apple_id),
        )

    def ol_recovered(request):
        title = request.url.params.get("title", "")
        if "Recoverable Primary Work" in title:
            return httpx.Response(
                200,
                json={
                    "docs": [
                        {
                            "key": "/works/OL987654W",
                            "title": "Recoverable Primary Work",
                            "author_name": ["Clara Vance"],
                            "isbn": ["0307474275"],
                            "first_publish_year": 2026,
                        }
                    ]
                },
            )
        return httpx.Response(200, json={"docs": []})

    ol_route.mock(side_effect=ol_recovered)
    gb_route.mock(return_value=httpx.Response(200, json={"items": []}))

    due_ids = {int(item["id"]) for item in candidate_quality_audit_candidates(limit=50)}
    assert {backfill_id, apple_only_id} <= due_ids

    recovery_run = asyncio.run(audit_candidates(only_pending=True))
    assert recovery_run["accepted"] >= 2

    recovered_q = row("SELECT * FROM candidate_quality WHERE candidate_id=?", (backfill_id,))
    assert recovered_q["provider"] == "openlibrary"
    assert recovered_q["work_id"] == "/works/OL987654W"
    assert recovered_q["isbn13"] == "9780307474278"
    assert recovered_q["isbn10"] == "0307474275"
    assert json.loads(recovered_q["flags_json"]) == []

    apple_only_q = row("SELECT * FROM candidate_quality WHERE candidate_id=?", (apple_only_id,))
    assert apple_only_q["provider"] == "apple_books"
    assert apple_only_q["work_id"] == "999888777"
    assert json.loads(apple_only_q["flags_json"]) == []

    legacy_q = row("SELECT * FROM candidate_quality WHERE candidate_id=?", (legacy_apple_id,))
    assert legacy_q["work_id"] == "555444333"

    # Even if audited_at is aged again, cleared flags and populated work_id prevent repeat lookups.
    with transaction() as con:
        con.execute(
            "UPDATE candidate_quality SET audited_at='2000-01-01 00:00:00' WHERE candidate_id IN (?,?,?)",
            (backfill_id, apple_only_id, legacy_apple_id),
        )
    assert candidate_quality_audit_candidates(limit=50) == []


@respx.mock
def test_reaudit_keeps_accepted_status_when_apple_books_has_transient_outage(database):
    from afterword_engine.main import recommendation_list

    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected'")
        con.execute("UPDATE sources SET enabled=1 WHERE url='builtin://upcoming'")

    primary_outage_id = add_candidate(
        "Transient Reaudit Primary Outage",
        "Clara Vance",
        status="recommended",
    )
    legacy_empty_work_id = add_candidate(
        "Transient Reaudit Legacy Apple",
        "Elena Rostova",
        status="recommended",
    )
    with transaction() as con:
        con.execute("UPDATE candidates SET score=92 WHERE id IN (?,?)", (primary_outage_id, legacy_empty_work_id))
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.94,"
            "provider='apple_books',provider_id='111222333',work_id='111222333',"
            "title_match=1.0,author_match=1.0,flags_json=?,audit_version=?,"
            "audited_at='2000-01-01 00:00:00' WHERE candidate_id=?",
            ('["catalog_primary_unavailable"]', QUALITY_VERSION, primary_outage_id),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.91,"
            "provider='apple_books',provider_id='555444333',work_id='',"
            "title_match=0.95,author_match=1.0,flags_json='[]',audit_version=?,"
            "audited_at='2000-01-01 00:00:00' WHERE candidate_id=?",
            (QUALITY_VERSION, legacy_empty_work_id),
        )

    respx.get(OPEN_LIBRARY_SEARCH).mock(return_value=httpx.Response(200, json={"docs": []}))
    respx.get(GOOGLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"items": []}))
    apple_route = respx.get(APPLE_BOOKS_SEARCH).mock(return_value=httpx.Response(503))

    outage_reaudit = asyncio.run(audit_candidates(only_pending=True))
    assert outage_reaudit["audited"] == 2
    assert outage_reaudit["accepted"] == 2
    assert outage_reaudit["quarantine"] == 0

    primary_q = row("SELECT * FROM candidate_quality WHERE candidate_id=?", (primary_outage_id,))
    assert primary_q["quality_status"] == "accepted"
    assert primary_q["quality_score"] == pytest.approx(0.94)
    assert primary_q["provider"] == "apple_books"
    assert primary_q["provider_id"] == "111222333"
    assert primary_q["work_id"] == "111222333"
    assert set(json.loads(primary_q["flags_json"])) == {
        "catalog_primary_unavailable",
        "catalog_provider_unavailable",
    }

    legacy_q = row("SELECT * FROM candidate_quality WHERE candidate_id=?", (legacy_empty_work_id,))
    assert legacy_q["quality_status"] == "accepted"
    assert legacy_q["quality_score"] == pytest.approx(0.91)
    assert legacy_q["provider"] == "apple_books"
    assert legacy_q["provider_id"] == "555444333"
    assert legacy_q["work_id"] == ""
    assert json.loads(legacy_q["flags_json"]) == ["catalog_provider_unavailable"]

    visible_ids = {item["id"] for item in recommendation_list(status="recommended", limit=None)}
    assert {primary_outage_id, legacy_empty_work_id} <= visible_ids
    assert candidate_quality_audit_candidates(limit=50) == []

    # Also verify HTTP 429 rate-limit during re-audit keeps accepted status, then recovers cleanly.
    with transaction() as con:
        con.execute(
            "UPDATE candidate_quality SET audited_at='2000-01-01 00:00:00' WHERE candidate_id IN (?,?)",
            (primary_outage_id, legacy_empty_work_id),
        )
    apple_route.mock(return_value=httpx.Response(429))

    rate_limit_reaudit = asyncio.run(audit_candidates(only_pending=True))
    assert rate_limit_reaudit["accepted"] == 2
    assert rate_limit_reaudit["quarantine"] == 0
    for cid in (primary_outage_id, legacy_empty_work_id):
        q_row = row("SELECT quality_status,flags_json FROM candidate_quality WHERE candidate_id=?", (cid,))
        assert q_row["quality_status"] == "accepted"
        assert "catalog_provider_rate_limited" in json.loads(q_row["flags_json"])

    with transaction() as con:
        con.execute(
            "UPDATE candidate_quality SET audited_at='2000-01-01 00:00:00' WHERE candidate_id IN (?,?)",
            (primary_outage_id, legacy_empty_work_id),
        )

    def apple_recovered(request):
        term = request.url.params.get("term", "")
        if "Primary Outage" in term:
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "trackId": 111222333,
                            "trackName": "Transient Reaudit Primary Outage",
                            "artistName": "Clara Vance",
                        }
                    ]
                },
            )
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "trackId": 555444333,
                        "trackName": "Transient Reaudit Legacy Apple",
                        "artistName": "Elena Rostova",
                    }
                ]
            },
        )

    apple_route.mock(side_effect=apple_recovered)
    recovered = asyncio.run(audit_candidates(only_pending=True))
    assert recovered["accepted"] == 2
    for cid, expected_work_id in (
        (primary_outage_id, "111222333"),
        (legacy_empty_work_id, "555444333"),
    ):
        q_row = row("SELECT quality_status,work_id,flags_json FROM candidate_quality WHERE candidate_id=?", (cid,))
        assert q_row["quality_status"] == "accepted"
        assert q_row["work_id"] == expected_work_id
        assert json.loads(q_row["flags_json"]) == []


@respx.mock
def test_reaudit_keeps_accepted_status_on_weak_primary_match_plus_apple_503(database):
    from afterword_engine.main import recommendation_list

    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected'")
        con.execute("UPDATE sources SET enabled=1 WHERE url='builtin://upcoming'")

    unrelated_author_id = add_candidate(
        "Weak Primary Match Book",
        "Clara Vance",
        status="recommended",
    )
    surname_only_id = add_candidate(
        "Shared Surname Echoes",
        "Clara Vance",
        status="recommended",
    )
    with transaction() as con:
        con.execute(
            "UPDATE candidates SET score=93,description='Verified Apple synopsis.',"
            "genres='[\"Literary Fiction\"]' WHERE id IN (?,?)",
            (unrelated_author_id, surname_only_id),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.96,"
            "provider='apple_books',provider_id='777888999',work_id='777888999',"
            "title_match=1.0,author_match=1.0,flags_json=?,audit_version=?,"
            "audited_at='2000-01-01 00:00:00' WHERE candidate_id=?",
            ('["catalog_primary_unavailable"]', QUALITY_VERSION, unrelated_author_id),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.92,"
            "provider='apple_books',provider_id='888999000',work_id='',"
            "title_match=0.96,author_match=1.0,flags_json='[]',audit_version=?,"
            "audited_at='2000-01-01 00:00:00' WHERE candidate_id=?",
            (QUALITY_VERSION, surname_only_id),
        )

    def ol_weak_primary(request):
        title = request.url.params.get("title", "")
        if "Weak Primary Match Book" in title:
            # Non-accepted primary match: exact title, completely different author (quality_score=0.65 < 0.82).
            return httpx.Response(
                200,
                json={
                    "docs": [
                        {
                            "key": "/works/OLWEAK1W",
                            "title": "Weak Primary Match Book",
                            "author_name": ["Unrelated Author"],
                            "isbn": ["0306406152"],
                            "description": "Wrong book synopsis that must not overwrite candidate.",
                            "subject": ["Cooking"],
                        }
                    ]
                },
            )
        # Non-accepted primary match with surname-only author overlap (title_match=1.0, author_match=0.55 < 0.65,
        # quality_score=0.8425 >= 0.82): still non-accepted and must not quarantine on Apple 503.
        return httpx.Response(
            200,
            json={
                "docs": [
                    {
                        "key": "/works/OLWEAK2W",
                        "title": "Shared Surname Echoes",
                        "author_name": ["Robert Vance"],
                        "isbn": ["0306406152"],
                        "description": "Wrong surname-only synopsis.",
                        "subject": ["Gardening"],
                    }
                ]
            },
        )

    ol_route = respx.get(OPEN_LIBRARY_SEARCH).mock(side_effect=ol_weak_primary)
    respx.get(GOOGLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"items": []}))
    apple_route = respx.get(APPLE_BOOKS_SEARCH).mock(return_value=httpx.Response(503))

    reaudit_503 = asyncio.run(audit_candidates(only_pending=True))
    assert len(ol_route.calls) == 2
    assert len(apple_route.calls) == 4  # ebook + audiobook for both candidates
    assert reaudit_503["audited"] == 2
    assert reaudit_503["accepted"] == 2
    assert reaudit_503["quarantine"] == 0

    first_q = row("SELECT * FROM candidate_quality WHERE candidate_id=?", (unrelated_author_id,))
    assert first_q["quality_status"] == "accepted"
    assert first_q["quality_score"] == pytest.approx(0.96)
    assert first_q["provider"] == "apple_books"
    assert first_q["provider_id"] == "777888999"
    assert first_q["work_id"] == "777888999"
    assert first_q["isbn13"] == ""
    assert set(json.loads(first_q["flags_json"])) == {
        "catalog_primary_unavailable",
        "catalog_provider_unavailable",
    }

    second_q = row("SELECT * FROM candidate_quality WHERE candidate_id=?", (surname_only_id,))
    assert second_q["quality_status"] == "accepted"
    assert second_q["quality_score"] == pytest.approx(0.92)
    assert second_q["provider"] == "apple_books"
    assert second_q["provider_id"] == "888999000"
    assert second_q["work_id"] == ""
    assert second_q["isbn13"] == ""
    assert json.loads(second_q["flags_json"]) == ["catalog_provider_unavailable"]

    for cid in (unrelated_author_id, surname_only_id):
        cand = row("SELECT description,genres FROM candidates WHERE id=?", (cid,))
        assert cand["description"] == "Verified Apple synopsis."
        assert json.loads(cand["genres"]) == ["Literary Fiction"]

    visible_ids = {item["id"] for item in recommendation_list(status="recommended", limit=None)}
    assert {unrelated_author_id, surname_only_id} <= visible_ids
    assert candidate_quality_audit_candidates(limit=50) == []

    # Also verify weak primary match + Apple 429 keeps accepted status, and recovery promotes/backfills cleanly.
    with transaction() as con:
        con.execute(
            "UPDATE candidate_quality SET audited_at='2000-01-01 00:00:00' WHERE candidate_id IN (?,?)",
            (unrelated_author_id, surname_only_id),
        )
    apple_route.mock(return_value=httpx.Response(429))

    reaudit_429 = asyncio.run(audit_candidates(only_pending=True))
    assert reaudit_429["accepted"] == 2
    assert reaudit_429["quarantine"] == 0
    for cid in (unrelated_author_id, surname_only_id):
        q_row = row("SELECT quality_status,flags_json FROM candidate_quality WHERE candidate_id=?", (cid,))
        assert q_row["quality_status"] == "accepted"
        assert "catalog_provider_rate_limited" in json.loads(q_row["flags_json"])

    # When Apple recovers with an accepted match (even if its score is slightly lower than the surname-only
    # non-accepted primary match's 0.8425), resolve_catalog_match chooses the verified accepted record.
    with transaction() as con:
        con.execute(
            "UPDATE candidate_quality SET audited_at='2000-01-01 00:00:00' WHERE candidate_id IN (?,?)",
            (unrelated_author_id, surname_only_id),
        )

    def apple_recovered(request):
        term = request.url.params.get("term", "")
        if "Weak Primary Match Book" in term:
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "trackId": 777888999,
                            "trackName": "Weak Primary Match Book",
                            "artistName": "Clara Vance",
                        }
                    ]
                },
            )
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "trackId": 888999000,
                        "trackName": "Shared Surname Echoes: A Novel",
                        "artistName": "C. Vance",
                    }
                ]
            },
        )

    apple_route.mock(side_effect=apple_recovered)
    recovered = asyncio.run(audit_candidates(only_pending=True))
    assert recovered["accepted"] == 2
    assert recovered["quarantine"] == 0
    for cid, expected_work_id in (
        (unrelated_author_id, "777888999"),
        (surname_only_id, "888999000"),
    ):
        q_row = row("SELECT quality_status,provider,work_id,flags_json FROM candidate_quality WHERE candidate_id=?", (cid,))
        assert q_row["quality_status"] == "accepted"
        assert q_row["provider"] == "apple_books"
        assert q_row["work_id"] == expected_work_id
        assert json.loads(q_row["flags_json"]) == []


def test_dedupe_and_hide_reject_candidates_handles_apple_work_keys_and_preserves_winner(database):
    from afterword_engine.main import recommendation_list

    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected'")
        con.execute("UPDATE sources SET enabled=1 WHERE url='builtin://upcoming'")

    imported_id = add_candidate("Saltwater House", "Nora Bell", status="imported")
    shortlist_dup_id = add_candidate(
        "Saltwater House: Collector's Edition",
        "Nora Bell",
        status="recommended",
    )
    winner_id = add_candidate("Cedar Ridge", "Maren Solis", status="recommended")
    loser_id = add_candidate(
        "Cedar Ridge: Deluxe Audio Edition",
        "Maren Solis",
        status="recommended",
    )
    read_dup_id = add_candidate("Already Finished Apple Book", "Devon Hart", status="recommended")

    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,rating,source) VALUES(?,?,5,'test')",
            ("Already Finished Apple Book", "Devon Hart"),
        )
        con.execute("UPDATE candidates SET score=70, description='Full synopsis.' WHERE id=?", (winner_id,))
        con.execute("UPDATE candidates SET score=99, description='' WHERE id=?", (loser_id,))
        con.execute("UPDATE candidates SET score=95 WHERE id IN (?,?)", (shortlist_dup_id, read_dup_id))
        for cid, pid, wid, qscore in (
            (imported_id, "900100200", "900100200", 0.90),
            (shortlist_dup_id, "900100200", "900100200", 0.90),
            (winner_id, "900100300", "900100300", 0.95),
            (loser_id, "900100300", "", 0.88),
            (read_dup_id, "900100400", "900100400", 0.92),
        ):
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',quality_score=?,"
                "provider='apple_books',provider_id=?,work_id=? WHERE candidate_id=?",
                (qscore, pid, wid, cid),
            )

        # Both connection-backed and default rows()-backed serving filter consistently before dedupe
        # (serving orders by c.score DESC, so loser_id leads until _dedupe_and_hide promotes quality_score/synopsis).
        conn_visible = [item["id"] for item in recommendation_list(con, status="recommended", limit=None)]
    rows_visible = [item["id"] for item in recommendation_list(status="recommended", limit=None)]
    assert conn_visible == [loser_id]
    assert rows_visible == [loser_id]

    with transaction() as con:
        changed = _dedupe_and_hide(con)
        conn_after_dedupe = [item["id"] for item in recommendation_list(con, status="recommended", limit=None)]
    assert changed == 3
    assert conn_after_dedupe == [winner_id]
    assert [item["id"] for item in recommendation_list(status="recommended", limit=None)] == [winner_id]

    for cid, expected_flag in (
        (read_dup_id, "read_overlap"),
        (shortlist_dup_id, "shortlisted_overlap"),
        (loser_id, "duplicate_identity"),
    ):
        cand_row = row("SELECT status FROM candidates WHERE id=?", (cid,))
        qual_row = row("SELECT quality_status,flags_json FROM candidate_quality WHERE candidate_id=?", (cid,))
        assert cand_row["status"] == "hidden"
        assert qual_row["quality_status"] == "accepted"
        assert json.loads(qual_row["flags_json"]) == [expected_flag]

    winner_cand = row("SELECT status FROM candidates WHERE id=?", (winner_id,))
    winner_qual = row("SELECT quality_status FROM candidate_quality WHERE candidate_id=?", (winner_id,))
    assert winner_cand["status"] == "recommended"
    assert winner_qual["quality_status"] == "accepted"
    assert recommendation_list(status="decisions", limit=None) == []


@respx.mock
def test_audit_commits_10_row_subbatches_updates_progress_and_preserves_90_rows_at_91(
    database, monkeypatch
):
    from afterword_engine import quality as quality_module

    candidate_ids = [
        add_candidate(f"Subbatch Book {index}", f"Author {index}")
        for index in range(100)
    ]
    with transaction() as con:
        con.executemany(
            "UPDATE candidate_quality SET quality_status='pending',audit_version='candidate-quality-v1' "
            "WHERE candidate_id=?",
            ((cid,) for cid in candidate_ids),
        )
        con.execute(
            "INSERT INTO jobs(id,kind,status,progress) VALUES('job-91','candidate_quality','running',0)"
        )

    observed_progress: list[float] = []
    real_audit_one = quality_module._audit_one

    async def interrupting_audit_one(candidate, *args, **kwargs):
        if candidate["title"] == "Subbatch Book 90":
            current = row("SELECT progress FROM jobs WHERE id='job-91'")
            observed_progress.append(float(current["progress"]))
            raise RuntimeError("Simulated provider crash at row 91")
        return await real_audit_one(candidate, *args, **kwargs)

    monkeypatch.setattr(quality_module, "_audit_one", interrupting_audit_one)

    def ol_handler(request):
        title = request.url.params.get("title", "")
        return httpx.Response(
            200,
            json={
                "docs": [
                    {
                        "key": f"/works/OL_{title.replace(' ', '_')}",
                        "title": title,
                        "author_name": [request.url.params.get("author", "Author")],
                    }
                ]
            },
        )

    respx.get(OPEN_LIBRARY_SEARCH).mock(side_effect=ol_handler)
    respx.get(GOOGLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"items": []}))

    with pytest.raises(RuntimeError, match="Simulated provider crash at row 91"):
        asyncio.run(audit_candidates(only_pending=False, job_id="job-91"))

    assert observed_progress == [pytest.approx(0.9)]
    job = row("SELECT progress FROM jobs WHERE id='job-91'")
    assert job["progress"] == pytest.approx(0.9)

    committed = rows(
        "SELECT candidate_id,quality_status,audit_version,audited_at "
        "FROM candidate_quality WHERE candidate_id IN (%s) ORDER BY candidate_id"
        % ",".join("?" for _ in candidate_ids),
        tuple(candidate_ids),
    )
    accepted_ids = [
        item["candidate_id"]
        for item in committed
        if item["quality_status"] == "accepted" and item["audit_version"] == QUALITY_VERSION
    ]
    pending_ids = [
        item["candidate_id"]
        for item in committed
        if item["quality_status"] == "pending"
    ]
    assert accepted_ids == candidate_ids[:90]
    assert pending_ids == candidate_ids[90:]


@respx.mock
def test_audit_stops_cleanly_between_subbatches_during_shutdown(database):
    candidate_ids = [
        add_candidate(f"Shutdown Book {index}", f"Author {index}")
        for index in range(25)
    ]
    with transaction() as con:
        con.executemany(
            "UPDATE candidate_quality SET quality_status='pending',audit_version='candidate-quality-v1' "
            "WHERE candidate_id=?",
            ((cid,) for cid in candidate_ids),
        )
        con.execute(
            "INSERT INTO jobs(id,kind,status,progress) VALUES('job-stop','candidate_quality','running',0)"
        )

    stop = asyncio.Event()
    calls: list[str] = []

    def ol_handler(request):
        title = request.url.params.get("title", "")
        calls.append(title)
        if len(calls) == 10:
            stop.set()
        return httpx.Response(
            200,
            json={
                "docs": [
                    {
                        "key": f"/works/OL_{len(calls)}",
                        "title": title,
                        "author_name": [request.url.params.get("author", "Author")],
                    }
                ]
            },
        )

    respx.get(OPEN_LIBRARY_SEARCH).mock(side_effect=ol_handler)
    respx.get(GOOGLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"items": []}))

    result = asyncio.run(
        audit_candidates(only_pending=False, job_id="job-stop", stop=stop)
    )
    assert result["audited"] == 10
    assert result["accepted"] == 10
    assert result["stopped"] is True
    assert len(calls) == 10
    assert row("SELECT progress FROM jobs WHERE id='job-stop'")["progress"] == pytest.approx(0.4)


@respx.mock
def test_full_sweep_skips_curated_demo_rows_and_already_audited_sweep_rows(database):
    first = add_candidate("Sweep Book One", "Writer One")
    second = add_candidate("Sweep Book Two", "Writer Two")
    with transaction() as con:
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',audit_version=?,audited_at='2026-01-01 00:00:00' "
            "WHERE candidate_id IN (?,?)",
            (QUALITY_VERSION, first, second),
        )
    curated_ids = [
        item["candidate_id"]
        for item in rows(
            "SELECT candidate_id FROM candidate_quality WHERE audit_version='builtin-curated-v1'"
        )
    ]
    assert len(curated_ids) > 0

    called_titles: list[str] = []

    def ol_handler(request):
        title = request.url.params.get("title", "")
        called_titles.append(title)
        return httpx.Response(
            200,
            json={
                "docs": [
                    {
                        "key": f"/works/OL_{title.replace(' ', '_')}",
                        "title": title,
                        "author_name": [request.url.params.get("author", "Writer")],
                    }
                ]
            },
        )

    respx.get(OPEN_LIBRARY_SEARCH).mock(side_effect=ol_handler)
    respx.get(GOOGLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"items": []}))

    # Incremental mode skips current accepted rows and curated demo rows.
    assert asyncio.run(audit_candidates(only_pending=True))["audited"] == 0
    assert called_titles == []

    # Full mode re-checks accepted rows once per sweep_started_at while skipping curated demo rows.
    sweep_started_at = "2026-06-01 00:00:00.000000"
    first_pass = asyncio.run(
        audit_candidates(only_pending=False, limit=1, audited_before=sweep_started_at)
    )
    assert first_pass["audited"] == 1
    assert called_titles == ["Sweep Book One"]

    second_pass = asyncio.run(
        audit_candidates(only_pending=False, limit=10, audited_before=sweep_started_at)
    )
    assert second_pass["audited"] == 1
    assert called_titles == ["Sweep Book One", "Sweep Book Two"]

    third_pass = asyncio.run(
        audit_candidates(only_pending=False, limit=10, audited_before=sweep_started_at)
    )
    assert third_pass["audited"] == 0


@respx.mock
def test_audit_runs_dedupe_and_hide_once_after_subbatch_loop(database, monkeypatch):
    from afterword_engine import quality as quality_module

    candidate_ids = [
        add_candidate(f"Batch Dedupe Book {index}", f"Author {index}")
        for index in range(35)
    ]
    with transaction() as con:
        con.executemany(
            "UPDATE candidate_quality SET quality_status='pending',audit_version='candidate-quality-v1' "
            "WHERE candidate_id=?",
            ((cid,) for cid in candidate_ids),
        )

    dedupe_calls = 0
    real_dedupe = quality_module._dedupe_and_hide

    def counted_dedupe(con):
        nonlocal dedupe_calls
        dedupe_calls += 1
        return real_dedupe(con)

    monkeypatch.setattr(quality_module, "_dedupe_and_hide", counted_dedupe)
    respx.get(OPEN_LIBRARY_SEARCH).mock(
        side_effect=lambda req: httpx.Response(
            200,
            json={
                "docs": [
                    {
                        "key": f"/works/OL_{req.url.params.get('title', '').replace(' ', '_')}",
                        "title": req.url.params.get("title", ""),
                        "author_name": [req.url.params.get("author", "Author")],
                    }
                ]
            },
        )
    )
    respx.get(GOOGLE_BOOKS_SEARCH).mock(
        return_value=httpx.Response(200, json={"items": []})
    )

    result = asyncio.run(audit_candidates(only_pending=True, limit=50))
    assert result["audited"] == 35
    assert result["accepted"] == 35
    assert dedupe_calls == 1


def test_candidate_quality_audit_remaining_matches_apple_books_retry_and_work_id_gates(database):
    from afterword_engine.quality import candidate_quality_audit_remaining

    accepted_provider_outage = add_candidate("Accepted Outage Retry", "Clara Vance")
    accepted_primary_outage = add_candidate("Accepted Primary Retry", "Devon Hart")
    legacy_apple_no_work = add_candidate("Legacy Apple Empty Work", "Elena Rostova")
    settled_apple = add_candidate("Settled Apple Book", "Maren Solis")

    with transaction() as con:
        con.execute("UPDATE sources SET enabled=1 WHERE url='builtin://upcoming'")
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',provider='apple_books',"
            "provider_id='101',work_id='101',flags_json=?,audit_version=?,"
            "audited_at='2000-01-01 00:00:00' WHERE candidate_id=?",
            ('["catalog_provider_unavailable"]', QUALITY_VERSION, accepted_provider_outage),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',provider='apple_books',"
            "provider_id='102',work_id='102',flags_json=?,audit_version=?,"
            "audited_at='2000-01-01 00:00:00' WHERE candidate_id=?",
            ('["catalog_primary_unavailable"]', QUALITY_VERSION, accepted_primary_outage),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',provider='apple_books',"
            "provider_id='103',work_id='',flags_json='[]',audit_version=?,"
            "audited_at='2000-01-01 00:00:00' WHERE candidate_id=?",
            (QUALITY_VERSION, legacy_apple_no_work),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',provider='apple_books',"
            "provider_id='104',work_id='104',flags_json='[]',audit_version=?,"
            "audited_at='2000-01-01 00:00:00' WHERE candidate_id=?",
            (QUALITY_VERSION, settled_apple),
        )

    selected_ids = {int(item["id"]) for item in candidate_quality_audit_candidates(limit=50)}
    assert selected_ids == {
        accepted_provider_outage,
        accepted_primary_outage,
        legacy_apple_no_work,
    }
    assert candidate_quality_audit_remaining(mode="incremental") == 3


def test_demo_purge_via_import_csv_restores_four_demo_overlap_works_when_unread(
    tmp_path, monkeypatch
):
    from afterword_engine.config import settings
    from afterword_engine.database import initialize
    from afterword_engine.ingestion import import_csv
    from afterword_engine.main import recommendation_list
    from afterword_engine.quality import _dedupe_and_hide

    monkeypatch.setattr(settings, "db", str(tmp_path / "demo_overlap.db"))
    initialize(seed_demo=True)

    demo_overlap_works = [
        ("Sea of Tranquility", "Emily St. John Mandel", "/works/OL26232854W"),
        ("The Fifth Season", "N. K. Jemisin", "/works/OL17363125W"),
        ("Piranesi", "Susanna Clarke", "/works/OL20884355W"),
        ("The Only Good Indians", "Stephen Graham Jones", "/works/OL20798031W"),
    ]
    overlap_ids: dict[str, int] = {}
    for title, author, work_id in demo_overlap_works:
        cid = add_candidate(title, author, status="recommended")
        overlap_ids[title] = cid
        with transaction() as con:
            con.execute("UPDATE candidates SET score=88.0 WHERE id=?", (cid,))
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.92,"
                "provider='openlibrary',work_id=?,audit_version=? WHERE candidate_id=?",
                (work_id, QUALITY_VERSION, cid),
            )

    actually_read_cid = add_candidate(
        "Project Hail Mary", "Andy Weir", status="recommended"
    )
    with transaction() as con:
        con.execute("UPDATE sources SET enabled=1 WHERE url='builtin://upcoming'")
        con.execute("UPDATE candidates SET score=91.0 WHERE id=?", (actually_read_cid,))
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.95,"
            "provider='openlibrary',work_id='/works/OL24162997W',audit_version=? "
            "WHERE candidate_id=?",
            (QUALITY_VERSION, actually_read_cid),
        )
        hidden_count = _dedupe_and_hide(con)

    assert hidden_count >= 4
    for cid in overlap_ids.values():
        assert row("SELECT status FROM candidates WHERE id=?", (cid,))["status"] == "hidden"
        q_row = row(
            "SELECT quality_status, flags_json FROM candidate_quality WHERE candidate_id=?",
            (cid,),
        )
        assert q_row["quality_status"] == "accepted"
        assert json.loads(q_row["flags_json"]) == ["read_overlap"]
    assert row("SELECT status FROM candidates WHERE id=?", (actually_read_cid,))["status"] == "recommended"

    csv_body = (
        "Title,Author,My Rating,Exclusive Shelf,Date Read\n"
        "Project Hail Mary,Andy Weir,5,read,2026/05/01\n"
        "A Memory Called Empire,Arkady Martine,5,read,2026/05/02\n"
    ).encode("utf-8")
    imported = import_csv(csv_body)
    assert imported["imported"] == 2
    assert row("SELECT COUNT(*) AS count FROM reads WHERE source='demo'")["count"] == 0

    recommended_ids = {item["id"] for item in recommendation_list(status="recommended", limit=None)}
    for title, cid in overlap_ids.items():
        cand = row("SELECT status FROM candidates WHERE id=?", (cid,))
        qual = row(
            "SELECT quality_status, flags_json FROM candidate_quality WHERE candidate_id=?",
            (cid,),
        )
        assert cand["status"] == "recommended", title
        assert qual["quality_status"] == "accepted", title
        assert json.loads(qual["flags_json"]) == [], title
        assert cid in recommended_ids, title

    # Project Hail Mary was present in the real CSV, so it remains hidden as read_overlap.
    hail_mary_cand = row("SELECT status FROM candidates WHERE id=?", (actually_read_cid,))
    hail_mary_qual = row(
        "SELECT quality_status, flags_json FROM candidate_quality WHERE candidate_id=?",
        (actually_read_cid,),
    )
    assert hail_mary_cand["status"] == "hidden"
    assert hail_mary_qual["quality_status"] == "accepted"
    assert json.loads(hail_mary_qual["flags_json"]) == ["read_overlap"]
    assert actually_read_cid not in recommended_ids


def test_reversible_overlap_reconciliation_across_undo_source_toggle_and_serving(database):
    from afterword_engine import profiles
    from afterword_engine.database import demote_orphaned_recommended_candidates

    profiles.initialize_auth()
    from afterword_engine.main import (
        BulkFeedbackIn,
        BulkUndoFeedbackIn,
        BulkUndoItemIn,
        FeedbackIn,
        MarkReadIn,
        UndoFeedbackIn,
        bulk_feedback,
        bulk_undo_feedback,
        feedback,
        mark_recommendation_read,
        overview_payload,
        recommendation_list,
        toggle_source,
        undo_feedback,
    )
    from afterword_engine.quality import (
        _dedupe_and_hide,
        candidate_quality_audit_remaining,
        full_quality_audit_candidates,
    )

    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected'")
        con.execute("UPDATE candidate_quality SET quality_status='rejected'")
        src_a = con.execute(
            "INSERT INTO sources(name,url,kind,enabled) VALUES('Feed A','https://example.com/a','rss',1) RETURNING id"
        ).fetchone()[0]
        src_b = con.execute(
            "INSERT INTO sources(name,url,kind,enabled) VALUES('Feed B','https://example.com/b','rss',1) RETURNING id"
        ).fetchone()[0]

    def _make_edition(title: str, author: str, source_id: int, work_id: str, qscore: float, score: float = 80.0) -> int:
        with transaction() as con:
            cid = con.execute(
                "INSERT INTO candidates(title,author,description,source_id,status,score,normalized_key) "
                "VALUES(?,?,?,?,?,?,?) RETURNING id",
                (
                    title,
                    author,
                    "Full verified catalog synopsis for testing.",
                    source_id,
                    "recommended",
                    score,
                    f"{title.lower()}|{author.lower()}|{source_id}",
                ),
            ).fetchone()[0]
            con.execute(
                "INSERT OR IGNORE INTO candidate_sources(candidate_id,source_id,source_url) VALUES(?,?,?)",
                (cid, source_id, f"https://example.com/{source_id}/{cid}"),
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',quality_score=?,"
                "provider='openlibrary',work_id=?,audit_version=?,audited_at='2026-06-01 00:00:00' "
                "WHERE candidate_id=?",
                (qscore, work_id, QUALITY_VERSION, cid),
            )
            return int(cid)

    # Work 1: two editions across Feed A (winner) and Feed B (duplicate loser).
    w1_a = _make_edition("River of Stars", "Guy Gavriel Kay", src_a, "/works/OLW1", 0.96, score=90.0)
    w1_b = _make_edition("River of Stars (Paperback)", "Guy Gavriel Kay", src_b, "/works/OLW1", 0.85, score=84.0)

    # Work 2: shortlisted work on Feed A and duplicate on Feed B -> undo save promotes winner.
    w2_a = _make_edition("Tigana", "Guy Gavriel Kay", src_a, "/works/OLW2", 0.90, score=88.0)
    w2_b = _make_edition("Tigana: Anniversary Edition", "Guy Gavriel Kay", src_b, "/works/OLW2", 0.95, score=92.0)

    # Work 3: passed work -> rejecting w3_a must keep w3_b hidden rather than resurfacing another edition.
    w3_a = _make_edition("The Lions of Al-Rassan", "Guy Gavriel Kay", src_a, "/works/OLW3", 0.94, score=89.0)
    w3_b = _make_edition("The Lions of Al-Rassan (UK)", "Guy Gavriel Kay", src_b, "/works/OLW3", 0.82, score=81.0)

    # Work 4: intrinsic catalog rejection (must stay excluded from full quality sweeps).
    intrinsic_rej = _make_edition("Study Guide: Summary & Analysis", "Notes Press", src_a, "", 0.0, score=0.0)
    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected' WHERE id=?", (intrinsic_rej,))
        con.execute(
            "UPDATE candidate_quality SET quality_status='rejected',flags_json='[\"study_guide\"]' WHERE candidate_id=?",
            (intrinsic_rej,),
        )
        _dedupe_and_hide(con)

    assert row("SELECT status FROM candidates WHERE id=?", (w1_a,))["status"] == "recommended"
    assert row("SELECT status FROM candidates WHERE id=?", (w1_b,))["status"] == "hidden"

    # Serving endpoints exclude 'hidden' across every status filter and overview payload.
    for status_filter in ("recommended", "saved", "imported", "all", "decisions", "rejected", "maybe_later"):
        returned_ids = {item["id"] for item in recommendation_list(status=status_filter, limit=None)}
        assert w1_b not in returned_ids, status_filter
    overview_ids = {item["id"] for item in overview_payload()["recommendations"]}
    assert w1_b not in overview_ids

    # Save w2_a -> w2_b becomes hidden with shortlisted_overlap; undo_feedback restores w2_b as winner!
    save_res = feedback(w2_a, FeedbackIn(action="save"))
    assert row("SELECT status FROM candidates WHERE id=?", (w2_a,))["status"] == "saved"
    assert row("SELECT status FROM candidates WHERE id=?", (w2_b,))["status"] == "hidden"
    assert json.loads(
        row("SELECT flags_json FROM candidate_quality WHERE candidate_id=?", (w2_b,))["flags_json"]
    ) == ["shortlisted_overlap"]

    undo_res = undo_feedback(w2_a, UndoFeedbackIn(decision_id=int(save_res["decision_id"])))
    # Between w2_a (0.90) and w2_b (0.95), w2_b wins and becomes recommended while w2_a hides as duplicate_identity.
    assert undo_res["status"] == "hidden"
    assert row("SELECT status FROM candidates WHERE id=?", (w2_b,))["status"] == "recommended"
    assert row("SELECT status FROM candidates WHERE id=?", (w2_a,))["status"] == "hidden"

    # Save winner w2_b, disable Feed B, then undo saving w2_b -> remaining enabled edition w2_a promotes to recommended!
    save_w2b = feedback(w2_b, FeedbackIn(action="save"))
    assert row("SELECT status FROM candidates WHERE id=?", (w2_a,))["status"] == "hidden"
    toggle_source(src_b)
    undo_feedback(w2_b, UndoFeedbackIn(decision_id=int(save_w2b["decision_id"])))
    assert row("SELECT status FROM candidates WHERE id=?", (w2_a,))["status"] == "recommended"
    toggle_source(src_b)

    # Explicit user pass (reject) on w3_a keeps w3_b hidden instead of resurfacing the rejected work.
    feedback(w3_a, FeedbackIn(action="reject"))
    assert row("SELECT status FROM candidates WHERE id=?", (w3_a,))["status"] == "rejected"
    assert row("SELECT quality_status FROM candidate_quality WHERE candidate_id=?", (w3_a,))["quality_status"] == "accepted"
    assert row("SELECT status FROM candidates WHERE id=?", (w3_b,))["status"] == "hidden"
    assert w3_b not in {item["id"] for item in recommendation_list(status="recommended", limit=None)}

    # Full quality audit sweeps skip both intrinsic catalog rejections (intrinsic_rej) AND user passes (w3_a),
    # while still selecting hidden editions on enabled sources (w1_b, w2_a, w3_b).
    full_sweep_ids = {int(item["id"]) for item in full_quality_audit_candidates(limit=50)}
    assert intrinsic_rej not in full_sweep_ids
    assert w3_a not in full_sweep_ids
    assert {w1_a, w1_b, w2_a, w2_b, w3_b} <= full_sweep_ids
    assert candidate_quality_audit_remaining(mode="full") == len(full_sweep_ids)

    # Undoing the user pass via bulk_undo_feedback restores w3_a to recommended.
    w3_decision_id = int(
        row("SELECT id FROM feedback WHERE candidate_id=? ORDER BY id DESC LIMIT 1", (w3_a,))["id"]
    )
    bulk_undo_feedback(
        BulkUndoFeedbackIn(decisions=[BulkUndoItemIn(id=w3_a, decision_id=w3_decision_id)])
    )
    assert row("SELECT status FROM candidates WHERE id=?", (w3_a,))["status"] == "recommended"
    assert row("SELECT status FROM candidates WHERE id=?", (w3_b,))["status"] == "hidden"

    # Disabling winning Feed A demotes w1_a and promotes Feed B's edition w1_b to 'recommended' (with w1_a hidden as duplicate loser).
    toggle_source(src_a)
    assert row("SELECT status FROM candidates WHERE id=?", (w1_a,))["status"] == "hidden"
    assert row("SELECT status FROM candidates WHERE id=?", (w1_b,))["status"] == "recommended"
    assert json.loads(
        row("SELECT flags_json FROM candidate_quality WHERE candidate_id=?", (w1_b,))["flags_json"]
    ) == []

    # Re-enabling Feed A and calling demote_orphaned_recommended_candidates after disabling Feed B
    # un-hides w1_a into 'new' because disabling Feed A cleared w1_a's score to 0.
    toggle_source(src_a)
    with transaction() as con:
        con.execute("UPDATE sources SET enabled=0 WHERE id=?", (src_b,))
        demote_orphaned_recommended_candidates(con, source_id=src_b)
    assert row("SELECT status FROM candidates WHERE id=?", (w1_b,))["status"] == "hidden"
    assert row("SELECT status FROM candidates WHERE id=?", (w1_a,))["status"] == "new"

    # Marking w1_a as read hides any duplicate edition on enabled sources as read_overlap.
    toggle_source(src_b)
    mark_recommendation_read(w1_a, MarkReadIn(rating=5.0))
    assert row("SELECT status FROM candidates WHERE id=?", (w1_a,))["status"] == "read"
    assert row("SELECT status FROM candidates WHERE id=?", (w1_b,))["status"] == "hidden"
    assert json.loads(
        row("SELECT flags_json FROM candidate_quality WHERE candidate_id=?", (w1_b,))["flags_json"]
    ) == ["read_overlap"]

    # maybe_later and bulk_feedback reject both keep duplicate editions hidden.
    feedback(w3_a, FeedbackIn(action="maybe_later", defer_until="2199-01-01"))
    assert row("SELECT status FROM candidates WHERE id=?", (w3_a,))["status"] == "maybe_later"
    assert row("SELECT status FROM candidates WHERE id=?", (w3_b,))["status"] == "hidden"
    bulk_feedback(BulkFeedbackIn(ids=[w3_a], action="reject"))
    assert row("SELECT status FROM candidates WHERE id=?", (w3_a,))["status"] == "rejected"
    assert row("SELECT status FROM candidates WHERE id=?", (w3_b,))["status"] == "hidden"


def test_isolated_overlap_migration_recovers_prior_overlap_rejections_without_exposing_malformed_or_user_passed_rows(
    tmp_path, monkeypatch
):
    from afterword_engine import database as db_module
    from afterword_engine.config import settings
    from afterword_engine.database import MIGRATIONS, connect, initialize
    from afterword_engine.decision_evidence import (
        build_decision_evidence,
        load_decision_evidence,
        verify_decision_evidence_replay,
    )
    from afterword_engine.database import (
        BOOK_QUOTES_MIGRATION_VERSION,
        BOOK_QUOTES_RESURFACE_MIGRATION_VERSION,
        BOOK_LOANS_MIGRATION_VERSION,
        AUDIO_MINUTES_MIGRATION_VERSION,
        CANDIDATES_NOTE_MIGRATION_VERSION,
        CONTENT_WARNINGS_MIGRATION_VERSION,
        CUSTOM_CSV_SHELF_SOURCE_MIGRATION_VERSION,
        DNF_REASON_MIGRATION_VERSION,
        CUSTOM_LISTS_MIGRATION_VERSION,
        FEEDBACK_PREVIOUS_SHORTLIST_POSITION_MIGRATION_VERSION,
        GOODREADS_RSS_STATE_REPAIR_MIGRATION_VERSION,
        HARDCOVER_FABLE_SHELF_SOURCES_MIGRATION_VERSION,
        LIBRARR_IMPORTS_METADATA_MIGRATION_VERSION,
        MOOD_PACE_MIGRATION_VERSION,
        NARRATOR_TRANSLATOR_MIGRATION_VERSION,
        OWNED_FORMAT_MIGRATION_VERSION,
        PAGE_COUNT_MIGRATION_VERSION,
        PERSONAL_TAGS_MIGRATION_VERSION,
        READ_COMPLETIONS_MIGRATION_VERSION,
        READING_CHALLENGES_MIGRATION_VERSION,
        READS_EXCLUDE_FROM_RECOMMENDATIONS_MIGRATION_VERSION,
        READS_REVIEW_MIGRATION_VERSION,
        RECOMMENDED_BY_MIGRATION_VERSION,
        SHELF_ACQUISITION_MIGRATION_VERSION,
        SHORTLIST_POSITION_MIGRATION_VERSION,
    )
    from afterword_engine.learning import create_recommendation_run
    from afterword_engine.overlap_migration import REVERSIBLE_OVERLAP_MIGRATION_VERSION

    assert REVERSIBLE_OVERLAP_MIGRATION_VERSION in dict(MIGRATIONS)
    assert MIGRATIONS[-1][0] >= GOODREADS_RSS_STATE_REPAIR_MIGRATION_VERSION
    assert [version for version, _ in MIGRATIONS] == list(range(1, len(MIGRATIONS) + 1))
    assert GOODREADS_RSS_STATE_REPAIR_MIGRATION_VERSION <= MIGRATIONS[-1][0]
    assert HARDCOVER_FABLE_SHELF_SOURCES_MIGRATION_VERSION <= MIGRATIONS[-1][0]
    assert LIBRARR_IMPORTS_METADATA_MIGRATION_VERSION <= MIGRATIONS[-1][0]
    assert READS_REVIEW_MIGRATION_VERSION <= MIGRATIONS[-1][0]
    assert CUSTOM_CSV_SHELF_SOURCE_MIGRATION_VERSION <= MIGRATIONS[-1][0]
    assert CANDIDATES_NOTE_MIGRATION_VERSION <= MIGRATIONS[-1][0]
    assert PAGE_COUNT_MIGRATION_VERSION <= MIGRATIONS[-1][0]
    assert READS_EXCLUDE_FROM_RECOMMENDATIONS_MIGRATION_VERSION <= MIGRATIONS[-1][0]
    assert PERSONAL_TAGS_MIGRATION_VERSION <= MIGRATIONS[-1][0]
    assert READ_COMPLETIONS_MIGRATION_VERSION <= MIGRATIONS[-1][0]
    assert SHORTLIST_POSITION_MIGRATION_VERSION <= MIGRATIONS[-1][0]
    assert FEEDBACK_PREVIOUS_SHORTLIST_POSITION_MIGRATION_VERSION <= MIGRATIONS[-1][0]
    assert OWNED_FORMAT_MIGRATION_VERSION <= MIGRATIONS[-1][0]
    assert BOOK_QUOTES_MIGRATION_VERSION < DNF_REASON_MIGRATION_VERSION < MIGRATIONS[-1][0]
    assert READING_CHALLENGES_MIGRATION_VERSION < MIGRATIONS[-1][0]
    assert CUSTOM_LISTS_MIGRATION_VERSION < MIGRATIONS[-1][0]
    assert BOOK_LOANS_MIGRATION_VERSION < MIGRATIONS[-1][0]
    assert CONTENT_WARNINGS_MIGRATION_VERSION < MIGRATIONS[-1][0]
    assert NARRATOR_TRANSLATOR_MIGRATION_VERSION < MIGRATIONS[-1][0]
    assert SHELF_ACQUISITION_MIGRATION_VERSION < MIGRATIONS[-1][0]
    assert AUDIO_MINUTES_MIGRATION_VERSION < RECOMMENDED_BY_MIGRATION_VERSION
    assert RECOMMENDED_BY_MIGRATION_VERSION < MOOD_PACE_MIGRATION_VERSION
    assert MOOD_PACE_MIGRATION_VERSION < BOOK_QUOTES_RESURFACE_MIGRATION_VERSION
    assert BOOK_QUOTES_RESURFACE_MIGRATION_VERSION < MIGRATIONS[-1][0]
    db_module._validate_migrations()

    for invalid_migrations in (
        [*MIGRATIONS[:-1], (408, "-- gap")],
        [*MIGRATIONS, (CANDIDATES_NOTE_MIGRATION_VERSION, "-- duplicate")],
        [MIGRATIONS[1], MIGRATIONS[0], *MIGRATIONS[2:]],
    ):
        monkeypatch.setattr(db_module, "MIGRATIONS", invalid_migrations)
        with pytest.raises(RuntimeError, match="MIGRATIONS must have unique sequential versions"):
            db_module._validate_migrations()
    monkeypatch.setattr(db_module, "MIGRATIONS", MIGRATIONS)

    monkeypatch.setattr(settings, "db", str(tmp_path / "overlap_migration.db"))
    monkeypatch.setattr(
        db_module,
        "MIGRATIONS",
        [entry for entry in MIGRATIONS if entry[0] < REVERSIBLE_OVERLAP_MIGRATION_VERSION],
    )
    initialize(seed_demo=False)

    with transaction() as con:
        src_id = con.execute(
            "INSERT INTO sources(name,url,kind,enabled) VALUES('Mig Feed','https://example.com/mig','rss',1) RETURNING id"
        ).fetchone()[0]
        con.execute(
            "INSERT INTO reads(title,author,rating,source) VALUES('Still Read Book','Author SR',5,'goodreads_csv')"
        )

        def _insert_legacy(
            title: str,
            author: str,
            *,
            status: str = "rejected",
            q_status: str = "rejected",
            q_score: float = 0.88,
            score: float = 0.0,
            flags: list[str],
            provider: str = "openlibrary",
            work_id: str = "",
            audited_at: str | None = "2026-04-01 00:00:00",
        ) -> int:
            cid = con.execute(
                "INSERT INTO candidates(title,author,description,source_id,status,score,normalized_key) "
                "VALUES(?,?,?,?,?,?,?) RETURNING id",
                (title, author, "Legacy synopsis.", src_id, status, score, f"{title.lower()}|{author.lower()}"),
            ).fetchone()[0]
            con.execute(
                "INSERT OR IGNORE INTO candidate_sources(candidate_id,source_id,source_url) VALUES(?,?,?)",
                (cid, src_id, f"https://example.com/mig/{cid}"),
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status=?,quality_score=?,flags_json=?,"
                "provider=?,work_id=?,audited_at=?,audit_version=? WHERE candidate_id=?",
                (q_status, q_score, json.dumps(flags), provider, work_id, audited_at, QUALITY_VERSION, cid),
            )
            return int(cid)

        recovered_demo_overlap = _insert_legacy(
            "Recovered Unread Overlap",
            "Author One",
            flags=["read_overlap"],
            work_id="/works/OLREC1",
        )
        recovered_scored_overlap = _insert_legacy(
            "Recovered Scored Overlap",
            "Author One Scored",
            score=87.5,
            flags=["read_overlap"],
            work_id="/works/OLREC1S",
        )
        still_read_overlap = _insert_legacy(
            "Still Read Book",
            "Author SR",
            flags=["read_overlap"],
            work_id="/works/OLREC2",
        )
        recovered_shortlist_overlap = _insert_legacy(
            "Former Shortlist Overlap",
            "Author Two",
            flags=["shortlisted_overlap", "catalog_primary_unavailable"],
            work_id="/works/OLREC3",
        )
        active_winner = _insert_legacy(
            "Shared Work Winner",
            "Author Three",
            status="recommended",
            q_status="accepted",
            q_score=0.95,
            flags=[],
            work_id="/works/OLSHARED",
        )
        dup_loser = _insert_legacy(
            "Shared Work Winner (Paperback)",
            "Author Three",
            q_score=0.80,
            flags=["duplicate_identity"],
            work_id="/works/OLSHARED",
        )
        unaudited_overlap = _insert_legacy(
            "Unaudited Read Overlap",
            "Author Four",
            q_score=0.0,
            flags=["read_overlap"],
            provider="",
            audited_at=None,
        )
        unmatched_overlap = _insert_legacy(
            "Unmatched Catalog Overlap",
            "Author Five",
            q_score=0.0,
            flags=["read_overlap", "unmatched_catalog"],
            provider="",
            audited_at="2026-04-01 00:00:00",
        )
        malformed_overlap = _insert_legacy(
            "Broken Entry",
            "Unknown author",
            q_score=0.0,
            flags=["missing_author", "read_overlap"],
            provider="",
        )
        pollution_overlap = _insert_legacy(
            "Workbook & Study Guide",
            "Notes Team",
            q_score=0.1,
            flags=["catalog_derivative_edition", "duplicate_identity"],
            provider="openlibrary",
        )
        hidden_intrinsic_rejected = _insert_legacy(
            "Hidden Rejected Catalog Row",
            "Author Hidden",
            status="hidden",
            q_status="rejected",
            q_score=0.0,
            flags=["catalog_unmatched"],
            provider="",
        )
        hidden_local_defect = _insert_legacy(
            "Summary of Piranesi: A Study Guide",
            "QuickNotes",
            status="hidden",
            q_status="pending",
            q_score=0.0,
            flags=[],
            provider="",
            audited_at=None,
        )
        user_rejected = _insert_legacy(
            "Explicit User Pass",
            "Author Six",
            flags=["duplicate_identity"],
            work_id="/works/OLUSERPASS",
        )
        fb_reject_id = con.execute(
            "INSERT INTO feedback(candidate_id,action) VALUES(?,'reject') RETURNING id",
            (user_rejected,),
        ).fetchone()[0]
        user_maybe_later = _insert_legacy(
            "Explicit Maybe Later",
            "Author Seven",
            status="maybe_later",
            flags=["shortlisted_overlap"],
            work_id="/works/OLMAYBE",
        )
        con.execute(
            "INSERT INTO feedback(candidate_id,action) VALUES(?,'maybe_later')",
            (user_maybe_later,),
        )
        active_cand_dict = dict(
            con.execute(
                "SELECT c.*, s.name AS source_name, s.weight AS source_weight, "
                "q.quality_score, q.quality_status, q.metadata_confidence "
                "FROM candidates c JOIN sources s ON s.id=c.source_id "
                "JOIN candidate_quality q ON q.candidate_id=c.id WHERE c.id=?",
                (active_winner,),
            ).fetchone()
        )
        active_cand_dict["genres"] = ["Fiction"]
        active_cand_dict["explanation"] = []
        active_cand_dict["catalog_confidence"] = 0.95
        evidence = build_decision_evidence(
            con,
            base_pool=[active_cand_dict],
            personalized_pool=[active_cand_dict],
            final_pool=[active_cand_dict],
            interaction_events=[],
            cached_vectors={},
            ranking_metadata={"mode": "baseline", "scope": "installation", "applied": False},
            discovery_slate_metadata={"policy_version": "discovery-slate-v1", "applied": False},
            request_context={"status": "recommended", "limit": 24, "offset": 0},
        )

    run_id = create_recommendation_run([active_cand_dict], decision_evidence=evidence)
    assert [
        item["version"] for item in rows("SELECT version FROM schema_migrations ORDER BY version")
    ] == list(range(1, REVERSIBLE_OVERLAP_MIGRATION_VERSION))

    # Upgrade from the preceding schema to the overlap migration twice to verify correctness and idempotency.
    monkeypatch.setattr(db_module, "MIGRATIONS", MIGRATIONS)
    initialize(seed_demo=False)
    initialize(seed_demo=False)

    applied_versions = [
        item["version"] for item in rows("SELECT version FROM schema_migrations ORDER BY version")
    ]
    assert applied_versions == list(range(1, len(MIGRATIONS) + 1))

    assert row("SELECT status FROM candidates WHERE id=?", (recovered_demo_overlap,))["status"] == "new"
    assert row(
        "SELECT quality_status, flags_json FROM candidate_quality WHERE candidate_id=?",
        (recovered_demo_overlap,),
    ) == {"quality_status": "accepted", "flags_json": "[]"}
    assert row("SELECT status FROM candidates WHERE id=?", (recovered_scored_overlap,))["status"] == "recommended"
    assert row(
        "SELECT quality_status, flags_json FROM candidate_quality WHERE candidate_id=?",
        (recovered_scored_overlap,),
    ) == {"quality_status": "accepted", "flags_json": "[]"}

    assert row("SELECT status FROM candidates WHERE id=?", (still_read_overlap,))["status"] == "hidden"
    assert row(
        "SELECT quality_status, flags_json FROM candidate_quality WHERE candidate_id=?",
        (still_read_overlap,),
    ) == {"quality_status": "accepted", "flags_json": '["read_overlap"]'}

    assert row("SELECT status FROM candidates WHERE id=?", (recovered_shortlist_overlap,))["status"] == "new"
    assert row(
        "SELECT quality_status, flags_json FROM candidate_quality WHERE candidate_id=?",
        (recovered_shortlist_overlap,),
    ) == {"quality_status": "accepted", "flags_json": '["catalog_primary_unavailable"]'}

    assert row("SELECT status FROM candidates WHERE id=?", (active_winner,))["status"] == "recommended"
    assert row("SELECT status FROM candidates WHERE id=?", (dup_loser,))["status"] == "hidden"
    assert row(
        "SELECT quality_status, flags_json FROM candidate_quality WHERE candidate_id=?",
        (dup_loser,),
    ) == {"quality_status": "accepted", "flags_json": '["duplicate_identity"]'}

    assert row("SELECT status FROM candidates WHERE id=?", (unaudited_overlap,))["status"] == "new"
    assert row(
        "SELECT quality_status, flags_json FROM candidate_quality WHERE candidate_id=?",
        (unaudited_overlap,),
    ) == {"quality_status": "pending", "flags_json": "[]"}

    assert row("SELECT status FROM candidates WHERE id=?", (unmatched_overlap,))["status"] == "new"
    assert row(
        "SELECT quality_status, flags_json FROM candidate_quality WHERE candidate_id=?",
        (unmatched_overlap,),
    ) == {"quality_status": "quarantine", "flags_json": '["unmatched_catalog"]'}

    for bad_id in (
        malformed_overlap,
        pollution_overlap,
        hidden_intrinsic_rejected,
        hidden_local_defect,
    ):
        assert row("SELECT status FROM candidates WHERE id=?", (bad_id,))["status"] == "rejected"
        assert row(
            "SELECT quality_status FROM candidate_quality WHERE candidate_id=?",
            (bad_id,),
        )["quality_status"] == "rejected"

    assert row("SELECT status FROM candidates WHERE id=?", (user_rejected,))["status"] == "rejected"
    assert row(
        "SELECT quality_status FROM candidate_quality WHERE candidate_id=?",
        (user_rejected,),
    )["quality_status"] == "accepted"
    assert row("SELECT id FROM feedback WHERE id=?", (fb_reject_id,)) is not None
    with connect() as con:
        loaded_ev = load_decision_evidence(con, run_id)
    assert loaded_ev is not None
    assert verify_decision_evidence_replay(loaded_ev)["matches_archived"] is True

    assert row("SELECT status FROM candidates WHERE id=?", (user_maybe_later,))["status"] == "maybe_later"
    assert row(
        "SELECT quality_status FROM candidate_quality WHERE candidate_id=?",
        (user_maybe_later,),
    )["quality_status"] == "accepted"


@respx.mock
def test_audit_resolves_isbn_backed_unknown_author_and_preserves_unescaped_xml_descriptions(
    database, monkeypatch
):
    import socket
    from afterword_engine.ingestion import scan_source

    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )
    with transaction() as con:
        con.execute("DELETE FROM reads")
        con.execute("UPDATE candidates SET status='rejected'")
        source_id = con.execute(
            "INSERT INTO sources(name,url,enabled,kind,lifecycle) VALUES(?,?,1,'web','permanent')",
            ("Bookstore RSS", "https://bookstore.example.test/rss.xml"),
        ).lastrowid

    rss_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/">
      <channel>
        <title>Bookstore Picks</title>
        <item>
          <title>Dune</title>
          <isbn>9780441172719</isbn>
          <description>&amp;lt;p&amp;gt;Paul Atreides arrives on desert planet Arrakis.&amp;lt;/p&amp;gt;</description>
          <category>Science Fiction</category>
          <enclosure url="https://bookstore.example.test/covers/dune.jpg" type="image/jpeg" />
          <link>https://bookstore.example.test/books/9780441172719</link>
        </item>
        <item>
          <title>Book Review: Piranesi by Susanna Clarke</title>
          <dc:creator>Staff Critic</dc:creator>
          <description>&amp;lt;p&amp;gt;A labyrinth of halls flooded by oceanic tides.&amp;lt;/p&amp;gt;</description>
          <category>Fantasy</category>
          <enclosure url="https://bookstore.example.test/covers/piranesi.jpg" type="image/jpeg" />
          <link>https://bookstore.example.test/reviews/piranesi</link>
        </item>
        <item>
          <title>Store Holiday Schedule</title>
          <description>Closed on Tuesday.</description>
          <link>https://bookstore.example.test/news/schedule</link>
        </item>
      </channel>
    </rss>"""

    respx.get("https://93.184.216.34/rss.xml").mock(
        return_value=httpx.Response(
            200, headers={"content-type": "application/rss+xml"}, text=rss_xml
        )
    )

    ol_calls: list[dict[str, str]] = []

    def ol_handler(request: httpx.Request) -> httpx.Response:
        params = dict(request.url.params)
        ol_calls.append(params)
        if params.get("isbn") == "9780441172719":
            return httpx.Response(
                200,
                json={
                    "docs": [
                        {
                            "key": "/works/OL893415W",
                            "title": "Dune",
                            "author_name": ["Frank Herbert"],
                            "isbn": ["9780441172719"],
                        }
                    ]
                },
            )
        if "Piranesi" in params.get("title", ""):
            return httpx.Response(
                200,
                json={
                    "docs": [
                        {
                            "key": "/works/OL20856847W",
                            "title": "Piranesi",
                            "author_name": ["Susanna Clarke"],
                            "isbn": ["9781635575637"],
                        }
                    ]
                },
            )
        return httpx.Response(200, json={"docs": []})

    respx.get(OPEN_LIBRARY_SEARCH).mock(side_effect=ol_handler)
    respx.get(GOOGLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"items": []}))
    respx.get(APPLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"results": []}))

    source_row = row("SELECT * FROM sources WHERE id=?", (source_id,))
    collected = asyncio.run(scan_source(source_row))
    assert collected == 3

    audit_summary = asyncio.run(audit_candidates(only_pending=True))
    assert audit_summary["accepted"] == 2
    assert audit_summary["rejected"] >= 1

    dune = row("SELECT * FROM candidates WHERE source_id=? AND title='Dune'", (source_id,))
    dune_q = row("SELECT * FROM candidate_quality WHERE candidate_id=?", (dune["id"],))
    dune_prov = row(
        "SELECT provider FROM metadata_field_provenance "
        "WHERE entity_type='candidate' AND entity_id=? AND field='description'",
        (dune["id"],),
    )
    assert dune["author"] == "Frank Herbert"
    assert "frank herbert" in dune["normalized_key"]
    assert dune["description"] == "Paul Atreides arrives on desert planet Arrakis."
    assert "<p>" not in dune["description"]
    assert dune_q["quality_status"] == "accepted"
    assert dune_prov["provider"] == "source"
    assert "unknown_author" not in json.loads(dune_q["flags_json"])

    piranesi = row("SELECT * FROM candidates WHERE source_id=? AND title='Piranesi'", (source_id,))
    piranesi_q = row("SELECT * FROM candidate_quality WHERE candidate_id=?", (piranesi["id"],))
    assert piranesi["author"] == "Susanna Clarke"
    assert piranesi["cover_url"] == "https://bookstore.example.test/covers/piranesi.jpg"
    assert json.loads(piranesi["genres"]) == ["Fantasy"]
    assert "<p>" not in piranesi["description"]
    assert piranesi_q["quality_status"] == "accepted"

    holiday = row(
        "SELECT * FROM candidates WHERE source_id=? AND title='Store Holiday Schedule'",
        (source_id,),
    )
    holiday_q = row("SELECT * FROM candidate_quality WHERE candidate_id=?", (holiday["id"],))
    assert holiday_q["quality_status"] == "rejected"
    assert "unknown_author" in json.loads(holiday_q["flags_json"])
    assert not any("Holiday" in call.get("title", "") for call in ol_calls)


def test_title_similarity_blocks_cross_volume_matches_and_preserves_same_volume_variants():
    from afterword_engine.quality import _title_similarity

    assert _title_similarity("Heartstopper: Volume 1", "Heartstopper: Volume 2") < 0.82
    assert _title_similarity("Heartstopper (Heartstopper, #2)", "Heartstopper") < 0.82
    assert _title_similarity("Heartstopper (Vol. 2)", "Heartstopper, Volume 1") < 0.82
    assert _title_similarity("Foundation: Book 2", "Foundation: Book 3") < 0.82
    assert _title_similarity("The Expanse: Books, Book 2 (Unabridged)", "The Expanse") < 0.82
    assert _title_similarity("Heartstopper (Heartstopper, #2)", "Heartstopper, Volume 2") >= 0.82
    assert _title_similarity("Caliban's War (The Expanse, #2)", "Caliban's War") >= 0.82


@pytest.mark.usefixtures("google_books_key")
def test_catalog_search_queries_preserve_volume_tokens_and_strip_format_noise():
    ol_queries: list[str] = []
    gb_queries: list[str] = []
    apple_queries: list[str] = []

    def ol_handler(request: httpx.Request) -> httpx.Response:
        ol_queries.append(request.url.params.get("title", ""))
        return httpx.Response(200, json={"docs": []})

    def gb_handler(request: httpx.Request) -> httpx.Response:
        gb_queries.append(request.url.params.get("q", ""))
        return httpx.Response(200, json={"items": []})

    def apple_handler(request: httpx.Request) -> httpx.Response:
        apple_queries.append(request.url.params.get("term", ""))
        return httpx.Response(200, json={"results": []})

    async def run():
        title = "Heartstopper (Heartstopper, #2) (Unabridged)"
        author = "Alice Oseman"
        async with httpx.AsyncClient(transport=httpx.MockTransport(ol_handler)) as client:
            await _open_library_match(title, author, client)
        async with httpx.AsyncClient(transport=httpx.MockTransport(gb_handler)) as client:
            await _google_books_match(title, author, client)
        async with httpx.AsyncClient(transport=httpx.MockTransport(apple_handler)) as client:
            await _apple_books_match(title, author, client)

    asyncio.run(run())
    assert ol_queries and "2" in ol_queries[0] and "Unabridged" not in ol_queries[0]
    assert gb_queries and "2" in gb_queries[0] and "Unabridged" not in gb_queries[0]
    assert apple_queries and "2" in apple_queries[0] and "Unabridged" not in apple_queries[0]


@respx.mock
def test_local_audit_rejects_bundles_and_derivatives_without_network_and_keeps_shortlist_visible(
    database,
):
    from afterword_engine.main import recommendation_list
    from afterword_engine.quality import local_flags

    cases = [
        ("A Court of Thorns and Roses Box Set", "Sarah J. Maas", "box_set"),
        ("The Poppy War Omnibus", "R. F. Kuang", "omnibus"),
        ("Summary of Atomic Habits", "QuickRead Press", "summary"),
        ("Fourth Wing: A Study Guide", "SuperSummary", "study_guide"),
        ("Atomic Habits Workbook", "Companion Press", "workbook"),
        ("The Unofficial Companion to Project Hail Mary", "Fan Guide", "unofficial_companion"),
    ]
    for title, author, expected_flag in cases:
        flags = local_flags({"title": title, "author": author})
        assert expected_flag in flags, f"Expected {expected_flag} in {flags} for {title}"

    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected'")
        con.execute(
            "UPDATE candidate_quality SET quality_status='rejected',audit_version=?",
            (QUALITY_VERSION,),
        )

    rec_ids = [add_candidate(title, author, status="recommended") for title, author, _ in cases]
    saved_bundle_id = add_candidate(
        "The Expanse Collector's Boxed Set", "James S. A. Corey", status="saved"
    )
    imported_guide_id = add_candidate(
        "Workbook for Deep Work", "Study Press", status="imported"
    )
    with transaction() as con:
        con.executemany(
            "UPDATE candidate_quality SET quality_status='pending',audit_version='candidate-quality-v1' "
            "WHERE candidate_id=?",
            [(cid,) for cid in [*rec_ids, saved_bundle_id, imported_guide_id]],
        )

    ol_route = respx.get(OPEN_LIBRARY_SEARCH).mock(
        return_value=httpx.Response(500, json={"error": "should not be called"})
    )
    gb_route = respx.get(GOOGLE_BOOKS_SEARCH).mock(
        return_value=httpx.Response(500, json={"error": "should not be called"})
    )
    apple_route = respx.get(APPLE_BOOKS_SEARCH).mock(
        return_value=httpx.Response(500, json={"error": "should not be called"})
    )

    result = asyncio.run(audit_candidates(only_pending=True, limit=50))
    assert result["audited"] == len(rec_ids) + 2
    assert result["rejected"] == len(rec_ids) + 2
    assert ol_route.call_count == 0
    assert gb_route.call_count == 0
    assert apple_route.call_count == 0

    for cid in rec_ids:
        cand = row("SELECT status FROM candidates WHERE id=?", (cid,))
        qual = row(
            "SELECT quality_status,quality_score FROM candidate_quality WHERE candidate_id=?",
            (cid,),
        )
        assert cand["status"] == "rejected"
        assert qual["quality_status"] == "rejected"
        assert qual["quality_score"] == 0.0

    assert recommendation_list(status="recommended", limit=None) == []
    shortlist_ids = {item["id"] for item in recommendation_list(status="saved", limit=None)}
    assert {saved_bundle_id, imported_guide_id} <= shortlist_ids


def test_quality_summary_reuses_single_connection_and_preserves_sweep_parity(
    database, monkeypatch
):
    from afterword_engine import quality as quality_module

    sweep_cutoff = "2026-06-01T00:00:00Z"
    pre_cutoff = "2026-05-01T00:00:00Z"
    post_cutoff = "2026-07-01T00:00:00Z"
    ancient_ts = "2025-01-01T00:00:00Z"

    with transaction() as con:
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM candidate_quality")
        con.execute("DELETE FROM metadata_field_provenance")
        con.execute("DELETE FROM jobs")
        source_id = con.execute(
            "SELECT id FROM sources WHERE url='builtin://upcoming'"
        ).fetchone()[0]

        def seed_row(
            key: str,
            *,
            c_status: str = "new",
            c_isbn13: str = "",
            q_status: str = "pending",
            audit_version: str = QUALITY_VERSION,
            flags_json: str = "[]",
            q_isbn13: str = "",
            isbn_verified: int = 0,
            provider: str = "",
            provider_id: str = "",
            work_id: str = "",
            metadata_provider: str = "",
            audited_at: str | None = None,
        ) -> int:
            cid = int(
                con.execute(
                    "INSERT INTO candidates(title,author,source_url,source_id,status,isbn13,normalized_key) "
                    "VALUES(?,?,?,?,?,?,?)",
                    (
                        f"Book {key}",
                        "Parity Author",
                        f"https://example.com/{key}",
                        source_id,
                        c_status,
                        c_isbn13,
                        f"parity-{key}",
                    ),
                ).lastrowid
            )
            con.execute(
                "UPDATE candidate_quality SET "
                "quality_status=?,audit_version=?,flags_json=?,isbn13=?,isbn_verified=?,"
                "provider=?,provider_id=?,work_id=?,metadata_provider=?,audited_at=?,updated_at=? "
                "WHERE candidate_id=?",
                (
                    q_status,
                    audit_version,
                    flags_json,
                    q_isbn13,
                    isbn_verified,
                    provider,
                    provider_id,
                    work_id,
                    metadata_provider,
                    audited_at,
                    audited_at or pre_cutoff,
                    cid,
                ),
            )
            return cid

        # >500 rows total so due paging spans multiple 250-row pages on one connection.
        for idx in range(290):
            seed_row(
                f"pending-pre-{idx}",
                q_status="pending",
                flags_json="" if idx % 2 == 0 else "[]",
                audited_at=None if idx % 3 else pre_cutoff,
            )
        for idx in range(30):
            seed_row(
                f"pending-post-{idx}",
                q_status="pending",
                flags_json="[]",
                audited_at=post_cutoff,
            )
        for idx in range(10):
            seed_row(
                f"legacy-pre-{idx}",
                q_status="accepted",
                audit_version="legacy-pending-audit-v1",
                provider="openlibrary",
                provider_id=f"/works/OLLEG{idx}",
                audited_at=pre_cutoff,
            )
        for idx in range(4):
            seed_row(
                f"legacy-post-{idx}",
                q_status="accepted",
                audit_version="legacy-pending-audit-v1",
                audited_at=post_cutoff,
            )

        # Curated rows must never count as due or full-sweep remaining.
        for idx in range(5):
            seed_row(
                f"curated-{idx}",
                q_status="accepted",
                audit_version="builtin-curated-v1",
                q_isbn13="9780307474278",
                provider="openlibrary",
                provider_id=f"/works/OLCUR{idx}",
                audited_at=pre_cutoff,
            )

        # Current accepted & rejected rows (not due).
        for idx in range(160):
            seed_row(
                f"accepted-cur-{idx}",
                q_status="accepted",
                audit_version=QUALITY_VERSION,
                q_isbn13="9780307474278" if idx % 2 == 0 else "",
                provider="openlibrary" if idx % 3 != 0 else "",
                provider_id=f"/works/OLCURACC{idx}" if idx % 3 != 0 else "",
                flags_json="[]",
                audited_at=pre_cutoff if idx < 110 else post_cutoff,
            )
        for idx in range(12):
            seed_row(
                f"rejected-{idx}",
                c_status="rejected",
                q_status="rejected",
                audit_version=QUALITY_VERSION,
                flags_json='["noise_title","unknown_author"]',
                audited_at=pre_cutoff,
            )
        seed_row(
            "malformed-flags",
            q_status="accepted",
            audit_version=QUALITY_VERSION,
            flags_json="{not-valid-json",
            provider="google_books",
            provider_id="gb-malformed",
            audited_at=pre_cutoff,
        )

        # Gated due categories (mix of pre-cutoff and post-cutoff).
        for idx in range(15):
            seed_row(
                f"prior-isbn-pre-{idx}",
                c_isbn13="9780307474278",
                q_status="accepted",
                audit_version="candidate-quality-v3",
                audited_at=pre_cutoff,
            )
        for idx in range(3):
            seed_row(
                f"prior-isbn-post-{idx}",
                c_isbn13="9780307474278",
                q_status="accepted",
                audit_version="candidate-quality-v3",
                audited_at=post_cutoff,
            )
        for idx in range(8):
            seed_row(
                f"prior-provider-{idx}",
                q_status="accepted",
                audit_version="candidate-quality-v4",
                provider="openlibrary",
                provider_id=f"/works/OLPV{idx}",
                audited_at=pre_cutoff,
            )
        prov_only_id = seed_row(
            "prior-provenance-only",
            q_status="accepted",
            audit_version="candidate-quality-v4",
            provider="",
            metadata_provider="",
            audited_at=pre_cutoff,
        )
        con.execute(
            "INSERT INTO metadata_field_provenance(entity_type,entity_id,field,provider,provider_id,source_payload) "
            "VALUES('candidate',?,'description','google_books','gb-prov','{}')",
            (prov_only_id,),
        )
        source_only_id = seed_row(
            "prior-source-only-not-due",
            q_status="accepted",
            audit_version="candidate-quality-v4",
            provider="",
            metadata_provider="",
            audited_at=pre_cutoff,
        )
        con.execute(
            "INSERT INTO metadata_field_provenance(entity_type,entity_id,field,provider,provider_id,source_payload) "
            "VALUES('candidate',?,'description','source','src-1','{}')",
            (source_only_id,),
        )
        seed_row(
            "apple-missing-work-due",
            q_status="accepted",
            audit_version=QUALITY_VERSION,
            provider="apple_books",
            provider_id="apple-track-1",
            work_id="",
            audited_at=ancient_ts,
        )
        seed_row(
            "expired-outage-due",
            q_status="quarantine",
            audit_version=QUALITY_VERSION,
            flags_json='["catalog_provider_unavailable"]',
            audited_at=ancient_ts,
        )
        seed_row(
            "expired-quarantine-due",
            q_status="quarantine",
            audit_version=QUALITY_VERSION,
            flags_json='["catalog_unmatched"]',
            audited_at=ancient_ts,
        )

    expected_due_breakdown = {
        "pending": 320,
        "legacy_pending": 14,
        "prior_version_isbn": 18,
        "prior_version_catalog": 9,
        "legacy_apple_work_id": 1,
        "outage_retry": 1,
        "quarantine_retry": 1,
    }
    expected_due_total = sum(expected_due_breakdown.values())
    # Post-cutoff due rows: 30 pending + 4 legacy_pending + 3 prior_version_isbn = 37.
    expected_incremental_cutoff_remaining = expected_due_total - 37
    expected_full_cutoff_remaining = int(
        row(
            "SELECT COUNT(*) AS count FROM candidates c "
            "LEFT JOIN sources s ON s.id=c.source_id "
            "LEFT JOIN candidate_quality q ON q.candidate_id=c.id "
            "WHERE c.status!='rejected' AND s.enabled=1 "
            "AND COALESCE(q.audit_version,'')!='builtin-curated-v1' "
            "AND (q.audited_at IS NULL OR julianday(q.audited_at)<julianday(?))",
            (sweep_cutoff,),
        )["count"]
    )
    expected_statuses = rows(
        "SELECT quality_status, COUNT(*) AS count FROM candidate_quality "
        "GROUP BY quality_status ORDER BY quality_status"
    )
    expected_identifiers = row(
        "SELECT COUNT(*) AS total, "
        "SUM(CASE WHEN isbn13!='' THEN 1 ELSE 0 END) AS with_isbn13, "
        "SUM(CASE WHEN provider!='' THEN 1 ELSE 0 END) AS with_catalog_match "
        "FROM candidate_quality"
    )
    expected_flags = {
        "noise_title": 12,
        "unknown_author": 12,
        "catalog_provider_unavailable": 1,
        "catalog_unmatched": 1,
    }

    connections = []
    original_connect = quality_module.connect
    parsed_flag_inputs: list[str] = []
    original_loads = quality_module.json.loads

    def tracking_connect():
        con = original_connect()
        connections.append(con)
        return con

    def tracking_loads(raw, *args, **kwargs):
        if isinstance(raw, str):
            parsed_flag_inputs.append(raw)
        return original_loads(raw, *args, **kwargs)

    monkeypatch.setattr(quality_module, "connect", tracking_connect)
    monkeypatch.setattr(quality_module.json, "loads", tracking_loads)

    idle_summary = quality_module.quality_summary()
    assert len(connections) == 1
    assert "" not in parsed_flag_inputs
    assert "[]" not in parsed_flag_inputs
    assert idle_summary["statuses"] == expected_statuses
    assert idle_summary["identifiers"] == expected_identifiers
    assert idle_summary["flags"] == expected_flags
    assert idle_summary["due"] == expected_due_total
    assert idle_summary["due_breakdown"] == expected_due_breakdown
    assert idle_summary["audit"]["mode"] == "incremental"
    assert idle_summary["audit"]["status"] == "idle"
    assert idle_summary["audit"]["remaining"] == expected_due_total

    # Active incremental sweep with started_at cutoff: single connection, unfiltered due, cutoff remaining.
    with transaction() as con:
        for key, value in (
            (quality_module.QUALITY_SWEEP_MODE_KEY, "incremental"),
            (quality_module.QUALITY_SWEEP_STARTED_AT_KEY, sweep_cutoff),
            (quality_module.QUALITY_SWEEP_ACTIVE_KEY, "1"),
            (quality_module.QUALITY_SWEEP_COMPLETED_AT_KEY, ""),
        ):
            con.execute(
                "INSERT OR REPLACE INTO settings(key,value,secret) VALUES(?,?,0)",
                (key, value),
            )
        con.execute(
            "INSERT INTO jobs(id,kind,status,progress) VALUES('inc-job-1','candidate_quality','running',0.4)"
        )

    connections.clear()
    inc_summary = quality_module.quality_summary()
    assert len(connections) == 1
    assert inc_summary["due"] == expected_due_total
    assert inc_summary["due_breakdown"] == expected_due_breakdown
    assert inc_summary["audit"]["mode"] == "incremental"
    assert inc_summary["audit"]["status"] == "running"
    assert inc_summary["audit"]["active"] is True
    assert inc_summary["audit"]["remaining"] == expected_incremental_cutoff_remaining

    # Active full sweep with started_at cutoff: single connection, unfiltered due, full cutoff remaining.
    with transaction() as con:
        con.execute(
            "INSERT OR REPLACE INTO settings(key,value,secret) VALUES(?,?,0)",
            (quality_module.QUALITY_SWEEP_MODE_KEY, "full"),
        )

    connections.clear()
    full_summary = quality_module.quality_summary()
    assert len(connections) == 1
    assert full_summary["due"] == expected_due_total
    assert full_summary["due_breakdown"] == expected_due_breakdown
    assert full_summary["audit"]["mode"] == "full"
    assert full_summary["audit"]["status"] == "running"
    assert full_summary["audit"]["active"] is True
    assert full_summary["audit"]["remaining"] == expected_full_cutoff_remaining


def test_quality_read_helpers_reuse_supplied_connection(database, monkeypatch):
    from afterword_engine import quality as quality_module

    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE url='builtin://upcoming'"
        ).fetchone()[0]
        for idx in range(260):
            cid = con.execute(
                "INSERT INTO candidates(title,author,source_url,source_id,isbn13,normalized_key) "
                "VALUES(?,?,?,?,?,?)",
                (
                    f"Shared Con {idx}",
                    "Helper Writer",
                    f"https://example.com/shared-{idx}",
                    source_id,
                    "9780307474278" if idx < 10 else "",
                    f"shared-con-{idx}",
                ),
            ).lastrowid
            if idx < 10:
                con.execute(
                    "UPDATE candidate_quality SET quality_status='accepted',audit_version='candidate-quality-v3' "
                    "WHERE candidate_id=?",
                    (cid,),
                )
            else:
                con.execute(
                    "UPDATE candidate_quality SET quality_status='pending',audit_version=? "
                    "WHERE candidate_id=?",
                    (QUALITY_VERSION, cid),
                )

    connections = []
    original_connect = quality_module.connect

    def tracking_connect():
        con = original_connect()
        connections.append(con)
        return con

    monkeypatch.setattr(quality_module, "connect", tracking_connect)

    with quality_module.connect() as shared_con:
        due_total, due_breakdown = quality_module._due_candidate_quality_breakdown(
            con=shared_con
        )
        counted = quality_module.count_candidate_quality_audit_candidates(
            con=shared_con
        )
        selected = quality_module.candidate_quality_audit_candidates(
            limit=25, con=shared_con
        )
        full_selected = quality_module.full_quality_audit_candidates(
            limit=25, con=shared_con
        )
        rem_inc = quality_module.candidate_quality_audit_remaining(
            mode="incremental", con=shared_con
        )
        rem_full = quality_module.candidate_quality_audit_remaining(
            mode="full", con=shared_con
        )
        sweep = quality_module.get_candidate_quality_sweep_status(con=shared_con)
        summary = quality_module.quality_summary(con=shared_con)

    assert len(connections) == 1
    assert due_total >= 260
    assert counted == due_total
    assert rem_inc == due_total
    assert rem_full >= due_total
    assert len(selected) == 25
    assert len(full_selected) == 25
    assert sweep["remaining"] == due_total
    assert summary["due"] == due_total
    assert summary["due_breakdown"] == due_breakdown

    # Standalone calls with con=None each open only one connection across multi-page scans.
    connections.clear()
    assert quality_module.count_candidate_quality_audit_candidates() == due_total
    assert len(connections) == 1

    connections.clear()
    assert len(quality_module.candidate_quality_audit_candidates(limit=50)) == 50
    assert len(connections) == 1

    connections.clear()
    assert quality_module.get_candidate_quality_sweep_status()["remaining"] == due_total
    assert len(connections) == 1

def test_restoring_hidden_candidates_leaves_intrinsically_rejected_items_rejected(
    tmp_path, monkeypatch
):
    from afterword_engine import profiles
    from afterword_engine.config import settings
    from afterword_engine.database import initialize, purge_demo_reads
    from afterword_engine.main import (
        BulkUndoFeedbackIn,
        BulkUndoItemIn,
        FeedbackIn,
        UndoFeedbackIn,
        bulk_undo_feedback,
        feedback,
        recommendation_list,
        undo_feedback,
    )
    from afterword_engine.quality import reconcile_hidden_candidates

    monkeypatch.setattr(settings, "db", str(tmp_path / "intrinsic_hidden_restore.db"))
    initialize(seed_demo=True)
    profiles.initialize_auth()

    with transaction() as con:
        src_id = con.execute(
            "INSERT INTO sources(name,url,kind,enabled) VALUES('Restore Guard Feed','https://example.com/rg','rss',1) RETURNING id"
        ).fetchone()[0]

        def _make_row(
            title: str,
            author: str,
            *,
            status: str = "hidden",
            q_status: str = "rejected",
            score: float = 0.0,
            flags: list[str] | None = None,
            isbn13: str = "",
            work_id: str = "",
        ) -> int:
            cid = con.execute(
                "INSERT INTO candidates(title,author,description,source_id,status,score,isbn13,normalized_key) "
                "VALUES(?,?,?,?,?,?,?,?) RETURNING id",
                (
                    title,
                    author,
                    "Candidate synopsis.",
                    src_id,
                    status,
                    score,
                    isbn13,
                    f"{title.lower()}|{author.lower()}|{status}",
                ),
            ).fetchone()[0]
            con.execute(
                "INSERT OR IGNORE INTO candidate_sources(candidate_id,source_id,source_url) VALUES(?,?,?)",
                (cid, src_id, f"https://example.com/rg/{cid}"),
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status=?,quality_score=?,flags_json=?,"
                "provider=?,work_id=?,audit_version=? WHERE candidate_id=?",
                (
                    q_status,
                    0.91 if q_status == "accepted" else 0.0,
                    json.dumps(flags or []),
                    "openlibrary" if q_status == "accepted" else "",
                    work_id,
                    QUALITY_VERSION,
                    cid,
                ),
            )
            return int(cid)

        # 1. Hidden rows whose overlap disappeared: quality_status='rejected' and local-defect rows must become 'rejected',
        #    while an ISBN-backed unknown-author pending row still restores to 'new' for catalog resolution.
        hidden_q_rejected = _make_row(
            "Rejected Pollution Candidate",
            "Author A",
            status="hidden",
            q_status="rejected",
            flags=["catalog_derivative_edition", "shortlisted_overlap"],
        )
        hidden_local_box = _make_row(
            "Mistborn Trilogy Box Set",
            "Brandon Sanderson",
            status="hidden",
            q_status="pending",
            flags=["shortlisted_overlap"],
        )
        hidden_unknown_no_isbn = _make_row(
            "Orphan Scrape Entry",
            "Unknown author",
            status="hidden",
            q_status="pending",
            flags=["duplicate_identity"],
        )
        hidden_isbn_unknown_author = _make_row(
            "ISBN Backed Unknown Author",
            "Unknown author",
            status="hidden",
            q_status="pending",
            flags=["shortlisted_overlap"],
            isbn13="9780441172719",
        )

        # 2. Demo-read overlap rows: purging demo reads must leave intrinsically rejected rows in 'rejected'
        #    while promoting valid accepted demo overlaps to 'recommended'.
        demo_rejected_overlap = _make_row(
            "Piranesi",
            "Susanna Clarke",
            status="hidden",
            q_status="rejected",
            flags=["catalog_foreign_language", "read_overlap"],
        )
        demo_local_study_guide = _make_row(
            "Sea of Tranquility: A Study Guide",
            "Emily St. John Mandel",
            status="read",
            q_status="pending",
            flags=[],
        )
        con.execute(
            "INSERT INTO reads(title,author,rating,source) VALUES('Sea of Tranquility: A Study Guide','Emily St. John Mandel',4,'demo')"
        )
        demo_valid_overlap = _make_row(
            "The Fifth Season",
            "N. K. Jemisin",
            status="hidden",
            q_status="accepted",
            score=0.0,
            flags=["read_overlap"],
            work_id="/works/OL17363125W",
        )
        con.execute(
            "INSERT INTO reads(title,author,rating,source) VALUES('Dune','Frank Herbert',5,'demo')"
        )
        demo_scored_overlap = _make_row(
            "Dune",
            "Frank Herbert",
            status="hidden",
            q_status="accepted",
            score=89.0,
            flags=["read_overlap"],
            work_id="/works/OL893415W",
        )

        reconcile_hidden_candidates(con)

    for bad_cid in (hidden_q_rejected, hidden_local_box, hidden_unknown_no_isbn):
        assert row("SELECT status FROM candidates WHERE id=?", (bad_cid,))["status"] == "rejected"
        assert row(
            "SELECT quality_status FROM candidate_quality WHERE candidate_id=?",
            (bad_cid,),
        )["quality_status"] == "rejected"
    assert row("SELECT status FROM candidates WHERE id=?", (hidden_isbn_unknown_author,))["status"] == "new"

    with transaction() as con:
        purge_demo_reads(con)

    assert row("SELECT status FROM candidates WHERE id=?", (demo_rejected_overlap,))["status"] == "rejected"
    assert row(
        "SELECT quality_status FROM candidate_quality WHERE candidate_id=?",
        (demo_rejected_overlap,),
    )["quality_status"] == "rejected"
    assert row("SELECT status FROM candidates WHERE id=?", (demo_local_study_guide,))["status"] == "rejected"
    assert row(
        "SELECT quality_status FROM candidate_quality WHERE candidate_id=?",
        (demo_local_study_guide,),
    )["quality_status"] == "rejected"
    assert row("SELECT status FROM candidates WHERE id=?", (demo_valid_overlap,))["status"] == "new"
    assert row("SELECT status FROM candidates WHERE id=?", (demo_scored_overlap,))["status"] == "recommended"

    # 3. Undo & bulk-undo of feedback whose previous_status was 'hidden' (or 'recommended') on an intrinsically rejected item
    #    must leave status='rejected' and never expose it in Discover.
    with transaction() as con:
        undo_hidden_rej = con.execute(
            "INSERT INTO candidates(title,author,description,source_id,status,normalized_key) "
            "VALUES('Hidden Before Save','Author U','Desc',?,'hidden','hidden-before-save') RETURNING id",
            (src_id,),
        ).fetchone()[0]
        con.execute(
            "UPDATE candidate_quality SET quality_status='rejected',flags_json='[\"study_guide\"]' WHERE candidate_id=?",
            (undo_hidden_rej,),
        )
        undo_bulk_rej = con.execute(
            "INSERT INTO candidates(title,author,description,source_id,status,normalized_key) "
            "VALUES('Hidden Before Maybe','Author B','Desc',?,'hidden','hidden-before-maybe') RETURNING id",
            (src_id,),
        ).fetchone()[0]
        con.execute(
            "UPDATE candidate_quality SET quality_status='pending',flags_json='[]' WHERE candidate_id=?",
            (undo_bulk_rej,),
        )
        con.execute(
            "UPDATE candidates SET title='Atomic Habits Workbook' WHERE id=?",
            (undo_bulk_rej,),
        )

    save_dec = feedback(int(undo_hidden_rej), FeedbackIn(action="save"))
    undone_single = undo_feedback(
        int(undo_hidden_rej), UndoFeedbackIn(decision_id=int(save_dec["decision_id"]))
    )
    assert undone_single["status"] == "rejected"
    assert row("SELECT status FROM candidates WHERE id=?", (undo_hidden_rej,))["status"] == "rejected"

    maybe_dec = feedback(int(undo_bulk_rej), FeedbackIn(action="maybe_later", defer_until="2199-01-01"))
    undone_bulk = bulk_undo_feedback(
        BulkUndoFeedbackIn(
            decisions=[
                BulkUndoItemIn(
                    id=int(undo_bulk_rej), decision_id=int(maybe_dec["decision_id"])
                )
            ]
        )
    )
    assert undone_bulk["items"][0]["status"] == "rejected"
    assert row("SELECT status FROM candidates WHERE id=?", (undo_bulk_rej,))["status"] == "rejected"
    assert row(
        "SELECT quality_status FROM candidate_quality WHERE candidate_id=?",
        (undo_bulk_rej,),
    )["quality_status"] == "rejected"

    # 4. Clearing currently-reading / did-not-finish shelves via purge_deleted_shelf_evidence
    #    must keep active did-not-finish rows hidden and leave intrinsically rejected hidden rows in 'rejected'.
    from afterword_engine.ingestion import purge_deleted_shelf_evidence

    with transaction() as con:
        dnf_active_cid = con.execute(
            "INSERT INTO candidates(title,author,description,source_id,status,normalized_key) "
            "VALUES('Active DNF Book','Author DNF','Desc',?,'hidden','active-dnf-book') RETURNING id",
            (src_id,),
        ).fetchone()[0]
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.90,audit_version=? WHERE candidate_id=?",
            (QUALITY_VERSION, dnf_active_cid),
        )
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf,source,title,author) "
            "VALUES('did-not-finish','storygraph_csv','Active DNF Book','Author DNF')"
        )
        shelf_cleared_rej_cid = con.execute(
            "INSERT INTO candidates(title,author,description,source_id,status,normalized_key) "
            "VALUES('Fourth Wing Omnibus','Rebecca Yarros','Desc',?,'hidden','fourth-wing-omnibus') RETURNING id",
            (src_id,),
        ).fetchone()[0]
        con.execute(
            "UPDATE candidate_quality SET quality_status='pending',flags_json='[]' WHERE candidate_id=?",
            (shelf_cleared_rej_cid,),
        )
        reconcile_hidden_candidates(con)
        assert (
            con.execute("SELECT status FROM candidates WHERE id=?", (dnf_active_cid,)).fetchone()[0]
            == "hidden"
        )
        purge_deleted_shelf_evidence(
            con,
            [
                {
                    "shelf": "currently-reading",
                    "source": "goodreads_csv",
                    "title": "Fourth Wing Omnibus",
                    "author": "Rebecca Yarros",
                    "additional_authors": "",
                    "isbn": None,
                    "openlibrary_work_id": None,
                }
            ],
        )

    assert row("SELECT status FROM candidates WHERE id=?", (shelf_cleared_rej_cid,))["status"] == "rejected"
    assert (
        row(
            "SELECT quality_status FROM candidate_quality WHERE candidate_id=?",
            (shelf_cleared_rej_cid,),
        )["quality_status"]
        == "rejected"
    )

    discover_ids = {item["id"] for item in recommendation_list(status="recommended", limit=None)}
    assert discover_ids.isdisjoint(
        {
            hidden_q_rejected,
            hidden_local_box,
            hidden_unknown_no_isbn,
            demo_rejected_overlap,
            demo_local_study_guide,
            int(undo_hidden_rej),
            int(undo_bulk_rej),
            int(dnf_active_cid),
            int(shelf_cleared_rej_cid),
        }
    )


def test_dedupe_and_serving_coordinate_two_tier_asymmetric_identity_and_eligible_decisions(
    database,
):
    from afterword_engine import profiles
    from afterword_engine.main import FeedbackIn, feedback, recommendation_list
    from afterword_engine.quality import _dedupe_and_hide, reconcile_hidden_candidates

    profiles.initialize_auth()

    with transaction() as con:
        con.execute("DELETE FROM reads")
        con.execute("UPDATE candidates SET status='rejected'")
        con.execute("UPDATE candidate_quality SET quality_status='rejected'")
        src_id = con.execute(
            "INSERT INTO sources(name,url,kind,enabled) VALUES('Series Feed','https://example.com/series','rss',1) RETURNING id"
        ).fetchone()[0]

        def _make_book(
            title: str,
            author: str,
            *,
            status: str = "recommended",
            q_status: str = "accepted",
            q_score: float = 0.92,
            work_id: str = "",
            flags: list[str] | None = None,
        ) -> int:
            cid = con.execute(
                "INSERT INTO candidates(title,author,description,source_id,status,score,normalized_key) "
                "VALUES(?,?,?,?,?,85.0,?) RETURNING id",
                (title, author, "Verified synopsis.", src_id, status, f"{title.lower()}|{author.lower()}|{q_status}"),
            ).fetchone()[0]
            con.execute(
                "INSERT OR IGNORE INTO candidate_sources(candidate_id,source_id,source_url) VALUES(?,?,?)",
                (cid, src_id, f"https://example.com/series/{cid}"),
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status=?,quality_score=?,flags_json=?,"
                "provider=?,work_id=?,audit_version=? WHERE candidate_id=?",
                (
                    q_status,
                    q_score,
                    json.dumps(flags or []),
                    "openlibrary" if work_id else "",
                    work_id,
                    QUALITY_VERSION,
                    cid,
                ),
            )
            return int(cid)

        # Subtitled series volumes share article-led prefix ("the dark tower") — must NEVER collide!
        dt_vol1 = _make_book(
            "The Dark Tower: The Gunslinger",
            "Stephen King",
            status="saved",
            work_id="/works/OLDT1",
        )
        dt_vol2 = _make_book(
            "The Dark Tower: The Drawing of the Three",
            "Stephen King",
            status="recommended",
            work_id="/works/OLDT2",
        )
        dt_vol3 = _make_book(
            "The Dark Tower: The Waste Lands",
            "Stephen King",
            status="recommended",
            work_id="/works/OLDT3",
        )

        # Bare title vs subtitled edition of the SAME work MUST still deduplicate!
        dispossessed_bare = _make_book(
            "The Dispossessed",
            "Ursula K. Le Guin",
            q_score=0.95,
            work_id="",
        )
        dispossessed_sub = _make_book(
            "The Dispossessed: An Ambiguous Utopia",
            "Ursula K. Le Guin",
            q_score=0.86,
            work_id="",
        )

        # Unaccepted (quarantine) candidate carrying a bogus work_id must NOT collide with accepted work!
        quarantined_bogus = _make_book(
            "Unrelated Mystery Draft",
            "Someone Else",
            status="saved",
            q_status="quarantine",
            q_score=0.2,
            work_id="/works/OLVALID99",
            flags=["catalog_match_ambiguous"],
        )
        accepted_target = _make_book(
            "True Work Ninety-Nine",
            "Real Author",
            status="recommended",
            q_status="accepted",
            q_score=0.94,
            work_id="/works/OLVALID99",
        )

        # Passing on a foreign-language or derivative edition must NOT suppress a valid English edition!
        spanish_dune = _make_book(
            "Dune (Spanish Edition)",
            "Frank Herbert",
            status="recommended",
            q_status="accepted",
            work_id="/works/OLDUNE",
        )
        english_dune = _make_book(
            "Dune",
            "Frank Herbert",
            status="recommended",
            q_status="accepted",
            q_score=0.96,
            work_id="/works/OLDUNE",
        )

        _dedupe_and_hide(con)

    # Series sequels stay recommended and visible in Discover despite saved vol 1 and active vol 2.
    assert row("SELECT status FROM candidates WHERE id=?", (dt_vol1,))["status"] == "saved"
    assert row("SELECT status FROM candidates WHERE id=?", (dt_vol2,))["status"] == "recommended"
    assert row("SELECT status FROM candidates WHERE id=?", (dt_vol3,))["status"] == "recommended"

    # Bare + subtitled editions of same work deduplicate cleanly.
    assert row("SELECT status FROM candidates WHERE id=?", (dispossessed_bare,))["status"] == "recommended"
    assert row("SELECT status FROM candidates WHERE id=?", (dispossessed_sub,))["status"] == "hidden"

    # Quarantined work_id did NOT suppress accepted_target.
    assert row("SELECT status FROM candidates WHERE id=?", (quarantined_bogus,))["status"] == "saved"
    assert row("SELECT status FROM candidates WHERE id=?", (accepted_target,))["status"] == "recommended"

    # Rejecting Spanish Dune does NOT suppress English Dune; rejecting dt_vol2 does NOT suppress dt_vol3!
    feedback(spanish_dune, FeedbackIn(action="reject"))
    assert row("SELECT status FROM candidates WHERE id=?", (english_dune,))["status"] == "recommended"

    feedback(dt_vol2, FeedbackIn(action="reject"))
    assert row("SELECT status FROM candidates WHERE id=?", (dt_vol3,))["status"] == "recommended"

    # Rejecting valid English Dune suppresses an alternate edition in Discover (and keeps hidden editions hidden),
    # while explicit restore lifts suppression.
    with transaction() as con:
        dune_deluxe = con.execute(
            "INSERT INTO candidates(title,author,description,source_id,status,score,normalized_key) "
            "VALUES('Dune: Deluxe Edition','Frank Herbert','Deluxe synopsis.',?,'recommended',80.0,'dune-deluxe') RETURNING id",
            (src_id,),
        ).fetchone()[0]
        con.execute(
            "INSERT OR IGNORE INTO candidate_sources(candidate_id,source_id,source_url) VALUES(?,?,?)",
            (dune_deluxe, src_id, f"https://example.com/series/{dune_deluxe}"),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.89,"
            "provider='openlibrary',work_id='/works/OLDUNE',audit_version=? WHERE candidate_id=?",
            (QUALITY_VERSION, dune_deluxe),
        )
    feedback(english_dune, FeedbackIn(action="reject"))
    assert int(dune_deluxe) not in {
        item["id"] for item in recommendation_list(status="recommended", limit=None)
    }

    feedback(int(dune_deluxe), FeedbackIn(action="restore"))
    with transaction() as con:
        reconcile_hidden_candidates(con)
    assert row("SELECT status FROM candidates WHERE id=?", (dune_deluxe,))["status"] == "recommended"

    visible_ids = {item["id"] for item in recommendation_list(status="recommended", limit=None)}
    assert {dt_vol3, dispossessed_bare, accepted_target, int(dune_deluxe)} <= visible_ids

    # Coordinate AsymmetricIdentityLookup.matches candidate_keys with #375/#392 WorkIdentityKeys objects.
    from types import SimpleNamespace
    from afterword_engine.identity import AsymmetricIdentityLookup, book_row_exact_and_prefix_match_keys

    lookup = AsymmetricIdentityLookup.from_rows(
        [{"title": "The Dispossessed", "author": "Ursula K. Le Guin"}]
    )
    sub_exact, sub_prefix = book_row_exact_and_prefix_match_keys(
        {"title": "The Dispossessed: An Ambiguous Utopia", "author": "Ursula K. Le Guin"}
    )
    assert lookup.matches(
        None,
        candidate_keys=SimpleNamespace(exact_keys=sub_exact, prefix_keys=sub_prefix),
    )

    # Hidden candidate whose candidate_quality row was deleted still stays rejected when intrinsically defective.
    with transaction() as con:
        missing_q_cid = con.execute(
            "INSERT INTO candidates(title,author,description,source_id,status,normalized_key) "
            "VALUES('The Expanse 3-Book Boxed Set','James S. A. Corey','Desc',?,'hidden','missing-q-boxset') RETURNING id",
            (src_id,),
        ).fetchone()[0]
        con.execute("DELETE FROM candidate_quality WHERE candidate_id=?", (missing_q_cid,))
        reconcile_hidden_candidates(con)

    assert row("SELECT status FROM candidates WHERE id=?", (missing_q_cid,))["status"] == "rejected"
    assert (
        row(
            "SELECT quality_status FROM candidate_quality WHERE candidate_id=?",
            (missing_q_cid,),
        )["quality_status"]
        == "rejected"
    )


def test_quality_similarity_accepts_accented_and_stroked_latin_while_preserving_script_guards():
    from afterword_engine.quality import (
        _author_has_homonym_conflict,
        _author_similarity,
        _is_accepted_match,
        _non_latin_scripts,
        _single_author_matches,
        _title_similarity,
        catalog_title_allowed,
    )

    author_pairs = [
        ("Stanisław Lem", "Stanislaw Lem"),
        ("Karel Čapek", "Karel Capek"),
        ("K. Čapek", "Karel Capek"),
        ("José Saramago", "Jose Saramago"),
        ("Karl Ove Knausgård", "Karl Ove Knausgard"),
        ("Jo Nesbø", "Jo Nesbo"),
        ("Sjón", "Sjon"),
        ("Þórbergur Þórðarson", "Thorbergur Thordarson"),
        ("Ngũgĩ wa Thiong'o", "Ngugi wa Thiong'o"),
    ]
    for accented_author, ascii_author in author_pairs:
        assert _single_author_matches(accented_author, ascii_author), (
            accented_author,
            ascii_author,
        )
        score_fwd = _author_similarity(accented_author, ascii_author)
        score_rev = _author_similarity(ascii_author, accented_author)
        assert score_fwd >= 0.85, (accented_author, ascii_author, score_fwd)
        assert score_rev >= 0.85, (ascii_author, accented_author, score_rev)

        title_score = _title_similarity("Les Misérables", "Les Miserables")
        assert title_score == 1.0
        candidate_match = {
            "quality_score": round(0.55 * title_score + 0.45 * score_fwd, 4),
            "title_match": title_score,
            "author_match": score_fwd,
        }
        assert _is_accepted_match(candidate_match) is True

    # Homonym conflict detection still blocks distinct given names on folded surnames.
    assert _author_similarity("Josef Čapek", "Karel Capek") == 0.55
    assert _author_has_homonym_conflict("Josef Čapek", "Karel Capek") is True

    # Non-Latin script guards remain intact.
    assert _non_latin_scripts("Stanisław Lem — Les Misérables") == set()
    assert _non_latin_scripts("Война и мир") == {"cyrillic"}
    assert _non_latin_scripts("Ὀδύσσεια") == {"greek"}
    assert _non_latin_scripts("バトル・ロワイアル") == {"cjk"}
    assert _non_latin_scripts("채식주의자") == {"hangul"}
    assert catalog_title_allowed("Solaris", "Солярис") is False
    assert _title_similarity("Solaris", "Солярис") == 0.0
@respx.mock
def test_contradicted_candidate_isbn_clears_verified_flag_preserves_other_work_and_isolates_decisions(database):
    from afterword_engine.main import FeedbackIn, feedback, recommendation_list
    from afterword_engine.quality import (
        _DISQUALIFYING_DECISION_FLAGS,
        _dedupe_and_hide,
        _projected_verified_identity_row,
        candidate_quality_audit_candidates,
        is_eligible_decision_row,
    )

    assert {"corrupt_isbn", "identifier_mismatch"} <= _DISQUALIFYING_DECISION_FLAGS

    stolen_isbn = "9780441172719"  # Dune's ISBN erroneously attached to Left Hand of Darkness
    real_left_hand_isbn = "9780441478125"

    with transaction() as con:
        con.execute("UPDATE sources SET enabled=1 WHERE url='builtin://upcoming'")

    poisoned_cid = add_candidate(
        "The Left Hand of Darkness",
        "Ursula K. Le Guin",
        isbn13=stolen_isbn,
    )
    dune_cid = add_candidate(
        "Dune",
        "Frank Herbert",
        isbn13=stolen_isbn,
    )
    v6_verified_cid = add_candidate(
        "Legacy V6 Verified Row",
        "A Writer",
        isbn13="9780307474278",
    )
    v6_unverified_cid = add_candidate(
        "Legacy V6 Unverified Row",
        "A Writer",
    )
    with transaction() as con:
        con.execute(
            "UPDATE candidate_quality SET quality_status='pending',audit_version=? WHERE candidate_id IN (?,?)",
            (QUALITY_VERSION, poisoned_cid, dune_cid),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',audit_version='candidate-quality-v6',"
            "provider='openlibrary',provider_id='/works/OLV6VERW',work_id='/works/OLV6VERW',"
            "isbn13='9780307474278',isbn_verified=1 WHERE candidate_id=?",
            (v6_verified_cid,),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',audit_version='candidate-quality-v6',"
            "provider='openlibrary',provider_id='/works/OLV6UNVERW',work_id='/works/OLV6UNVERW',"
            "isbn_verified=0 WHERE candidate_id=?",
            (v6_unverified_cid,),
        )

    due_ids = {int(item["id"]) for item in candidate_quality_audit_candidates(limit=50)}
    assert v6_verified_cid in due_ids
    assert v6_unverified_cid not in due_ids

    def ol_handler(request):
        isbn = request.url.params.get("isbn", "")
        title = request.url.params.get("title", "")
        if isbn == stolen_isbn:
            return httpx.Response(
                200,
                json={
                    "docs": [
                        {
                            "key": "/works/OLDUNE1W",
                            "title": "Dune",
                            "author_name": ["Frank Herbert"],
                            "isbn": [stolen_isbn],
                        }
                    ]
                },
            )
        if "Left Hand" in title:
            return httpx.Response(
                200,
                json={
                    "docs": [
                        {
                            "key": "/works/OLLHOD1W",
                            "title": "The Left Hand of Darkness",
                            "author_name": ["Ursula K. Le Guin"],
                            "isbn": [real_left_hand_isbn],
                        }
                    ]
                },
            )
        return httpx.Response(200, json={"docs": []})

    respx.get(OPEN_LIBRARY_SEARCH).mock(side_effect=ol_handler)
    respx.get(GOOGLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"items": []}))

    asyncio.run(audit_candidates(only_pending=True))

    poisoned_q = row("SELECT * FROM candidate_quality WHERE candidate_id=?", (poisoned_cid,))
    dune_q = row("SELECT * FROM candidate_quality WHERE candidate_id=?", (dune_cid,))
    assert poisoned_q["quality_status"] == "accepted"
    assert poisoned_q["isbn_verified"] == 0
    assert poisoned_q["isbn13"] == real_left_hand_isbn
    assert "identifier_mismatch" in json.loads(poisoned_q["flags_json"])

    assert dune_q["quality_status"] == "accepted"
    assert dune_q["isbn_verified"] == 1
    assert dune_q["isbn13"] == stolen_isbn

    with transaction() as con:
        con.execute(
            "UPDATE candidates SET status='recommended',score=90 WHERE id IN (?,?)",
            (poisoned_cid, dune_cid),
        )
        _dedupe_and_hide(con)

    # Both books remain visible and distinct despite sharing raw candidate isbn13.
    assert row("SELECT status FROM candidates WHERE id=?", (poisoned_cid,))["status"] == "recommended"
    assert row("SELECT status FROM candidates WHERE id=?", (dune_cid,))["status"] == "recommended"

    projected = _projected_verified_identity_row(
        {
            **row("SELECT * FROM candidates WHERE id=?", (poisoned_cid,)),
            "quality_status": poisoned_q["quality_status"],
            "flags_json": poisoned_q["flags_json"],
        }
    )
    assert "isbn13" not in projected
    assert "isbn10" not in projected
    assert "isbn" not in projected
    assert not is_eligible_decision_row(
        {
            "quality_status": poisoned_q["quality_status"],
            "flags_json": poisoned_q["flags_json"],
        }
    )

    # Passing on the identifier_mismatch row must not suppress Dune or clean editions.
    feedback(poisoned_cid, FeedbackIn(action="reject"))
    visible_ids = {item["id"] for item in recommendation_list(status="recommended", limit=None)}
    assert dune_cid in visible_ids


@respx.mock
def test_corrupt_isbn_flags_locally_retries_quarantine_across_v4_to_v7_and_accepts_title_author(database):
    from afterword_engine.main import FeedbackIn, feedback, recommendation_list
    from afterword_engine.quality import (
        _due_audit_reason,
        is_eligible_decision_row,
        local_flags,
    )

    bad_isbn = "9780307474279"  # bad check digit
    assert "corrupt_isbn" in local_flags({"title": "Valid Title", "author": "A Writer", "isbn13": bad_isbn})

    for version in (
        "candidate-quality-v4",
        "candidate-quality-v5",
        "candidate-quality-v6",
        "candidate-quality-v7",
    ):
        due_quarantine = {
            "quality_status": "quarantine",
            "audit_version": version,
            "flags_json": '["catalog_unmatched","corrupt_isbn"]',
            "audited_at": "2026-09-01T00:00:00+00:00",
            "c_isbn13": bad_isbn,
            "c_isbn10": "",
            "q_isbn13": "",
            "q_isbn10": "",
            "source_url": "",
            "q_provider": "",
            "q_metadata_provider": "",
            "has_catalog_provenance": 0,
            "q_isbn_verified": 0,
            "quarantine_due": 1,
            "outage_due": 0,
        }
        assert (
            _due_audit_reason(
                due_quarantine,
                include_quarantined=True,
            )
            == "quarantine_retry"
        )
        accepted_corrupt = {
            **due_quarantine,
            "quality_status": "accepted",
            "q_provider": "openlibrary",
        }
        if version != "candidate-quality-v7":
            assert (
                _due_audit_reason(
                    accepted_corrupt,
                    include_quarantined=True,
                )
                is None
            )

    with transaction() as con:
        con.execute("UPDATE sources SET enabled=1 WHERE url='builtin://upcoming'")
    corrupt_cid = add_candidate("Kindred", "Octavia E. Butler", isbn13=bad_isbn)
    unrelated_cid = add_candidate("Parable of the Sower", "Octavia E. Butler", isbn13="9780446675505")
    with transaction() as con:
        con.execute(
            "UPDATE candidate_quality SET quality_status='quarantine',audit_version='candidate-quality-v5',"
            "flags_json='[\"catalog_unmatched\",\"corrupt_isbn\"]',audited_at='2026-01-01T00:00:00+00:00' "
            "WHERE candidate_id=?",
            (corrupt_cid,),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',audit_version=?,quality_score=0.95,"
            "provider='openlibrary',provider_id='/works/OLPARABLEW',work_id='/works/OLPARABLEW',"
            "isbn13='9780446675505',isbn_verified=1 WHERE candidate_id=?",
            (QUALITY_VERSION, unrelated_cid),
        )
        con.execute(
            "UPDATE candidates SET status='recommended',score=88 WHERE id=?",
            (unrelated_cid,),
        )

    respx.get(OPEN_LIBRARY_SEARCH).mock(
        return_value=httpx.Response(
            200,
            json={
                "docs": [
                    {
                        "key": "/works/OLKINDREDW",
                        "title": "Kindred",
                        "author_name": ["Octavia E. Butler"],
                        "isbn": ["9780807083697"],
                    }
                ]
            },
        )
    )
    respx.get(GOOGLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"items": []}))

    stats = asyncio.run(audit_candidates(only_pending=True))
    assert stats["accepted"] >= 1
    q_row = row("SELECT * FROM candidate_quality WHERE candidate_id=?", (corrupt_cid,))
    assert q_row["quality_status"] == "accepted"
    assert q_row["audit_version"] == QUALITY_VERSION
    assert q_row["isbn_verified"] == 0
    assert "corrupt_isbn" in json.loads(q_row["flags_json"])
    assert not is_eligible_decision_row(
        {"quality_status": q_row["quality_status"], "flags_json": q_row["flags_json"]}
    )

    with transaction() as con:
        con.execute("UPDATE candidates SET status='recommended',score=89 WHERE id=?", (corrupt_cid,))
    feedback(corrupt_cid, FeedbackIn(action="maybe_later", defer_until="2199-01-01"))
    visible_ids = {item["id"] for item in recommendation_list(status="recommended", limit=None)}
    assert unrelated_cid in visible_ids


def test_mark_read_variant_edition_and_reconcile_hidden_read_identity_index(database):
    from afterword_engine import profiles
    from afterword_engine.ingestion import read_metadata_identity_hash
    from afterword_engine.main import MarkReadIn, mark_recommendation_read
    from afterword_engine.quality import quality_summary, reconcile_hidden_candidates

    profiles.initialize_auth()

    with transaction() as con:
        con.execute("DELETE FROM reads")
        con.execute("UPDATE candidates SET status='rejected'")
        con.execute("UPDATE candidate_quality SET flags_json='[]'")
        src_id = con.execute(
            "INSERT INTO sources(name,url,kind,enabled) "
            "VALUES('Variant Feed','https://example.com/variant','rss',1) RETURNING id"
        ).fetchone()[0]

        # Existing UK-titled read row with Open Library work ID.
        uk_read_id = int(
            con.execute(
                "INSERT INTO reads(title,author,openlibrary_work_id,rating,source) "
                "VALUES(?,?,?,?,?)",
                (
                    "Harry Potter and the Philosopher's Stone",
                    "J. K. Rowling",
                    "/works/OL82563W",
                    4.0,
                    "goodreads_csv",
                ),
            ).lastrowid
        )

        # US-titled shortlisted candidate to be marked read via mark_recommendation_read.
        us_saved_cid = int(
            con.execute(
                "INSERT INTO candidates(title,author,description,source_id,status,score,normalized_key) "
                "VALUES(?,?,?,?,?,91.0,'hp-us-saved') RETURNING id",
                (
                    "Harry Potter and the Sorcerer's Stone",
                    "J. K. Rowling",
                    "US hardcover edition.",
                    src_id,
                    "saved",
                ),
            ).fetchone()[0]
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.95,"
            "provider='openlibrary',work_id='/works/OL82563W',openlibrary_work_id='/works/OL82563W',"
            "flags_json='[]',audit_version=? WHERE candidate_id=?",
            (QUALITY_VERSION, us_saved_cid),
        )

        # Unread recommended sibling + rejected sibling of the same work.
        unread_rec_sibling = int(
            con.execute(
                "INSERT INTO candidates(title,author,description,source_id,status,score,normalized_key) "
                "VALUES(?,?,?,?,?,87.0,'hp-us-illustrated') RETURNING id",
                (
                    "Harry Potter and the Sorcerer's Stone (Illustrated Edition)",
                    "J. K. Rowling",
                    "Illustrated edition.",
                    src_id,
                    "recommended",
                ),
            ).fetchone()[0]
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.90,"
            "provider='openlibrary',work_id='/works/OL82563W',openlibrary_work_id='/works/OL82563W',"
            "flags_json='[]',audit_version=? WHERE candidate_id=?",
            (QUALITY_VERSION, unread_rec_sibling),
        )

        unread_rej_sibling = int(
            con.execute(
                "INSERT INTO candidates(title,author,description,source_id,status,score,normalized_key) "
                "VALUES(?,?,?,?,?,0.0,'hp-uk-audio') RETURNING id",
                (
                    "Harry Potter and the Philosopher's Stone (Audio)",
                    "J. K. Rowling",
                    "Audio edition.",
                    src_id,
                    "rejected",
                ),
            ).fetchone()[0]
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='rejected',quality_score=0.0,"
            "provider='openlibrary',work_id='/works/OL82563W',openlibrary_work_id='/works/OL82563W',"
            "flags_json='[\"audio_edition\"]',audit_version=? WHERE candidate_id=?",
            (QUALITY_VERSION, unread_rej_sibling),
        )

    baseline_read_overlap = int(quality_summary()["flags"].get("read_overlap", 0))

    completed = mark_recommendation_read(
        us_saved_cid, MarkReadIn(rating=5.0, read_at="2026-10-15")
    )
    assert int(completed["read_id"]) == uk_read_id
    assert completed["title"] == "Harry Potter and the Philosopher's Stone"

    assert row("SELECT status FROM candidates WHERE id=?", (unread_rec_sibling,))["status"] == "hidden"
    assert "read_overlap" in json.loads(
        row(
            "SELECT flags_json FROM candidate_quality WHERE candidate_id=?",
            (unread_rec_sibling,),
        )["flags_json"]
    )
    assert "read_overlap" in json.loads(
        row(
            "SELECT flags_json FROM candidate_quality WHERE candidate_id=?",
            (unread_rej_sibling,),
        )["flags_json"]
    )
    after_mark_read_overlap = int(quality_summary()["flags"].get("read_overlap", 0))
    assert after_mark_read_overlap == baseline_read_overlap + 2

    # Direct scoped reconcile_hidden_candidates(candidate_ids=[...]) on a status='read' candidate
    # matches reads + read_metadata via ReadIdentityIndex instead of exact title/author SQL.
    with transaction() as con:
        rm_read_id = int(
            con.execute(
                "INSERT INTO reads(title,author,isbn,rating,source) "
                "VALUES('Northern Lights','Philip Pullman','9780439951784',5,'goodreads_csv')"
            ).lastrowid
        )
        rm_read_row = dict(
            con.execute("SELECT * FROM reads WHERE id=?", (rm_read_id,)).fetchone()
        )
        con.execute(
            "INSERT OR REPLACE INTO read_metadata"
            "(read_id,verified_work_id,identity_provider,identity_provider_id,identity_hash) "
            "VALUES(?,'/works/OL34125W','openlibrary','/works/OL34125W',?)",
            (rm_read_id, read_metadata_identity_hash(rm_read_row)),
        )

        us_read_cand = int(
            con.execute(
                "INSERT INTO candidates(title,author,description,source_id,status,score,normalized_key) "
                "VALUES('The Golden Compass','Philip Pullman','US edition.',?,'read',90.0,'gc-us-read') RETURNING id",
                (src_id,),
            ).fetchone()[0]
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.94,"
            "provider='openlibrary',work_id='/works/OL34125W',openlibrary_work_id='/works/OL34125W',"
            "flags_json='[]',audit_version=? WHERE candidate_id=?",
            (QUALITY_VERSION, us_read_cand),
        )

        uk_unread_sibling = int(
            con.execute(
                "INSERT INTO candidates(title,author,description,source_id,status,score,normalized_key) "
                "VALUES('Northern Lights (Deluxe Edition)','Philip Pullman','UK deluxe.',?,'recommended',88.0,'nl-uk-deluxe') RETURNING id",
                (src_id,),
            ).fetchone()[0]
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.91,"
            "flags_json='[]',audit_version=? WHERE candidate_id=?",
            (QUALITY_VERSION, uk_unread_sibling),
        )

        reconcile_hidden_candidates(con, candidate_ids=[us_read_cand])

    assert row("SELECT status FROM candidates WHERE id=?", (uk_unread_sibling,))["status"] == "hidden"
    assert "read_overlap" in json.loads(
        row(
            "SELECT flags_json FROM candidate_quality WHERE candidate_id=?",
            (uk_unread_sibling,),
        )["flags_json"]
    )
    assert int(quality_summary()["flags"].get("read_overlap", 0)) == after_mark_read_overlap + 1


def test_local_derivative_regexes_allow_legitimate_titles_and_reject_genuine_derivatives():
    from afterword_engine.quality import (
        catalog_edition_markers,
        intrinsic_local_rejection_flags,
        local_flags,
    )

    legitimate_cases = [
        ("Notes on an Execution", "Danya Kukafka"),
        ("Notes on a Scandal", "Zoë Heller"),
        ("Notes on Grief", "Chimamanda Ngozi Adichie"),
        ("Notes of a Native Son", "James Baldwin"),
        ("A Guide to the Good Life", "William B. Irvine"),
        ("A Guide to Being Born", "Ramona Ausubel"),
        ("A Companion to Wolves", "Sarah Monette & Elizabeth Bear"),
        ("Companion to the Night", "Vivian Vande Velde"),
    ]
    for title, author in legitimate_cases:
        cand = {"title": title, "author": author}
        assert local_flags(cand) == [], f"Unexpected local flags for {title!r}"
        assert intrinsic_local_rejection_flags(cand) == [], (
            f"Unexpected intrinsic local rejection for {title!r}"
        )
        derivatives, _langs = catalog_edition_markers(title)
        assert "study_guide" not in derivatives, (
            f"Unexpected study_guide marker for {title!r}: {derivatives}"
        )

    derivative_cases = [
        ("Study Guide: Dune", "SuperSummary", "study_guide"),
        ("Fourth Wing: A Study Guide", "SuperSummary", "study_guide"),
        (
            "The Unofficial Companion to Project Hail Mary",
            "Fan Guide",
            "unofficial_companion",
        ),
        ("Reader's Companion to Dune", "Reference Press", "unofficial_companion"),
    ]
    for title, author, expected_flag in derivative_cases:
        cand = {"title": title, "author": author}
        flags = local_flags(cand)
        assert expected_flag in flags, f"Expected {expected_flag} in {flags} for {title!r}"
        intrinsic = intrinsic_local_rejection_flags(cand)
        assert expected_flag in intrinsic, (
            f"Expected {expected_flag} in {intrinsic} for {title!r}"
        )


@respx.mock
def test_audit_verifies_legitimate_prefix_and_companion_titles_via_catalog_lookup(database):
    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected'")
        con.execute(
            "UPDATE candidate_quality SET quality_status='rejected',flags_json='[]',audit_version=?",
            (QUALITY_VERSION,),
        )

    legitimate_books = [
        ("Notes on an Execution", "Danya Kukafka", "/works/OL24280830W", "9780063052734"),
        ("A Guide to the Good Life", "William B. Irvine", "/works/OL15195843W", "9780195374612"),
        ("A Companion to Wolves", "Sarah Monette", "/works/OL5745232W", "9780765318169"),
    ]
    derivative_books = [
        ("Study Guide: Dune", "SuperSummary"),
        ("Reader's Companion to Dune", "Reference Press"),
    ]

    legit_ids = [
        add_candidate(title, author, status="new")
        for title, author, _work, _isbn in legitimate_books
    ]
    deriv_ids = [
        add_candidate(title, author, status="new")
        for title, author in derivative_books
    ]
    with transaction() as con:
        con.executemany(
            "UPDATE candidate_quality SET quality_status='pending',flags_json='[]',audit_version='candidate-quality-v1' "
            "WHERE candidate_id=?",
            [(cid,) for cid in [*legit_ids, *deriv_ids]],
        )

    docs_by_title = {
        title.casefold(): {
            "key": work_id,
            "title": title,
            "author_name": [author],
            "isbn": [isbn13],
            "first_publish_year": 2022,
            "language": ["eng"],
        }
        for title, author, work_id, isbn13 in legitimate_books
    }
    queried_titles: list[str] = []

    def _ol_search(request: httpx.Request) -> httpx.Response:
        title_param = str(request.url.params.get("title") or "").strip().casefold()
        queried_titles.append(title_param)
        doc = docs_by_title.get(title_param)
        return httpx.Response(200, json={"docs": [doc] if doc else []})

    respx.get(OPEN_LIBRARY_SEARCH).mock(side_effect=_ol_search)
    respx.get(url__regex=r"https://openlibrary\.org/works/OL\d+W\.json").mock(
        return_value=httpx.Response(200, json={"description": "Catalog description."})
    )
    respx.get(GOOGLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"items": []}))
    respx.get(APPLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"results": []}))

    result = asyncio.run(audit_candidates(only_pending=True, limit=50))
    assert result["audited"] == len(legit_ids) + len(deriv_ids)
    assert result["accepted"] == len(legit_ids)
    assert result["rejected"] == len(deriv_ids)

    for cid in legit_ids:
        qual = row(
            "SELECT quality_status,provider FROM candidate_quality WHERE candidate_id=?",
            (cid,),
        )
        assert qual["quality_status"] == "accepted"
        assert qual["provider"] == "openlibrary"

    for cid in deriv_ids:
        cand = row("SELECT status FROM candidates WHERE id=?", (cid,))
        qual = row(
            "SELECT quality_status,provider FROM candidate_quality WHERE candidate_id=?",
            (cid,),
        )
        assert cand["status"] == "rejected"
        assert qual["quality_status"] == "rejected"
        assert qual["provider"] == ""

    assert not any("dune" in q for q in queried_titles)


@respx.mock
def test_requeue_falsely_rejected_local_derivatives_preserves_user_dismissals_and_genuine_defects(
    database,
):
    from afterword_engine.quality import (
        reconcile_hidden_candidates,
        requeue_falsely_rejected_local_derivatives,
    )

    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected'")
        con.execute(
            "UPDATE candidate_quality SET quality_status='rejected',flags_json='[]',audit_version=?",
            (QUALITY_VERSION,),
        )

    false_study_id = add_candidate("Notes on an Execution", "Danya Kukafka", status="rejected")
    false_comp_id = add_candidate("A Companion to Wolves", "Sarah Monette", status="rejected")
    user_feedback_rej_id = add_candidate("Notes on a Scandal", "Zoë Heller", status="rejected")
    user_event_rej_id = add_candidate("Notes on Grief", "Chimamanda Ngozi Adichie", status="rejected")
    genuine_study_id = add_candidate("Study Guide: Dune", "SuperSummary", status="rejected")
    missing_author_id = add_candidate("Notes of a Native Son", "", status="rejected")
    provider_rej_id = add_candidate("A Guide to the Good Life", "William B. Irvine", status="rejected")

    with transaction() as con:
        con.executemany(
            "UPDATE candidate_quality SET quality_status='rejected',quality_score=0.0,"
            "provider=?,flags_json=?,audit_version=? WHERE candidate_id=?",
            [
                ("", '["study_guide"]', QUALITY_VERSION, false_study_id),
                ("", '["unofficial_companion"]', QUALITY_VERSION, false_comp_id),
                ("", '["study_guide"]', QUALITY_VERSION, user_feedback_rej_id),
                ("", '["study_guide"]', QUALITY_VERSION, user_event_rej_id),
                ("", '["study_guide"]', QUALITY_VERSION, genuine_study_id),
                ("", '["missing_author","study_guide"]', QUALITY_VERSION, missing_author_id),
                ("openlibrary", '["study_guide"]', QUALITY_VERSION, provider_rej_id),
            ],
        )
        con.execute(
            "INSERT INTO feedback(candidate_id,action) VALUES(?,'reject')",
            (user_feedback_rej_id,),
        )
        con.execute(
            "INSERT INTO recommendation_events(candidate_id,event_type,event_key,source) "
            "VALUES(?,'maybe_later','evt-notes-on-grief','ui')",
            (user_event_rej_id,),
        )

        reconcile_hidden_candidates(con)

    for cid in (false_study_id, false_comp_id):
        assert row("SELECT status FROM candidates WHERE id=?", (cid,))["status"] == "new"
        qual = row(
            "SELECT quality_status,flags_json FROM candidate_quality WHERE candidate_id=?",
            (cid,),
        )
        assert qual["quality_status"] == "pending"
        assert qual["flags_json"] == "[]"

    for cid in (
        user_feedback_rej_id,
        user_event_rej_id,
        genuine_study_id,
        missing_author_id,
        provider_rej_id,
    ):
        assert row("SELECT status FROM candidates WHERE id=?", (cid,))["status"] == "rejected"
        assert (
            row(
                "SELECT quality_status FROM candidate_quality WHERE candidate_id=?",
                (cid,),
            )["quality_status"]
            == "rejected"
        )

    # Idempotency check: a second call finds nothing left to requeue.
    with transaction() as con:
        assert requeue_falsely_rejected_local_derivatives(con) == 0

    # audit_candidates also self-heals falsely rejected rows at the start of a run and verifies them.
    audit_requeue_id = add_candidate("A Guide to Being Born", "Ramona Ausubel", status="rejected")
    with transaction() as con:
        con.execute(
            "UPDATE candidate_quality SET quality_status='rejected',quality_score=0.0,"
            "provider='',flags_json='[\"study_guide\"]',audit_version=? WHERE candidate_id=?",
            (QUALITY_VERSION, audit_requeue_id),
        )
        # Keep the two previously requeued rows out of this audit assertion so only audit_requeue_id runs.
        con.executemany(
            "UPDATE candidate_quality SET quality_status='accepted',provider='openlibrary',audit_version=? "
            "WHERE candidate_id=?",
            [(QUALITY_VERSION, false_study_id), (QUALITY_VERSION, false_comp_id)],
        )

    respx.get(OPEN_LIBRARY_SEARCH).mock(
        return_value=httpx.Response(
            200,
            json={
                "docs": [
                    {
                        "key": "/works/OL16815129W",
                        "title": "A Guide to Being Born",
                        "author_name": ["Ramona Ausubel"],
                        "isbn": ["9781594631177"],
                        "first_publish_year": 2013,
                        "language": ["eng"],
                    }
                ]
            },
        )
    )
    respx.get("https://openlibrary.org/works/OL16815129W.json").mock(
        return_value=httpx.Response(200, json={"description": "Stories."})
    )
    respx.get(GOOGLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"items": []}))
    respx.get(APPLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"results": []}))

    audit_result = asyncio.run(audit_candidates(only_pending=True, limit=50))
    assert audit_result["audited"] == 1
    assert audit_result["accepted"] == 1
    assert row("SELECT status FROM candidates WHERE id=?", (audit_requeue_id,))["status"] == "new"
    qual = row(
        "SELECT quality_status,provider FROM candidate_quality WHERE candidate_id=?",
        (audit_requeue_id,),
    )
    assert qual["quality_status"] == "accepted"
    assert qual["provider"] == "openlibrary"


@respx.mock
def test_audit_persists_openlibrary_series_tags_when_google_books_supplies_same_genres(database):
    candidate_id = add_candidate("The Final Empire", "Brandon Sanderson")
    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected' WHERE id!=?", (candidate_id,))

    respx.get(GOOGLE_BOOKS_SEARCH).mock(
        return_value=httpx.Response(
            200,
            json={
                "items": [
                    {
                        "id": "gb-final-empire",
                        "volumeInfo": {
                            "title": "The Final Empire",
                            "authors": ["Brandon Sanderson"],
                            "categories": ["Fantasy"],
                            "description": "A heist in a world of ash and mist.",
                            "publishedDate": "2006-07-17",
                            "language": "en",
                        },
                    }
                ]
            },
        )
    )
    respx.get(OPEN_LIBRARY_SEARCH).mock(
        return_value=httpx.Response(
            200,
            json={
                "docs": [
                    {
                        "key": "/works/OL9001001W",
                        "title": "The Final Empire",
                        "author_name": ["Brandon Sanderson"],
                        "subject": ["Fantasy", "series:Mistborn"],
                        "first_publish_year": 2006,
                        "language": ["eng"],
                    }
                ]
            },
        )
    )
    respx.get(APPLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"results": []}))

    outcome = asyncio.run(audit_candidates(only_pending=False, limit=10))
    assert outcome["audited"] == 1
    assert outcome["accepted"] == 1

    prov_rows = rows(
        "SELECT provider, provider_id, source_payload FROM metadata_field_provenance "
        "WHERE entity_type='candidate' AND entity_id=? AND field='genres'",
        (candidate_id,),
    )
    by_provider = {item["provider"]: item for item in prov_rows}
    assert "openlibrary" in by_provider
    ol_decoded = json.loads(by_provider["openlibrary"]["source_payload"])
    assert ol_decoded["payload"]["series_tags"] == ["series:Mistborn"]


@respx.mock
def test_audit_persists_openlibrary_series_tags_without_rewriting_identical_candidate_genres(database):
    candidate_id = add_candidate("The Well of Ascension", "Brandon Sanderson")
    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected' WHERE id!=?", (candidate_id,))
        con.execute(
            "UPDATE candidates SET description=?, cover_url=?, release_date=?, date_kind=?, genres=?, updated_at=? WHERE id=?",
            (
                "Existing curated synopsis.",
                "https://covers.openlibrary.org/b/id/12345-L.jpg",
                "2007-08-21",
                "source",
                json.dumps(["Fantasy"]),
                "2000-01-01 00:00:00",
                candidate_id,
            ),
        )

    respx.get(OPEN_LIBRARY_SEARCH).mock(
        return_value=httpx.Response(
            200,
            json={
                "docs": [
                    {
                        "key": "/works/OL9001002W",
                        "title": "The Well of Ascension",
                        "author_name": ["Brandon Sanderson"],
                        "subject": ["Fantasy", "series:Mistborn"],
                        "first_publish_year": 2007,
                        "language": ["eng"],
                    }
                ]
            },
        )
    )
    respx.get(GOOGLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"items": []}))
    respx.get(APPLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"results": []}))

    outcome = asyncio.run(audit_candidates(only_pending=False, limit=10))
    assert outcome["audited"] == 1
    assert outcome["accepted"] == 1

    cand = row("SELECT genres, updated_at FROM candidates WHERE id=?", (candidate_id,))
    assert json.loads(cand["genres"]) == ["Fantasy"]
    assert cand["updated_at"] == "2000-01-01 00:00:00"

    prov = row(
        "SELECT provider, source_payload FROM metadata_field_provenance "
        "WHERE entity_type='candidate' AND entity_id=? AND field='genres' AND provider='openlibrary'",
        (candidate_id,),
    )
    assert prov is not None
    assert json.loads(prov["source_payload"])["payload"]["series_tags"] == ["series:Mistborn"]


@respx.mock
def test_audit_persists_series_only_openlibrary_provenance_and_preserves_source_genres_across_reconciliation(database):
    candidate_id = add_candidate("The Obelisk Gate", "N. K. Jemisin")
    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected' WHERE id!=?", (candidate_id,))
        con.execute(
            "UPDATE candidates SET description=?, cover_url=?, release_date=?, date_kind=?, genres=?, updated_at=? WHERE id=?",
            (
                "Existing source blurb.",
                "https://covers.openlibrary.org/b/id/54321-L.jpg",
                "2016-08-16",
                "source",
                json.dumps(["Literary fiction"]),
                "2000-01-01 00:00:00",
                candidate_id,
            ),
        )

    respx.get(OPEN_LIBRARY_SEARCH).mock(
        return_value=httpx.Response(
            200,
            json={
                "docs": [
                    {
                        "key": "/works/OL9001003W",
                        "title": "The Obelisk Gate",
                        "author_name": ["N. K. Jemisin"],
                        "subject": ["series:The Broken Earth"],
                        "first_publish_year": 2016,
                        "language": ["eng"],
                    }
                ]
            },
        )
    )
    respx.get(GOOGLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"items": []}))
    respx.get(APPLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"results": []}))

    first = asyncio.run(audit_candidates(only_pending=False, limit=10))
    assert first["audited"] == 1
    assert first["accepted"] == 1

    cand = row("SELECT genres, updated_at FROM candidates WHERE id=?", (candidate_id,))
    assert json.loads(cand["genres"]) == ["Literary fiction"]
    assert cand["updated_at"] == "2000-01-01 00:00:00"

    prov = row(
        "SELECT source_payload FROM metadata_field_provenance "
        "WHERE entity_type='candidate' AND entity_id=? AND field='genres' AND provider='openlibrary'",
        (candidate_id,),
    )
    assert prov is not None
    decoded = json.loads(prov["source_payload"])
    assert decoded["payload"]["genres"] == []
    assert decoded["payload"]["series_tags"] == ["series:The Broken Earth"]

    # Trigger a later catalog reconciliation where Open Library no longer returns genres or series tags.
    with transaction() as con:
        con.execute(
            "UPDATE candidate_quality SET audit_version='candidate-quality-v4' WHERE candidate_id=?",
            (candidate_id,),
        )

    respx.get(OPEN_LIBRARY_SEARCH).mock(
        return_value=httpx.Response(
            200,
            json={
                "docs": [
                    {
                        "key": "/works/OL9001003W",
                        "title": "The Obelisk Gate",
                        "author_name": ["N. K. Jemisin"],
                        "first_publish_year": 2016,
                        "language": ["eng"],
                    }
                ]
            },
        )
    )
    second = asyncio.run(audit_candidates(only_pending=False, limit=10))
    assert second["audited"] == 1
    assert second["accepted"] == 1

    after_reconcile = row("SELECT genres FROM candidates WHERE id=?", (candidate_id,))
    assert json.loads(after_reconcile["genres"]) == ["Literary fiction"]


@pytest.mark.usefixtures("google_books_key")
@respx.mock
def test_audit_does_not_persist_series_tags_from_mismatched_isbn_openlibrary_record(database):
    candidate_id = add_candidate("The Hero of Ages", "Brandon Sanderson", isbn13="9780765316899")
    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected' WHERE id!=?", (candidate_id,))

    def gb_handler(request):
        return httpx.Response(
            200,
            json={
                "items": [
                    {
                        "id": "gb-hero-of-ages",
                        "volumeInfo": {
                            "title": "The Hero of Ages",
                            "authors": ["Brandon Sanderson"],
                            "categories": ["Fantasy"],
                            "industryIdentifiers": [
                                {"type": "ISBN_13", "identifier": "9780765316899"}
                            ],
                            "language": "en",
                        },
                    }
                ]
            },
        )

    def ol_handler(request):
        if request.url.params.get("isbn"):
            return httpx.Response(200, json={"docs": []})
        return httpx.Response(
            200,
            json={
                "docs": [
                    {
                        "key": "/works/OLMISMATCHW",
                        "title": "The Hero of Ages",
                        "author_name": ["Brandon Sanderson"],
                        "isbn": ["9780306406157"],
                        "subject": ["Fantasy", "series:Wrong Series"],
                        "language": ["eng"],
                    }
                ]
            },
        )

    respx.get(GOOGLE_BOOKS_SEARCH).mock(side_effect=gb_handler)
    respx.get(OPEN_LIBRARY_SEARCH).mock(side_effect=ol_handler)
    respx.get(APPLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"results": []}))

    outcome = asyncio.run(audit_candidates(only_pending=False, limit=10))
    assert outcome["audited"] == 1
    assert outcome["accepted"] == 1

    prov_rows = rows(
        "SELECT provider, source_payload FROM metadata_field_provenance "
        "WHERE entity_type='candidate' AND entity_id=? AND field='genres'",
        (candidate_id,),
    )
    assert all(item["provider"] != "openlibrary" for item in prov_rows)


@respx.mock
def test_audit_openlibrary_series_tags_hydrate_series_label_and_enforce_slate_series_cap(database):
    from afterword_engine.discovery_slate import diversify_discovery_slate
    from afterword_engine.main import _hydrate_recommendation_series_labels

    first_id = add_candidate("The Final Empire", "Brandon Sanderson")
    second_id = add_candidate("The Well of Ascension", "Brandon Sanderson")
    standalone_id = add_candidate("The Martian", "Andy Weir")
    with transaction() as con:
        con.execute(
            "UPDATE candidates SET status='rejected' WHERE id NOT IN (?,?,?)",
            (first_id, second_id, standalone_id),
        )

    def ol_handler(request):
        title = request.url.params.get("title", "")
        if "Final Empire" in title:
            return httpx.Response(
                200,
                json={
                    "docs": [
                        {
                            "key": "/works/OL9002001W",
                            "title": "The Final Empire",
                            "author_name": ["Brandon Sanderson"],
                            "subject": ["Fantasy", "series:Mistborn"],
                            "language": ["eng"],
                        }
                    ]
                },
            )
        if "Well of Ascension" in title:
            return httpx.Response(
                200,
                json={
                    "docs": [
                        {
                            "key": "/works/OL9002002W",
                            "title": "The Well of Ascension",
                            "author_name": ["Brandon Sanderson"],
                            "subject": ["series:Mistborn"],
                            "language": ["eng"],
                        }
                    ]
                },
            )
        return httpx.Response(
            200,
            json={
                "docs": [
                    {
                        "key": "/works/OL9002003W",
                        "title": "The Martian",
                        "author_name": ["Andy Weir"],
                        "subject": ["Science fiction"],
                        "language": ["eng"],
                    }
                ]
            },
        )

    def gb_handler(request):
        q = request.url.params.get("q", "")
        if "Final Empire" in q:
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "id": "gb-e1",
                            "volumeInfo": {
                                "title": "The Final Empire",
                                "authors": ["Brandon Sanderson"],
                                "categories": ["Fantasy"],
                                "language": "en",
                            },
                        }
                    ]
                },
            )
        return httpx.Response(200, json={"items": []})

    respx.get(OPEN_LIBRARY_SEARCH).mock(side_effect=ol_handler)
    respx.get(GOOGLE_BOOKS_SEARCH).mock(side_effect=gb_handler)
    respx.get(APPLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"results": []}))

    outcome = asyncio.run(audit_candidates(only_pending=False, limit=10))
    assert outcome["audited"] == 3
    assert outcome["accepted"] == 3

    recs = [
        {
            "id": first_id,
            "title": "The Final Empire",
            "author": "Brandon Sanderson",
            "genres": json.loads(row("SELECT genres FROM candidates WHERE id=?", (first_id,))["genres"]),
            "score": 0.95,
            "source_id": 1,
        },
        {
            "id": second_id,
            "title": "The Well of Ascension",
            "author": "Brandon Sanderson",
            "genres": json.loads(row("SELECT genres FROM candidates WHERE id=?", (second_id,))["genres"]),
            "score": 0.94,
            "source_id": 2,
        },
        {
            "id": standalone_id,
            "title": "The Martian",
            "author": "Andy Weir",
            "genres": json.loads(row("SELECT genres FROM candidates WHERE id=?", (standalone_id,))["genres"]),
            "score": 0.91,
            "source_id": 3,
        },
    ]

    hydrated = _hydrate_recommendation_series_labels(recs)
    by_id = {item["id"]: item for item in hydrated}
    assert by_id[first_id]["series_label"] == "Mistborn"
    assert by_id[second_id]["series_label"] == "Mistborn"
    assert by_id[standalone_id]["series_label"] is None

    # Use distinct author names for the slate test to isolate the series cap (MAX_BOOKS_PER_SERIES = 1)
    # from the author cap (MAX_BOOKS_PER_AUTHOR = 2).
    slate_input = [
        {**by_id[first_id], "author": "Author One"},
        {**by_id[second_id], "author": "Author Two"},
        {**by_id[standalone_id], "author": "Author Three"},
    ]
    diversified, _slate_meta = diversify_discovery_slate(slate_input, slate_size=2, window_size=2)
    top_two_ids = [item["id"] for item in diversified[:2]]
    assert top_two_ids == [first_id, standalone_id]


def test_reconcile_hidden_candidates_narrows_authorless_read_suppression(database):
    from afterword_engine.quality import (
        reconcile_hidden_candidates,
        recover_stale_hidden_candidates,
    )

    with transaction() as con:
        con.execute("DELETE FROM reads")
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM candidate_quality")
        con.execute(
            "INSERT INTO reads (title, author, isbn, openlibrary_work_id, source) "
            "VALUES (?, ?, ?, ?, ?)",
            ("Home", "", "9780374172541", "OL123456W", "csv"),
        )

    unrelated_robinson_id = add_candidate("Home", "Marilynne Robinson", status="new")
    unrelated_morrison_id = add_candidate("Home: A Novel", "Toni Morrison", status="new")
    stale_hidden_coben_id = add_candidate("Home", "Harlan Coben", status="hidden")
    isbn_match_id = add_candidate(
        "Home", "Named ISBN Author", status="new", isbn13="9780374172541"
    )
    work_match_id = add_candidate("Home", "Named Work Author", status="new")
    authorless_match_id = add_candidate("Home", "", status="new")

    with transaction() as con:
        for cid in (
            unrelated_robinson_id,
            unrelated_morrison_id,
            stale_hidden_coben_id,
            isbn_match_id,
            work_match_id,
            authorless_match_id,
        ):
            con.execute(
                "INSERT OR REPLACE INTO candidate_quality "
                "(candidate_id, quality_status, quality_score, flags_json, audit_version, "
                "openlibrary_work_id, isbn13, isbn_verified) "
                "VALUES (?, 'accepted', 0.9, ?, ?, ?, ?, ?)",
                (
                    cid,
                    '["read_overlap"]' if cid == stale_hidden_coben_id else "[]",
                    QUALITY_VERSION,
                    "OL123456W" if cid == work_match_id else "",
                    "9780374172541" if cid == isbn_match_id else "",
                    1 if cid == isbn_match_id else 0,
                ),
            )
        reconcile_hidden_candidates(con)

    # Unrelated named-author candidates stay new; previously hidden stale row recovers.
    assert row("SELECT status FROM candidates WHERE id=?", (unrelated_robinson_id,))["status"] == "new"
    assert row("SELECT status FROM candidates WHERE id=?", (unrelated_morrison_id,))["status"] == "new"
    assert row("SELECT status FROM candidates WHERE id=?", (stale_hidden_coben_id,))["status"] == "new"

    # Verified ISBN, verified work ID, and authorless matches are still hidden.
    for hidden_cid in (isbn_match_id, work_match_id, authorless_match_id):
        assert row("SELECT status FROM candidates WHERE id=?", (hidden_cid,))["status"] == "hidden"
        flags = json.loads(
            row(
                "SELECT flags_json FROM candidate_quality WHERE candidate_id=?",
                (hidden_cid,),
            )["flags_json"]
        )
        assert "read_overlap" in flags

    # recover_stale_hidden_candidates also recovers a stale hidden named-author candidate.
    with transaction() as con:
        con.execute(
            "UPDATE candidates SET status='hidden' WHERE id=?", (unrelated_robinson_id,)
        )
        con.execute(
            "UPDATE candidate_quality SET flags_json='[\"read_overlap\"]' WHERE candidate_id=?",
            (unrelated_robinson_id,),
        )
        recovered = recover_stale_hidden_candidates(con)
        assert recovered >= 1

    assert row("SELECT status FROM candidates WHERE id=?", (unrelated_robinson_id,))["status"] == "new"
    for hidden_cid in (isbn_match_id, work_match_id):
        assert row("SELECT status FROM candidates WHERE id=?", (hidden_cid,))["status"] == "hidden"
    assert row("SELECT status FROM candidates WHERE id=?", (authorless_match_id,))["status"] != "new"

