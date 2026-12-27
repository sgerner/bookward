from __future__ import annotations

import asyncio

import httpx
import pytest
import respx

from afterword_engine import covers

TITLE = "The Synthetic Archive"
AUTHOR = "A. Example"
ISBN13 = "9780307474278"
ISBN10 = "0307474275"
OTHER_ISBN = "9780061120084"


def _ol_document(pages=350, identifiers=None):
    doc = {
        "key": "/works/OL123W", "title": TITLE, "author_name": [AUTHOR],
        "number_of_pages_median": pages,
    }
    if identifiers is not None:
        doc["isbn"] = identifiers
    return doc


def _google_volume(pages=280, identifiers=None, title=TITLE):
    info = {
        "title": title, "authors": [AUTHOR], "description": "A compatible synopsis.",
        "pageCount": pages,
    }
    if identifiers is not None:
        info["industryIdentifiers"] = [
            {"type": "ISBN_10" if len(isbn) == 10 else "ISBN_13", "identifier": isbn}
            for isbn in identifiers
        ]
    return {"id": "synthetic-volume", "volumeInfo": info}


def _lookup(*, source_isbn, ol, google):
    ol_route = respx.get(covers.OPEN_LIBRARY_SEARCH).mock(
        return_value=httpx.Response(200, json={"docs": ol})
    )
    google_route = respx.get(covers.GOOGLE_BOOKS_SEARCH).mock(
        return_value=httpx.Response(200, json={"items": google})
    )
    result = asyncio.run(covers.resolve_book_metadata(
        TITLE, AUTHOR, isbn13=source_isbn, google_books_api_key="synthetic-key"
    ))
    return result, ol_route, google_route


@pytest.mark.usefixtures("google_books_key")
@respx.mock
@pytest.mark.parametrize(
    ("source_isbn", "returned_isbn"), [(ISBN13, ISBN10), (ISBN10, ISBN13)]
)
def test_matching_google_edition_precedes_openlibrary_work_median(source_isbn, returned_isbn):
    result, ol, google = _lookup(
        source_isbn=source_isbn,
        ol=[_ol_document(350, [ISBN13])],
        google=[_google_volume(280, [returned_isbn])],
    )
    assert result["page_count"] == 280
    assert result["description"] == "A compatible synopsis."
    assert len(ol.calls) == len(google.calls) == 1
    assert {item["provider"] for item in result["metadata_provenance"]["source_payloads"]} == {
        "openlibrary", "google_books"
    }


@pytest.mark.usefixtures("google_books_key")
@respx.mock
def test_different_edition_fallback_can_supply_synopsis_but_not_pages():
    result, ol, google = _lookup(
        source_isbn=ISBN13,
        ol=[],
        google=[_google_volume(280, [OTHER_ISBN])],
    )
    assert result["page_count"] is None
    assert result["description"] == "A compatible synopsis."
    assert len(ol.calls) == len(google.calls) == 2


@pytest.mark.usefixtures("google_books_key")
@respx.mock
def test_conflicting_work_median_fallback_is_not_used():
    result, ol, google = _lookup(
        source_isbn=ISBN13,
        ol=[_ol_document(350, [OTHER_ISBN])],
        google=[],
    )
    assert result["page_count"] is None
    assert len(ol.calls) == len(google.calls) == 2


@pytest.mark.usefixtures("google_books_key")
@respx.mock
@pytest.mark.parametrize("google_pages", [None, 0])
def test_missing_edition_pages_keep_nonconflicting_work_estimate(google_pages):
    result, ol, google = _lookup(
        source_isbn=ISBN13,
        ol=[_ol_document(350, [ISBN13])],
        google=[_google_volume(google_pages, [ISBN13])],
    )
    assert result["page_count"] == 350
    assert len(ol.calls) == len(google.calls) == 1


@pytest.mark.usefixtures("google_books_key")
@respx.mock
def test_edition_with_wrong_title_is_rejected():
    result, _, _ = _lookup(
        source_isbn=ISBN13,
        ol=[],
        google=[_google_volume(280, [ISBN13], title="A Different Novel")],
    )
    assert result["page_count"] is None


@pytest.mark.usefixtures("google_books_key")
@respx.mock
@pytest.mark.parametrize("source_isbn", ["", ISBN13])
def test_no_proven_edition_count_preserves_uncontradicted_work_estimate(source_isbn):
    result, ol, google = _lookup(
        source_isbn=source_isbn,
        ol=[_ol_document(350)],
        google=[_google_volume(280)],
    )
    assert result["page_count"] == 350
    assert len(ol.calls) == len(google.calls) == 1


@pytest.mark.usefixtures("google_books_key")
@respx.mock
def test_missing_counts_remain_missing():
    result, _, _ = _lookup(
        source_isbn=ISBN13, ol=[_ol_document(None)], google=[_google_volume(0, [ISBN13])]
    )
    assert result["page_count"] is None


@pytest.mark.usefixtures("google_books_key")
@respx.mock
def test_matching_volume_pages_survive_selecting_a_different_best_synopsis():
    descriptive = _google_volume(410)
    descriptive["volumeInfo"]["description"] = "A substantially longer compatible synopsis."
    edition = _google_volume(280, [ISBN13])
    edition["id"] = "specific-edition"
    result, ol, google = _lookup(
        source_isbn=ISBN13, ol=[_ol_document(350)], google=[descriptive, edition]
    )
    assert result["page_count"] == 280
    assert result["description"] == descriptive["volumeInfo"]["description"]
    assert result["description_provider_id"] == "synthetic-volume"
    assert {
        "provider": "google_books", "provider_id": "specific-edition", "payload": {"page_count": 280}
    } in result["metadata_provenance"]["source_payloads"]
    assert len(ol.calls) == len(google.calls) == 1


@pytest.mark.usefixtures("google_books_key")
@respx.mock
def test_volume_with_conflicting_edition_identifiers_does_not_supply_pages():
    result, _, _ = _lookup(
        source_isbn=ISBN13,
        ol=[_ol_document(350, [ISBN13])],
        google=[_google_volume(280, [ISBN13, OTHER_ISBN])],
    )
    assert result["page_count"] == 350
    assert result["description"] == "A compatible synopsis."


@pytest.mark.usefixtures("google_books_key")
@respx.mock
@pytest.mark.parametrize("work_pages", [None, 350])
@pytest.mark.parametrize("other_pages", [280, 410])
def test_exact_edition_page_counts_must_agree(work_pages, other_pages):
    alternate = _google_volume(other_pages, [ISBN10])
    alternate["id"] = "same-edition-alternate-volume"
    result, _, _ = _lookup(
        source_isbn=ISBN13,
        ol=[_ol_document(work_pages)],
        google=[_google_volume(280, [ISBN13]), alternate],
    )
    assert result["page_count"] == (280 if other_pages == 280 else work_pages)


@pytest.mark.usefixtures("google_books_key")
@respx.mock
@pytest.mark.parametrize(
    ("volumes", "pages", "provider"),
    [
        ([(293, [ISBN10])], 293, "google_books"),
        ([(None, [ISBN13]), (293, [ISBN10])], 293, "google_books"),
        ([(293, [ISBN13, OTHER_ISBN])], 350, "openlibrary"),
        ([(293, [ISBN13]), (400, [ISBN10])], 350, "openlibrary"),
    ],
)
def test_audit_and_enrichment_agree_on_edition_and_provenance(volumes, pages, provider):
    from afterword_engine.quality import resolve_catalog_match

    google = []
    for i, (size, keys) in enumerate(volumes):
        v = _google_volume(size, keys)
        v["id"] = f"edition-{i}"
        google.append(v)
    enriched, _, _ = _lookup(
        source_isbn=ISBN13, ol=[_ol_document(350, [ISBN13])], google=google,
    )

    async def audit():
        async with httpx.AsyncClient() as client:
            return await resolve_catalog_match(
                TITLE, AUTHOR, client=client, cache={}, isbn13=ISBN13, google_books_api_key="synthetic-key"
            )

    match = asyncio.run(audit())
    assert match is not None
    for record in (enriched, match):
        assert record["page_count"] == pages
        assert "_page_candidates" not in record and "_page_identifiers" not in record
        source = record["metadata_provenance"]["fields"]["page_count"]
        assert source["provider"] == provider
        if provider == "google_books":
            assert source["kind"] == "edition"
            assert source["provider_id"] == f"edition-{len(google) - 1}"
            assert any(
                item["provider_id"] == source["provider_id"] and item["payload"].get("page_count") == pages
                for item in record["metadata_provenance"]["source_payloads"]
            )
        else:
            assert source["kind"] == "estimate"
            assert source["source_field"] == "number_of_pages_median"


@pytest.mark.usefixtures("google_books_key")
@respx.mock
@pytest.mark.parametrize("isbn", [ISBN13, ""])
def test_volume_without_identifiers_is_only_an_estimate_for_a_title_query(isbn):
    result, _, _ = _lookup(source_isbn=isbn, ol=[], google=[_google_volume(295)])
    assert result["page_count"] == (None if isbn else 295)
    if not isbn:
        assert result["metadata_provenance"]["fields"]["page_count"]["kind"] == "estimate"
