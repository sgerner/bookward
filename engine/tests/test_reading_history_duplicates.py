from __future__ import annotations

import json
import hashlib
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from auth_helpers import authenticated_headers

from afterword_engine.config import settings
from afterword_engine.database import (
    connect,
    initialize,
    reset_profile_history,
    transaction,
    upsert_setting,
)
from afterword_engine.identity import read_metadata_identity_hash
from afterword_engine.ingestion import read_identity_rows_with_current_verified_work_ids
from afterword_engine.library_export import build_library_export_payload
from afterword_engine.main import app
from afterword_engine import reading_history_duplicates
from afterword_engine.reading_history_duplicates import (
    ActiveLoanConflictError,
    ContentWarningsMergeConflictError,
    CustomListNoteConflictError,
    merge_reading_history_entries,
)


@pytest.fixture()
def database(tmp_path: Path):
    settings.db = str(tmp_path / "duplicates.db")
    initialize()
    with transaction() as con:
        con.execute("DELETE FROM reads")
    return settings.db


def _insert_read(
    con: sqlite3.Connection,
    *,
    title: str,
    author: str,
    rating: float | None = None,
    read_at: str | None = None,
    isbn: str | None = None,
    source: str = "manual",
    review: str = "",
    page_count: int | None = None,
    tags: list[str] | None = None,
    owned: int = 0,
    book_format: str | None = None,
    content_warnings: str | None = None,
    exclude_from_recommendations: int = 0,
    additional_authors: str = "",
    openlibrary_work_id: str = "",
    add_completion: bool = True,
) -> int:
    read_id = int(
        con.execute(
            "INSERT INTO reads("
            "title, author, rating, read_at, isbn, source, review, page_count, "
            "tags, owned, book_format, content_warnings, exclude_from_recommendations, "
            "additional_authors, openlibrary_work_id"
            ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                title,
                author,
                rating,
                read_at,
                isbn,
                source,
                review,
                page_count,
                json.dumps(tags or []),
                owned,
                book_format,
                content_warnings,
                exclude_from_recommendations,
                additional_authors,
                openlibrary_work_id,
            ),
        ).lastrowid
        or 0
    )
    if add_completion:
        con.execute(
            "INSERT INTO read_completions(read_id, read_at, rating, review, source) "
            "VALUES(?,?,?,?,?)",
            (read_id, read_at, rating, review, source),
        )
    return read_id


def _seed_verified_merge_metadata(con, read_id, work_id):
    read = dict(con.execute("SELECT * FROM reads WHERE id=?", (read_id,)).fetchone())
    genres = '["Science fiction"]'
    source = {"provider": "openlibrary", "provider_id": work_id}
    provenance = {"fields": {
        "genres": {**source, "value_sha256": hashlib.sha256(genres.encode()).hexdigest(),
                   "sources": [source]},
        "description": {**source, "kind": "synopsis"},
        "release_date": {**source, "source_field": "first_publish_year",
                         "value_sha256": hashlib.sha256(b"2001-01-01").hexdigest()},
    }}
    evidence = {**source, "kind": "verified_work_id"}
    con.execute(
        "INSERT INTO read_metadata(read_id,verified_work_id,identity_provider,identity_provider_id,"
        "identity_hash,identity_evidence,metadata_provenance,genres,description,description_kind,ddc,lcc,release_date) "
        "VALUES(?,?,'openlibrary',?,?,?,?,?,'Synopsis','synopsis','813.6','PS3552','2001-01-01')",
        (read_id, work_id, work_id, read_metadata_identity_hash(read), json.dumps(evidence),
         json.dumps(provenance), genres),
    )
    for field in ("genres", "description", "release_date"):
        con.execute(
            "INSERT INTO metadata_field_provenance(entity_type,entity_id,field,provider,provider_id,"
            "confidence,source_payload,verified_at) VALUES('read',?,?,'openlibrary',?,1,?,?)",
            (read_id, field, work_id, json.dumps({"field": field}), "2026-01-01 00:00:00"),
        )


def _verified_subjects(con, read_id):
    from afterword_engine.ingestion import attach_verified_read_subjects

    read = dict(con.execute("SELECT * FROM reads WHERE id=?", (read_id,)).fetchone())
    attach_verified_read_subjects(con, [read])
    return read.get("catalog_subjects", [])


def _verified_year(con, read_id):
    from afterword_engine.publication_year_metadata import attach_publication_years

    read = dict(con.execute("SELECT * FROM reads WHERE id=?", (read_id,)).fetchone())
    attach_publication_years(con, [read], [])
    return read['first_publication_year'], read['publication_work_id']


@pytest.mark.parametrize("metadata_on", ["keeper", "absorbed"])
def test_merge_preserves_selected_verified_provenance_and_classification(database, metadata_on):
    work_id = "/works/OL456W"
    with transaction() as con:
        keeper = _insert_read(con, title="One Book", author="A Writer", rating=5, read_at="2025-01-01",
                              openlibrary_work_id=work_id)
        absorbed = _insert_read(con, title="One Book: Edition", author="A Writer", rating=4, read_at="2024-01-01",
                                isbn="9780307474278", openlibrary_work_id=work_id)
        source = keeper if metadata_on == "keeper" else absorbed
        _seed_verified_merge_metadata(con, source, work_id)
        assert _verified_subjects(con, source) == ["Science fiction"]
        assert _verified_year(con, source) == (2001, work_id)
        merge_reading_history_entries(con, keeper_id=keeper, absorbed_ids=[absorbed])
        assert _verified_subjects(con, keeper) == ["Science fiction"]
        assert _verified_year(con, keeper) == (2001, work_id)
        meta = con.execute("SELECT ddc,lcc FROM read_metadata WHERE read_id=?", (keeper,)).fetchone()
        assert tuple(meta) == ("813.6", "PS3552")
        assert [tuple(row) for row in con.execute(
            "SELECT field,provider,provider_id,confidence,verified_at FROM metadata_field_provenance "
            "WHERE entity_type='read' AND entity_id=? ORDER BY field", (keeper,)
        )] == [(field, 'openlibrary', work_id, 1.0, '2026-01-01 00:00:00')
               for field in ('description', 'genres', 'release_date')]


def test_merge_does_not_transfer_conflicting_or_unselected_provenance(database):
    with transaction() as con:
        keeper = _insert_read(con, title="One Book", author="A Writer", rating=5,
                              openlibrary_work_id="/works/OL1W")
        chosen = _insert_read(con, title="One Book: Edition", author="A Writer", rating=4,
                              openlibrary_work_id="/works/OL2W")
        other = _insert_read(con, title="One Book: Other", author="A Writer", rating=3,
                             openlibrary_work_id="/works/OL3W")
        _seed_verified_merge_metadata(con, chosen, "/works/OL2W")
        _seed_verified_merge_metadata(con, other, "/works/OL3W")
        merge_reading_history_entries(con, keeper_id=keeper, absorbed_ids=[chosen, other])
        assert not con.execute("SELECT 1 FROM metadata_field_provenance WHERE entity_type='read' "
                               "AND entity_id=?", (keeper,)).fetchone()
        meta = con.execute("SELECT ddc,lcc FROM read_metadata WHERE read_id=?", (keeper,)).fetchone()
        assert not meta or tuple(meta) == (None, None)


def test_merge_does_not_transfer_provenance_on_identity_override(database):
    with transaction() as con:
        work_id = "/works/OL456W"
        keeper = _insert_read(con, title="One Book", author="A Writer", rating=5,
                              openlibrary_work_id=work_id)
        absorbed = _insert_read(con, title="One Book: Edition", author="A Writer", rating=4,
                                openlibrary_work_id=work_id)
        _seed_verified_merge_metadata(con, keeper, work_id)
        merge_reading_history_entries(con, keeper_id=keeper, absorbed_ids=[absorbed],
                                      overrides={"title": "Different Book"})
        assert not con.execute("SELECT 1 FROM read_metadata WHERE read_id=?", (keeper,)).fetchone()
        assert not con.execute("SELECT 1 FROM metadata_field_provenance WHERE entity_type='read' "
                               "AND entity_id=?", (keeper,)).fetchone()


@pytest.mark.parametrize("mutation", [
    "UPDATE read_metadata SET identity_hash='stale' WHERE read_id=?",
    "UPDATE read_metadata SET identity_provider_id='/works/OL999W' WHERE read_id=?",
    "UPDATE read_metadata SET identity_evidence='{}' WHERE read_id=?",
    "UPDATE read_metadata SET verified_work_id='https://openlibrary.org/works/OL456W' WHERE read_id=?",
])
def test_merge_does_not_transfer_unverified_metadata_evidence(database, mutation):
    work_id = "/works/OL456W"
    with transaction() as con:
        keeper = _insert_read(con, title="One Book", author="A Writer", rating=5, read_at="2024-01-01",
                              openlibrary_work_id=work_id)
        absorbed = _insert_read(con, title="One Book: Edition", author="A Writer", rating=4, read_at="2024-01-01",
                                openlibrary_work_id=work_id)
        _seed_verified_merge_metadata(con, absorbed, work_id)
        con.execute(mutation, (absorbed,))
        merge_reading_history_entries(con, keeper_id=keeper, absorbed_ids=[absorbed])
        assert not con.execute("SELECT 1 FROM metadata_field_provenance WHERE entity_type='read' "
                               "AND entity_id=?", (keeper,)).fetchone()
        meta = con.execute("SELECT ddc,lcc FROM read_metadata WHERE read_id=?", (keeper,)).fetchone()
        assert not meta or tuple(meta) == (None, None)
        if "identity_hash=" in mutation:
            assert _verified_year(con, keeper) == (None, None)


@pytest.mark.parametrize("primary,mixed", [
    ("openlibrary", False), ("google_books", False),
    ("openlibrary", True), ("google_books", True),
])
def test_merge_preserves_isbn_subjects_without_a_projected_work_key(database, primary, mixed):
    from afterword_engine.isbn import isbn_parts

    work_id, isbn = "/works/OL456W", "9780307474278"
    ids = {"openlibrary": work_id, "google_books": "verified-volume"}
    with transaction() as con:
        keeper = _insert_read(con, title="One Book", author="A Writer", rating=5, isbn=isbn)
        absorbed = _insert_read(con, title="One Book: Edition", author="A Writer", rating=4, isbn=isbn)
        _seed_verified_merge_metadata(con, absorbed, work_id)
        providers = list(ids) if mixed else [primary]
        evidence = {
            "provider": primary, "provider_id": ids[primary], "kind": "isbn_record",
            "isbn_sha256": hashlib.sha256("|".join(isbn_parts(isbn)).encode()).hexdigest(),
        }
        field = {
            "sources": [{"provider": p, "provider_id": ids[p]} for p in providers],
            "value_sha256": hashlib.sha256(b'["Science fiction"]').hexdigest(),
        }
        con.execute(
            "UPDATE read_metadata SET verified_work_id=?,identity_provider=?,identity_provider_id=?,"
            "identity_evidence=?,metadata_provenance=? WHERE read_id=?",
            (work_id if primary == "openlibrary" else "", primary, ids[primary],
             json.dumps(evidence), json.dumps({"fields": {"genres": field}}), absorbed),
        )
        con.execute("DELETE FROM metadata_field_provenance WHERE entity_type='read' AND entity_id=?", (absorbed,))
        con.executemany(
            "INSERT INTO metadata_field_provenance(entity_type,entity_id,field,provider,provider_id,confidence) "
            "VALUES('read',?,'genres',?,?,1)",
            [(absorbed, p, ids[p]) for p in providers],
        )
        assert _verified_subjects(con, absorbed) == ["Science fiction"]
        merge_reading_history_entries(con, keeper_id=keeper, absorbed_ids=[absorbed])
        assert _verified_subjects(con, keeper) == ["Science fiction"]
        assert {r[0] for r in con.execute(
            "SELECT provider FROM metadata_field_provenance WHERE entity_type='read' AND entity_id=?", (keeper,)
        )} == set(providers)


@pytest.mark.parametrize("source", ["keeper", "absorbed"])
def test_merge_preserves_current_classification_without_description_evidence(database, source):
    isbn = "9780307474278"
    with transaction() as con:
        keeper = _insert_read(con, title="One Book", author="A Writer", rating=5,
                              isbn=None if source == "keeper" else isbn)
        absorbed = _insert_read(con, title="One Book: Edition", author="A Writer", rating=4, isbn=isbn)
        source_id = keeper if source == "keeper" else absorbed
        row = dict(con.execute("SELECT * FROM reads WHERE id=?", (source_id,)).fetchone())
        # Classification-only writes from the work identity job have no field evidence.
        con.execute(
            "INSERT INTO read_metadata(read_id,verified_work_id,identity_provider,identity_provider_id,"
            "identity_hash,ddc,lcc) VALUES(?,'','','',?,'813.6','PS3552')",
            (source_id, read_metadata_identity_hash(row)),
        )
        merge_reading_history_entries(con, keeper_id=keeper, absorbed_ids=[absorbed])
        meta = con.execute("SELECT ddc,lcc FROM read_metadata WHERE read_id=?", (keeper,)).fetchone()
        assert tuple(meta) == ("813.6", "PS3552")


def test_merge_combines_keeper_classification_and_verified_work_subjects(database):
    work_id = "/works/OL456W"
    with transaction() as con:
        keeper = _insert_read(con, title="One Book", author="A Writer", rating=5,
                              isbn="9780061120084", openlibrary_work_id=work_id)
        absorbed = _insert_read(con, title="One Book: Edition", author="A Writer", rating=4,
                                isbn="9780307474278", openlibrary_work_id=work_id)
        row = dict(con.execute("SELECT * FROM reads WHERE id=?", (keeper,)).fetchone())
        con.execute(
            "INSERT INTO read_metadata(read_id,verified_work_id,identity_provider,identity_provider_id,"
            "identity_hash,ddc,lcc) VALUES(?,?,'openlibrary',?,?,'823.9','PR6001')",
            (keeper, work_id, work_id, read_metadata_identity_hash(row)),
        )
        _seed_verified_merge_metadata(con, absorbed, work_id)
        merge_reading_history_entries(con, keeper_id=keeper, absorbed_ids=[absorbed])
        assert _verified_subjects(con, keeper) == ["Science fiction"]
        meta = con.execute("SELECT ddc,lcc FROM read_metadata WHERE read_id=?", (keeper,)).fetchone()
        assert tuple(meta) == ("823.9", "PR6001")


@pytest.mark.parametrize("keeper_isbn", [None, "9780061120084"])
def test_merge_does_not_reverify_unlinked_isbn_only_metadata(database, keeper_isbn):
    from afterword_engine.isbn import isbn_parts

    isbn, work_id = "9780307474278", "/works/OL456W"
    with transaction() as con:
        keeper = _insert_read(con, title="One Book", author="A Writer", rating=5, isbn=keeper_isbn,
                              read_at="2025-01-01")
        absorbed = _insert_read(con, title="One Book: Edition", author="A Writer", rating=4, isbn=isbn,
                                read_at="2024-01-01")
        _seed_verified_merge_metadata(con, absorbed, work_id)
        evidence = {
            "provider": "openlibrary", "provider_id": work_id, "kind": "isbn_record",
            "isbn_sha256": hashlib.sha256("|".join(isbn_parts(isbn)).encode()).hexdigest(),
        }
        con.execute("UPDATE read_metadata SET identity_evidence=? WHERE read_id=?",
                    (json.dumps(evidence), absorbed))
        assert _verified_year(con, absorbed) == (2001, work_id)
        merge_reading_history_entries(con, keeper_id=keeper, absorbed_ids=[absorbed])
        assert _verified_subjects(con, keeper) == []
        assert _verified_year(con, keeper) == (None, None)
        assert not con.execute("SELECT 1 FROM read_metadata WHERE read_id=?", (keeper,)).fetchone()


@pytest.mark.parametrize("with_own_metadata", [True, False])
def test_classification_can_come_from_a_separate_linked_edition_row(database, with_own_metadata):
    isbn, work_id = "9780307474278", "/works/OL456W"
    with transaction() as con:
        keeper = _insert_read(con, title="One Book", author="A Writer", rating=5, isbn=isbn,
                              openlibrary_work_id=work_id)
        metadata = keeper if with_own_metadata else _insert_read(
            con, title="One Book: Edition", author="A Writer", rating=4, isbn=isbn,
            openlibrary_work_id=work_id,
        )
        _seed_verified_merge_metadata(con, metadata, work_id)
        con.execute("UPDATE read_metadata SET ddc=NULL WHERE read_id=?", (metadata,))
        codes = _insert_read(con, title="One Book: Reprint", author="A Writer", rating=4, isbn=isbn)
        read = dict(con.execute("SELECT * FROM reads WHERE id=?", (codes,)).fetchone())
        con.execute("INSERT INTO read_metadata(read_id,verified_work_id,identity_hash,ddc,lcc) "
                    "VALUES(?,'',?,'823.9','PR6001')", (codes, read_metadata_identity_hash(read)))
        absorbed = [codes] if with_own_metadata else [metadata, codes]
        merge_reading_history_entries(con, keeper_id=keeper, absorbed_ids=absorbed)
        meta = con.execute("SELECT ddc,lcc FROM read_metadata WHERE read_id=?", (keeper,)).fetchone()
        assert tuple(meta) == ("823.9", "PS3552")
        assert _verified_subjects(con, keeper) == ["Science fiction"]


@pytest.mark.parametrize("swap", [True, False])
@pytest.mark.parametrize("unverified_attempt", [True, False])
def test_equivalent_isbns_preserve_codes_without_rewriting_an_isbn_lookup(swap, unverified_attempt, database):
    from afterword_engine.ingestion import ExistingReadReconciler, _persist_read_metadata_attempt
    from afterword_engine.isbn import isbn_parts

    short, long = "0307474275", "9780307474278"
    keeper_isbn, source_isbn = (short, long) if swap else (long, short)
    work_id = "/works/OL456W"
    with transaction() as con:
        keeper = _insert_read(con, title="One Book", author="A Writer", rating=5, isbn=keeper_isbn)
        con.execute("UPDATE reads SET additional_authors='Original Contributor' WHERE id=?", (keeper,))
        absorbed = _insert_read(con, title="One Book: Edition", author="A Writer", rating=4, isbn=source_isbn)
        _seed_verified_merge_metadata(con, absorbed, work_id)
        evidence = {
            "provider": "openlibrary", "provider_id": work_id, "kind": "isbn_record",
            "isbn_sha256": hashlib.sha256("|".join(isbn_parts(source_isbn)).encode()).hexdigest(),
        }
        con.execute("UPDATE read_metadata SET identity_evidence=? WHERE read_id=?",
                    (json.dumps(evidence), absorbed))
        assert _verified_subjects(con, absorbed) == ["Science fiction"]
        merge_reading_history_entries(con, keeper_id=keeper, absorbed_ids=[absorbed])
        row = dict(con.execute("SELECT * FROM reads WHERE id=?", (keeper,)).fetchone())
        meta = con.execute("SELECT * FROM read_metadata WHERE read_id=?", (keeper,)).fetchone()
        assert meta is not None and meta["identity_hash"] == read_metadata_identity_hash(row)
        assert (meta["ddc"], meta["lcc"]) == ("813.6", "PS3552")
        assert (meta["verified_work_id"], meta["identity_evidence"]) == ("", "{}")
        assert _verified_subjects(con, keeper) == []
    if unverified_attempt:
        _persist_read_metadata_attempt(
            row, {}, {}, "", "", "", {"attempt_status": "no_verified_record", "source_payloads": []},
            "", "", [], [], [], "", "", "", "2026-12-01T12:00:00+00:00",
        )
    with transaction() as con:
        if unverified_attempt:
            assert con.execute(
                "SELECT metadata_checked_at FROM read_metadata WHERE read_id=?", (keeper,),
            ).fetchone()[0]
        ExistingReadReconciler(con).upsert_import_batch([
            ("One Book", "A Writer", "Updated Contributor", 5, None, keeper_isbn, "goodreads_csv")
        ])
        assert con.execute("SELECT additional_authors FROM reads WHERE id=?", (keeper,)).fetchone()[0] == "Updated Contributor"
        codes = con.execute(
            "SELECT ddc,lcc,metadata_checked_at,metadata_provenance,identity_hash "
            "FROM read_metadata WHERE read_id=?", (keeper,),
        ).fetchone()
        assert codes is not None and tuple(codes) == ("813.6", "PS3552", None, "{}", read_metadata_identity_hash(row))
        assert _verified_subjects(con, keeper) == []


def test_stale_metadata_cannot_become_current_by_matching_our_destination(database):
    work_id = "/works/OL456W"
    with transaction() as con:
        keeper = _insert_read(con, title="One Book", author="A Writer", rating=5,
                              openlibrary_work_id=work_id, read_at="2025-01-01")
        absorbed = _insert_read(con, title="One Book: Edition", author="A Writer", rating=4,
                                openlibrary_work_id=work_id, read_at="2024-01-01")
        _seed_verified_merge_metadata(con, absorbed, work_id)
        row = dict(con.execute("SELECT * FROM reads WHERE id=?", (keeper,)).fetchone())
        con.execute("UPDATE read_metadata SET identity_hash=? WHERE read_id=?",
                    (read_metadata_identity_hash(row), absorbed))
        merge_reading_history_entries(con, keeper_id=keeper, absorbed_ids=[absorbed])
        assert _verified_year(con, keeper) == (None, None)
        assert _verified_subjects(con, keeper) == []
        assert not con.execute("SELECT 1 FROM read_metadata WHERE read_id=?", (keeper,)).fetchone()


def test_merge_preserves_existing_conflicting_ledger_row(database):
    work_id = "/works/OL456W"
    with transaction() as con:
        keeper = _insert_read(con, title="One Book", author="A Writer", rating=5,
                              openlibrary_work_id=work_id)
        absorbed = _insert_read(con, title="One Book: Edition", author="A Writer", rating=4,
                                openlibrary_work_id=work_id)
        _seed_verified_merge_metadata(con, absorbed, work_id)
        con.execute("INSERT INTO metadata_field_provenance(entity_type,entity_id,field,provider,"
                    "provider_id,confidence,source_payload) VALUES('read',?,'genres','openlibrary',?,0.5,?)",
                    (keeper, work_id, '{"existing":true}'))
        merge_reading_history_entries(con, keeper_id=keeper, absorbed_ids=[absorbed])
        row = con.execute("SELECT confidence,source_payload FROM metadata_field_provenance "
                          "WHERE entity_type='read' AND entity_id=? AND field='genres'", (keeper,)).fetchone()
        assert tuple(row) == (0.5, '{"existing":true}')
        assert _verified_subjects(con, keeper) == []


def test_merge_rolls_back_metadata_evidence_with_the_transaction(database):
    work_id = "/works/OL456W"
    with transaction() as con:
        keeper = _insert_read(con, title="One Book", author="A Writer", rating=5,
                              openlibrary_work_id=work_id)
        absorbed = _insert_read(con, title="One Book: Edition", author="A Writer", rating=4,
                                openlibrary_work_id=work_id)
        _seed_verified_merge_metadata(con, absorbed, work_id)
    with pytest.raises(RuntimeError, match="rollback"):
        with transaction() as con:
            merge_reading_history_entries(con, keeper_id=keeper, absorbed_ids=[absorbed])
            raise RuntimeError("rollback")
    with connect() as con:
        assert _verified_subjects(con, absorbed) == ["Science fiction"]
        assert not con.execute("SELECT 1 FROM read_metadata WHERE read_id=?", (keeper,)).fetchone()


@pytest.mark.parametrize("shared_isbn", [False, True])
def test_merge_requires_strong_link_before_transfer_to_keeper_without_work_id(database, shared_isbn):
    work_id = "/works/OL456W"
    with transaction() as con:
        keeper = _insert_read(con, title="One Book", author="A Writer", rating=5,
                              isbn="9780307474278" if shared_isbn else None)
        absorbed = _insert_read(con, title="One Book: Edition", author="A Writer", rating=4,
                                isbn="9780307474278", openlibrary_work_id=work_id)
        _seed_verified_merge_metadata(con, absorbed, work_id)
        merge_reading_history_entries(con, keeper_id=keeper, absorbed_ids=[absorbed])
        assert _verified_subjects(con, keeper) == (["Science fiction"] if shared_isbn else [])
        meta = con.execute("SELECT ddc,lcc FROM read_metadata WHERE read_id=?", (keeper,)).fetchone()
        if shared_isbn:
            assert tuple(meta) == ("813.6", "PS3552")
        else:
            assert meta is None


def test_merge_transfers_only_the_selected_metadata_sources(database):
    work_id = "/works/OL456W"
    with transaction() as con:
        keeper = _insert_read(con, title="One Book", author="A Writer", rating=5,
                              openlibrary_work_id=work_id)
        absorbed = _insert_read(con, title="One Book: Edition", author="A Writer", rating=4,
                                isbn="9780307474278", openlibrary_work_id=work_id)
        _seed_verified_merge_metadata(con, keeper, work_id)
        _seed_verified_merge_metadata(con, absorbed, work_id)
        con.execute("UPDATE metadata_field_provenance SET source_payload='other source' "
                    "WHERE entity_type='read' AND entity_id=?", (absorbed,))
        con.execute("INSERT INTO metadata_field_provenance(entity_type,entity_id,field,provider,provider_id,"
                    "confidence,source_payload) VALUES('read',?,'cover_url','openlibrary',?,1,'stray')",
                    (keeper, work_id))
        merge_reading_history_entries(con, keeper_id=keeper, absorbed_ids=[absorbed])
        ledger = [tuple(row) for row in con.execute(
            "SELECT field,source_payload FROM metadata_field_provenance "
            "WHERE entity_type='read' AND entity_id=? ORDER BY field", (keeper,))]
        assert ledger == [('description', '{"field": "description"}'), ('genres', '{"field": "genres"}'),
                          ('release_date', '{"field": "release_date"}')]


def test_merge_does_not_move_classification_from_a_different_edition(database):
    work_id = "/works/OL456W"
    with transaction() as con:
        keeper = _insert_read(con, title="One Book", author="A Writer", rating=5,
                              isbn="9780061120084", openlibrary_work_id=work_id)
        absorbed = _insert_read(con, title="One Book: Edition", author="A Writer", rating=4,
                                isbn="9780307474278", openlibrary_work_id=work_id)
        _seed_verified_merge_metadata(con, absorbed, work_id)
        merge_reading_history_entries(con, keeper_id=keeper, absorbed_ids=[absorbed])
        assert _verified_subjects(con, keeper) == ["Science fiction"]
        meta = con.execute("SELECT ddc,lcc FROM read_metadata WHERE read_id=?", (keeper,)).fetchone()
        assert tuple(meta) == (None, None)


def test_merge_drops_conflicting_keeper_classification_and_does_not_promote_on_reenrich(database):
    from afterword_engine.ingestion import _persist_read_metadata_attempt

    with transaction() as con:
        keeper = _insert_read(con, title="One Book", author="A Writer", rating=5, read_at="2025-01-01")
        absorbed = _insert_read(
            con,
            title="One Book: Edition",
            author="A Writer",
            rating=4,
            read_at="2024-01-01",
            openlibrary_work_id="/works/OL2W",
        )
        keeper_row = dict(con.execute("SELECT * FROM reads WHERE id=?", (keeper,)).fetchone())
        con.execute(
            "INSERT INTO read_metadata(read_id,verified_work_id,identity_provider,identity_provider_id,"
            "identity_hash,ddc,lcc) VALUES(?,?,'openlibrary',?,?,'891.853','PG7158')",
            (keeper, "/works/OL1W", "/works/OL1W", read_metadata_identity_hash(keeper_row)),
        )
        merge_reading_history_entries(con, keeper_id=keeper, absorbed_ids=[absorbed])
        merged_row = dict(con.execute("SELECT * FROM reads WHERE id=?", (keeper,)).fetchone())
        assert merged_row["openlibrary_work_id"] == "/works/OL2W"
        assert con.execute("SELECT 1 FROM read_metadata WHERE read_id=?", (keeper,)).fetchone() is None

    _persist_read_metadata_attempt(
        merged_row,
        {},
        {"provider": "openlibrary", "provider_id": "/works/OL2W", "kind": "verified_work_id"},
        "/works/OL2W",
        "openlibrary",
        "/works/OL2W",
        {"attempt_status": "verified", "fields": {}, "source_payloads": []},
        "",
        "",
        [],
        [],
        [],
        "",
        "",
        "",
        "2026-12-01T12:00:00+00:00",
        ddc="",
        lcc="",
    )

    with connect() as con:
        meta = con.execute(
            "SELECT verified_work_id, ddc, lcc FROM read_metadata WHERE read_id=?",
            (keeper,),
        ).fetchone()
        assert meta is not None
        assert meta["verified_work_id"] == "/works/OL2W"
        assert not meta["ddc"]
        assert not meta["lcc"]


@pytest.mark.parametrize("conflict_source", ["verified_work_id", "openlibrary_work_id"])
def test_merge_skips_conflicting_work_classification_from_shared_isbn_absorbed(
    database, conflict_source
):
    isbn = "9780307474278"
    with transaction() as con:
        if conflict_source == "verified_work_id":
            keeper = _insert_read(
                con,
                title="One Book",
                author="A Writer",
                rating=5,
                isbn=isbn,
                openlibrary_work_id="/works/OL2W",
            )
            conflicting = _insert_read(
                con,
                title="One Book: Edition",
                author="A Writer",
                rating=4,
                isbn=isbn,
            )
            conflicting_row = dict(con.execute("SELECT * FROM reads WHERE id=?", (conflicting,)).fetchone())
            con.execute(
                "INSERT INTO read_metadata(read_id,verified_work_id,identity_provider,identity_provider_id,"
                "identity_hash,ddc,lcc) VALUES(?,?,'openlibrary',?,?,'891.853','PG7158')",
                (conflicting, "/works/OL1W", "/works/OL1W", read_metadata_identity_hash(conflicting_row)),
            )
            absorbed_ids = [conflicting]
        else:
            keeper = _insert_read(
                con,
                title="One Book",
                author="A Writer",
                rating=5,
                isbn=isbn,
            )
            winning = _insert_read(
                con,
                title="One Book: Edition",
                author="A Writer",
                rating=4,
                isbn=isbn,
                openlibrary_work_id="/works/OL2W",
            )
            conflicting = _insert_read(
                con,
                title="One Book: Other Print",
                author="A Writer",
                rating=3,
                isbn=isbn,
                openlibrary_work_id="/works/OL3W",
            )
            conflicting_row = dict(con.execute("SELECT * FROM reads WHERE id=?", (conflicting,)).fetchone())
            con.execute(
                "INSERT INTO read_metadata(read_id,verified_work_id,identity_hash,ddc,lcc) "
                "VALUES(?,'',?,'891.853','PG7158')",
                (conflicting, read_metadata_identity_hash(conflicting_row)),
            )
            absorbed_ids = [winning, conflicting]

        merge_reading_history_entries(con, keeper_id=keeper, absorbed_ids=absorbed_ids)
        merged_row = dict(con.execute("SELECT * FROM reads WHERE id=?", (keeper,)).fetchone())
        assert merged_row["openlibrary_work_id"] == "/works/OL2W"
        assert con.execute("SELECT 1 FROM read_metadata WHERE read_id=?", (keeper,)).fetchone() is None


def test_duplicate_scan_empty_when_no_duplicates(database):
    headers = authenticated_headers()
    client = TestClient(app, headers=headers)
    with transaction() as con:
        _insert_read(con, title="Dune", author="Frank Herbert", rating=5)
        _insert_read(con, title="Left Hand of Darkness", author="Ursula K. Le Guin", rating=5)

    resp = client.get("/api/reading-history/duplicates")
    assert resp.status_code == 200
    body = resp.json()
    assert body["groups"] == []
    assert body["total_groups"] == 0
    assert body["dismissed_pairs_count"] == 0


def test_duplicate_scan_detects_isbn_work_id_exact_and_two_sided_subtitles(database):
    headers = authenticated_headers()
    client = TestClient(app, headers=headers)
    with transaction() as con:
        # 1. Matching ISBN across different titles/editions
        isbn_a = _insert_read(
            con,
            title="The Fifth Season",
            author="N. K. Jemisin",
            isbn="9780316229296",
            rating=5,
            read_at="2025-02-01",
        )
        isbn_b = _insert_read(
            con,
            title="Fifth Season (Broken Earth)",
            author="N.K. Jemisin",
            isbn="0316229296",
            rating=None,
            read_at="2024-01-01",
        )

        # 2. Matching verified work ID in read_metadata
        work_a = _insert_read(
            con,
            title="Piranesi",
            author="Susanna Clarke",
            rating=4.5,
            read_at="2025-05-01",
        )
        work_b = _insert_read(
            con,
            title="Piranesi Deluxe Edition",
            author="S. Clarke",
            rating=None,
        )
        for rid, title, author in (
            (work_a, "Piranesi", "Susanna Clarke"),
            (work_b, "Piranesi Deluxe Edition", "S. Clarke"),
        ):
            id_hash = read_metadata_identity_hash(
                {"title": title, "author": author, "isbn": None}
            )
            con.execute(
                "INSERT INTO read_metadata(read_id, verified_work_id, identity_provider, "
                "identity_provider_id, identity_hash) VALUES(?,?,?,?,?)",
                (rid, "OL2163649W", "openlibrary", "OL2163649W", id_hash),
            )

        # 3. Two-sided subtitled editions kept separate by WorkIdentityIndex at import time
        sub_a = _insert_read(
            con,
            title="Mistborn: The Final Empire",
            author="Brandon Sanderson",
            rating=4,
            review="Great overview",
            read_at="2025-03-10",
        )
        sub_b = _insert_read(
            con,
            title="Mistborn: 10th Anniversary Edition",
            author="Brandon Sanderson",
            rating=None,
            read_at="2024-02-10",
        )

        # 4. Unrelated book should not appear in any group
        _insert_read(con, title="Project Hail Mary", author="Andy Weir", rating=5)

    resp = client.get("/api/reading-history/duplicates")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total_groups"] == 3

    by_ids = {
        frozenset(r["id"] for r in group["reads"]): group for group in body["groups"]
    }
    assert frozenset({isbn_a, isbn_b}) in by_ids
    assert by_ids[frozenset({isbn_a, isbn_b})]["match_reason"] == "isbn"
    assert by_ids[frozenset({isbn_a, isbn_b})]["default_keeper_id"] == isbn_a

    assert frozenset({work_a, work_b}) in by_ids
    assert by_ids[frozenset({work_a, work_b})]["match_reason"] == "verified_work_id"
    assert by_ids[frozenset({work_a, work_b})]["default_keeper_id"] == work_a

    assert frozenset({sub_a, sub_b}) in by_ids
    assert by_ids[frozenset({sub_a, sub_b})]["match_reason"] == "subtitle_variant"
    assert by_ids[frozenset({sub_a, sub_b})]["default_keeper_id"] == sub_a


def test_dismiss_duplicate_pair_persists_in_settings(database):
    headers = authenticated_headers()
    client = TestClient(app, headers=headers)
    with transaction() as con:
        r1 = _insert_read(
            con,
            title="Mistborn: The Final Empire",
            author="Brandon Sanderson",
            rating=5,
        )
        r2 = _insert_read(
            con,
            title="Mistborn: Boxed Set",
            author="Brandon Sanderson",
            rating=4,
        )

    scan1 = client.get("/api/reading-history/duplicates")
    assert scan1.status_code == 200
    assert scan1.json()["total_groups"] == 1

    dismiss_resp = client.post(
        "/api/reading-history/duplicates/dismiss",
        json={"read_ids": [r1, r2]},
    )
    assert dismiss_resp.status_code == 200
    assert dismiss_resp.json()["dismissed"] is True
    assert dismiss_resp.json()["dismissed_pairs_count"] == 1

    # Persisted in settings table and excluded from subsequent scans
    scan2 = client.get("/api/reading-history/duplicates")
    assert scan2.status_code == 200
    assert scan2.json()["total_groups"] == 0
    assert scan2.json()["dismissed_pairs_count"] == 1

    # include_dismissed=true still reveals it
    scan_all = client.get("/api/reading-history/duplicates?include_dismissed=true")
    assert scan_all.status_code == 200
    assert scan_all.json()["total_groups"] == 1


def test_atomic_merge_preserves_all_eight_child_tables_and_updates_export(database):
    headers = authenticated_headers()
    client = TestClient(app, headers=headers)
    with transaction() as con:
        keeper_id = _insert_read(
            con,
            title="The Name of the Wind",
            author="Patrick Rothfuss",
            rating=4,
            read_at="2023-06-01",
            isbn=None,
            page_count=None,
            tags=["fantasy", "favorites"],
            owned=0,
            book_format=None,
            content_warnings="violence",
        )
        absorbed_id = _insert_read(
            con,
            title="The Name of the Wind: 10th Anniversary Edition",
            author="Patrick Rothfuss",
            rating=5,
            read_at="2025-07-15",
            isbn=None,
            page_count=662,
            tags=["favorites", "re-read"],
            owned=1,
            book_format="hardcover",
            content_warnings="grief",
            review="Even better on reread",
        )
        # Add an exact duplicate completion on absorbed to verify deduplication
        con.execute(
            "INSERT INTO read_completions(read_id, read_at, rating, review, source) "
            "VALUES(?,?,?,?,?)",
            (absorbed_id, "2023-06-01", 4, "", "manual"),
        )

        # 2. book_quotes (1 unique on keeper, 1 duplicate + 1 unique on absorbed)
        con.execute(
            "INSERT INTO book_quotes(read_id, quote_text, location_type, location_value, note) "
            "VALUES(?,?,?,?,?)",
            (keeper_id, "Words are pale shadows of forgotten names.", "page", "12", ""),
        )
        con.execute(
            "INSERT INTO book_quotes(read_id, quote_text, location_type, location_value, note) "
            "VALUES(?,?,?,?,?)",
            (absorbed_id, "Words are pale shadows of forgotten names.", "page", "12", "Great line"),
        )
        con.execute(
            "INSERT INTO book_quotes(read_id, quote_text, location_type, location_value, note) "
            "VALUES(?,?,?,?,?)",
            (absorbed_id, "It was a silence of three parts.", "page", "1", "Opening"),
        )

        # 3. custom_list_items (shared list + distinct list)
        shared_list_id = int(
            con.execute(
                "INSERT INTO custom_lists(name, description) VALUES('All-Time Favorites', '')"
            ).lastrowid
            or 0
        )
        other_list_id = int(
            con.execute(
                "INSERT INTO custom_lists(name, description) VALUES('Long Books', '')"
            ).lastrowid
            or 0
        )
        con.execute(
            "INSERT INTO custom_list_items(list_id, read_id, position, note) VALUES(?,?,1,?)",
            (shared_list_id, keeper_id, "Keeper note"),
        )
        con.execute(
            "INSERT INTO custom_list_items(list_id, read_id, position, note) VALUES(?,?,2,?)",
            (shared_list_id, absorbed_id, "Absorbed note"),
        )
        con.execute(
            "INSERT INTO custom_list_items(list_id, read_id, position, note) VALUES(?,?,1,?)",
            (other_list_id, absorbed_id, "Chunky book"),
        )

        # 4. book_loans (1 active on keeper, 1 returned on absorbed -> valid!)
        con.execute(
            "INSERT INTO book_loans(read_id, direction, counterparty, loaned_at, returned_at) "
            "VALUES(?,?,?,?,NULL)",
            (keeper_id, "lent", "Alice", "2025-08-01"),
        )
        con.execute(
            "INSERT INTO book_loans(read_id, direction, counterparty, loaned_at, returned_at) "
            "VALUES(?,?,?,?,?)",
            (absorbed_id, "lent", "Bob", "2024-01-01", "2024-02-01"),
        )

        # 5. reading_challenge_prompts
        challenge_id = int(
            con.execute(
                "INSERT INTO reading_challenges(title, year) VALUES('2025 Challenge', '2025')"
            ).lastrowid
            or 0
        )
        prompt_id = int(
            con.execute(
                "INSERT INTO reading_challenge_prompts(challenge_id, title, position, read_id) "
                "VALUES(?,?,0,?)",
                (challenge_id, "A 600+ page book", absorbed_id),
            ).lastrowid
            or 0
        )

        # 6. recommendation_outcomes
        cand_id = int(
            con.execute(
                "INSERT INTO candidates(title, author, normalized_key) VALUES('Test Cand','Auth','test|auth')"
            ).lastrowid
            or 0
        )
        run_id = "run-merge-test"
        con.execute(
            "INSERT INTO recommendation_runs(id, policy, policy_version, candidate_count) "
            "VALUES(?, 'default', '1', 1)",
            (run_id,),
        )
        imp_id = int(
            con.execute(
                "INSERT INTO recommendation_impressions(run_id, candidate_id, rank, score, propensity) "
                "VALUES(?,?, 1, 80.0, 1.0)",
                (run_id, cand_id),
            ).lastrowid
            or 0
        )
        ev_id = int(
            con.execute(
                "INSERT INTO recommendation_events(event_key, candidate_id, event_type, source) "
                "VALUES('read:merge:test', ?, 'read', 'manual')",
                (cand_id,),
            ).lastrowid
            or 0
        )
        outcome_id = int(
            con.execute(
                "INSERT INTO recommendation_outcomes(impression_id, event_id, read_id, label, label_kind, confidence) "
                "VALUES(?,?,?,1.0,'explicit_rating',0.9)",
                (imp_id, ev_id, absorbed_id),
            ).lastrowid
            or 0
        )

        # 7. association_evidence (1 conflicting + 1 non-conflicting)
        con.execute(
            "INSERT INTO association_evidence(provider, seed_read_id, candidate_id, external_id) "
            "VALUES('openlibrary', ?, ?, 'ext-shared')",
            (keeper_id, cand_id),
        )
        con.execute(
            "INSERT INTO association_evidence(provider, seed_read_id, candidate_id, external_id) "
            "VALUES('openlibrary', ?, ?, 'ext-shared')",
            (absorbed_id, cand_id),
        )
        con.execute(
            "INSERT INTO association_evidence(provider, seed_read_id, candidate_id, external_id) "
            "VALUES('openlibrary', ?, ?, 'ext-unique')",
            (absorbed_id, cand_id),
        )

        # 8. read_metadata (absent on keeper, present on absorbed)
        # The cache belongs to the absorbed edition before the merge.
        id_hash = read_metadata_identity_hash(
            dict(con.execute("SELECT * FROM reads WHERE id=?", (absorbed_id,)).fetchone())
        )
        con.execute(
            "INSERT INTO read_metadata(read_id, verified_work_id, identity_provider, "
            "identity_provider_id, identity_hash, description) "
            "VALUES(?, 'OL5735363W', 'openlibrary', 'OL5735363W', ?, 'Kvothe story')",
            (absorbed_id, id_hash),
        )

        # 9. embeddings for absorbed read (should be deleted)
        con.execute(
            "INSERT INTO embeddings(entity_type, entity_id, backend, model, vector, dimensions, content_hash) "
            "VALUES('read', ?, 'local', 'hashing-768', X'0001', 1, 'hash1')",
            (absorbed_id,),
        )

    merge_resp = client.post(
        "/api/reading-history/merge",
        json={
            "keeper_id": keeper_id,
            "absorbed_ids": [absorbed_id],
        },
    )
    assert merge_resp.status_code == 200, merge_resp.text
    payload = merge_resp.json()
    assert payload["merged"]["id"] == keeper_id
    assert payload["absorbed_ids"] == [absorbed_id]
    assert payload["merged"]["owned"] is True
    assert payload["merged"]["book_format"] == "print"
    assert set(payload["merged"]["tags"]) == {"fantasy", "favorites", "re-read"}
    assert "violence" in (payload["merged"]["content_warnings"] or "")
    assert "grief" in (payload["merged"]["content_warnings"] or "")
    # Newest completion (2025-07-15, rating 5, review) synced to keeper
    assert payload["merged"]["rating"] == 5
    assert payload["merged"]["read_at"] == "2025-07-15"
    assert payload["merged"]["review"] == "Even better on reread"
    assert len(payload["merged"]["completions"]) == 2
    assert payload["job_id"]

    with connect() as con:
        # Absorbed row deleted
        assert con.execute("SELECT 1 FROM reads WHERE id=?", (absorbed_id,)).fetchone() is None
        # Page count inherited
        assert con.execute("SELECT page_count FROM reads WHERE id=?", (keeper_id,)).fetchone()["page_count"] == 662
        # Quotes: 2 total, merged note on deduplicated quote
        quotes = con.execute(
            "SELECT quote_text, note FROM book_quotes WHERE read_id=? ORDER BY id ASC",
            (keeper_id,),
        ).fetchall()
        assert len(quotes) == 2
        assert quotes[0]["note"] == "Great line"
        # Custom list items: 2 total, shared list has merged notes
        list_items = {
            int(r["list_id"]): r["note"]
            for r in con.execute(
                "SELECT list_id, note FROM custom_list_items WHERE read_id=?",
                (keeper_id,),
            ).fetchall()
        }
        assert set(list_items.keys()) == {shared_list_id, other_list_id}
        assert "Keeper note" in list_items[shared_list_id]
        assert "Absorbed note" in list_items[shared_list_id]
        # Loans: both loans now on keeper
        loans = con.execute(
            "SELECT counterparty, returned_at FROM book_loans WHERE read_id=?",
            (keeper_id,),
        ).fetchall()
        assert len(loans) == 2
        # Challenge prompt re-pointed
        prompt = con.execute(
            "SELECT read_id FROM reading_challenge_prompts WHERE id=?",
            (prompt_id,),
        ).fetchone()
        assert int(prompt["read_id"]) == keeper_id
        # Recommendation outcome re-pointed
        outcome = con.execute(
            "SELECT read_id FROM recommendation_outcomes WHERE id=?",
            (outcome_id,),
        ).fetchone()
        assert int(outcome["read_id"]) == keeper_id
        # Association evidence: 2 rows (ext-shared + ext-unique) on keeper, 0 on absorbed
        ev_rows = con.execute(
            "SELECT external_id FROM association_evidence WHERE seed_read_id=? ORDER BY external_id",
            (keeper_id,),
        ).fetchall()
        assert [r["external_id"] for r in ev_rows] == ["ext-shared", "ext-unique"]
        # read_metadata copied to keeper (title/author/isbn unchanged so trigger didn't clear it)
        meta = con.execute(
            "SELECT verified_work_id, description FROM read_metadata WHERE read_id=?",
            (keeper_id,),
        ).fetchone()
        assert meta is not None
        assert meta["verified_work_id"] == "OL5735363W"
        # Stale absorbed embedding removed
        emb = con.execute(
            "SELECT 1 FROM embeddings WHERE entity_type='read' AND entity_id=?",
            (absorbed_id,),
        ).fetchone()
        assert emb is None

    # Library export reflects single merged book with both completions and both quotes
    export_data = build_library_export_payload()
    assert len(export_data["reads"]) == 1
    assert export_data["reads"][0]["title"] == "The Name of the Wind"
    assert len(export_data["reads"][0]["completions"]) == 2
    assert len(export_data["reads"][0]["quotes"]) == 2


def test_merge_rejects_conflicting_active_loans_with_409(database):
    headers = authenticated_headers()
    client = TestClient(app, headers=headers)
    with transaction() as con:
        r1 = _insert_read(con, title="Dune", author="Frank Herbert", rating=5)
        r2 = _insert_read(con, title="Dune: Deluxe Edition", author="Frank Herbert", rating=5)
        con.execute(
            "INSERT INTO book_loans(read_id, direction, counterparty, loaned_at, returned_at) "
            "VALUES(?,?,?,?,NULL)",
            (r1, "lent", "Alice", "2026-01-01"),
        )
        con.execute(
            "INSERT INTO book_loans(read_id, direction, counterparty, loaned_at, returned_at) "
            "VALUES(?,?,?,?,NULL)",
            (r2, "lent", "Bob", "2026-01-02"),
        )

    scan = client.get("/api/reading-history/duplicates")
    assert scan.status_code == 200
    assert scan.json()["groups"][0]["has_active_loan_conflict"] is True

    resp = client.post(
        "/api/reading-history/merge",
        json={"keeper_id": r1, "absorbed_ids": [r2]},
    )
    assert resp.status_code == 409
    assert "active" in resp.json()["detail"].lower()

    # Both rows and both loans remain untouched
    with connect() as con:
        assert con.execute("SELECT COUNT(*) FROM reads WHERE id IN (?,?)", (r1, r2)).fetchone()[0] == 2
        assert con.execute("SELECT COUNT(*) FROM book_loans WHERE returned_at IS NULL").fetchone()[0] == 2


def test_duplicate_scan_counts_active_holds_separately_and_preserves_conflict(database):
    headers = authenticated_headers()
    client = TestClient(app, headers=headers)
    with transaction() as con:
        r1 = _insert_read(con, title="Dune", author="Frank Herbert", rating=5)
        r2 = _insert_read(
            con, title="Dune: Deluxe Edition", author="Frank Herbert", rating=5
        )
        con.execute(
            "INSERT INTO book_loans(read_id, direction, counterparty, loaned_at, returned_at) "
            "VALUES(?,?,?,?,NULL)",
            (r1, "hold", "Seattle Public Library", "2026-01-01"),
        )
        con.execute(
            "INSERT INTO book_loans(read_id, direction, counterparty, loaned_at, returned_at) "
            "VALUES(?,?,?,?,?)",
            (r1, "hold", "Previous Library", "2025-11-01", "2025-12-01"),
        )
        con.execute(
            "INSERT INTO book_loans(read_id, direction, counterparty, loaned_at, returned_at) "
            "VALUES(?,?,?,?,NULL)",
            (r2, "borrowed", "Central Library", "2026-01-02"),
        )

    scan = client.get("/api/reading-history/duplicates")
    assert scan.status_code == 200
    group = scan.json()["groups"][0]
    assert group["has_active_loan_conflict"] is True

    by_id = {entry["id"]: entry for entry in group["reads"]}
    assert by_id[r1]["counts"]["loans"] == 2
    assert by_id[r1]["counts"]["active_loans"] == 1
    assert by_id[r1]["counts"]["active_holds"] == 1
    assert by_id[r2]["counts"]["loans"] == 1
    assert by_id[r2]["counts"]["active_loans"] == 1
    assert by_id[r2]["counts"]["active_holds"] == 0

    resp = client.post(
        "/api/reading-history/merge",
        json={"keeper_id": r1, "absorbed_ids": [r2]},
    )
    assert resp.status_code == 409
    assert "active" in resp.json()["detail"].lower()


def test_merge_override_title_triggers_metadata_clear_and_rollback_on_failure(database):
    headers = authenticated_headers()
    client = TestClient(app, headers=headers)
    with transaction() as con:
        r1 = _insert_read(
            con,
            title="Hyperion",
            author="Dan Simmons",
            isbn="9780553283686",
            rating=5,
        )
        r2 = _insert_read(
            con,
            title="Hyperion (Hyperion Cantos)",
            author="Dan Simmons",
            isbn="9780553283686",
            rating=4,
        )
        other = _insert_read(
            con,
            title="Existing Title",
            author="Dan Simmons",
            rating=3,
        )
        id_hash = read_metadata_identity_hash(
            {"title": "Hyperion", "author": "Dan Simmons", "isbn": "9780553283686"}
        )
        con.execute(
            "INSERT INTO read_metadata(read_id, verified_work_id, identity_provider, "
            "identity_provider_id, identity_hash) VALUES(?, 'OL123W', 'openlibrary', 'OL123W', ?)",
            (r1, id_hash),
        )

    # Attempting to override title to collide with an unrelated read rolls back completely (409)
    conflict_resp = client.post(
        "/api/reading-history/merge",
        json={
            "keeper_id": r1,
            "absorbed_ids": [r2],
            "title": "Existing Title",
        },
    )
    assert conflict_resp.status_code == 409
    with connect() as con:
        assert con.execute("SELECT COUNT(*) FROM reads WHERE id IN (?,?,?)", (r1, r2, other)).fetchone()[0] == 3
        assert con.execute("SELECT 1 FROM read_metadata WHERE read_id=?", (r1,)).fetchone() is not None

    # Valid title override succeeds and fires read_metadata_clear_on_source_identity_change trigger
    ok_resp = client.post(
        "/api/reading-history/merge",
        json={
            "keeper_id": r1,
            "absorbed_ids": [r2],
            "title": "Hyperion Cantos: Book One",
            "rating": 4.5,
        },
    )
    assert ok_resp.status_code == 200
    assert ok_resp.json()["merged"]["title"] == "Hyperion Cantos: Book One"
    assert ok_resp.json()["merged"]["rating"] == 4.5
    with connect() as con:
        assert con.execute("SELECT 1 FROM reads WHERE id=?", (r2,)).fetchone() is None
        # Trigger cleared read_metadata for clean re-verification
        assert con.execute("SELECT 1 FROM read_metadata WHERE read_id=?", (r1,)).fetchone() is None


def test_merge_transaction_rolls_back_on_active_loan_error(database):
    with transaction() as con:
        r1 = _insert_read(con, title="Dune", author="Frank Herbert")
        r2 = _insert_read(con, title="Dune Messiah Variant", author="Frank Herbert")
        con.execute(
            "INSERT INTO book_loans(read_id, direction, counterparty, loaned_at, returned_at) "
            "VALUES(?,?,?,?,NULL)",
            (r1, "lent", "A", "2026-01-01"),
        )
        con.execute(
            "INSERT INTO book_loans(read_id, direction, counterparty, loaned_at, returned_at) "
            "VALUES(?,?,?,?,NULL)",
            (r2, "lent", "B", "2026-01-02"),
        )

    with pytest.raises(ActiveLoanConflictError):
        with transaction() as con:
            merge_reading_history_entries(con, keeper_id=r1, absorbed_ids=[r2])

    with connect() as con:
        assert con.execute("SELECT COUNT(*) FROM reads WHERE id IN (?,?)", (r1, r2)).fetchone()[0] == 2


def test_merge_rejects_over_limit_content_warnings_without_truncating(database):
    headers = authenticated_headers()
    client = TestClient(app, headers=headers)
    keeper_cw = "A" * 600
    absorbed_cw = "B" * 500
    with transaction() as con:
        keeper_id = _insert_read(
            con,
            title="The Poppy War",
            author="R. F. Kuang",
            rating=5,
            content_warnings=keeper_cw,
        )
        absorbed_id = _insert_read(
            con,
            title="The Poppy War: Special Edition",
            author="R. F. Kuang",
            rating=4,
            content_warnings=absorbed_cw,
        )

    # Direct function call raises recoverable 409 conflict
    with pytest.raises(ContentWarningsMergeConflictError) as exc_info:
        with transaction() as con:
            merge_reading_history_entries(
                con,
                keeper_id=keeper_id,
                absorbed_ids=[absorbed_id],
            )
    assert exc_info.value.status_code == 409
    assert exc_info.value.combined_length == 1101

    # HTTP endpoint returns 409 and leaves both rows and their full content warnings intact
    resp = client.post(
        "/api/reading-history/merge",
        json={"keeper_id": keeper_id, "absorbed_ids": [absorbed_id]},
    )
    assert resp.status_code == 409
    assert "content warnings" in resp.json()["detail"].lower()
    assert "1000" in resp.json()["detail"]

    with connect() as con:
        rows = {
            int(r["id"]): r["content_warnings"]
            for r in con.execute(
                "SELECT id, content_warnings FROM reads WHERE id IN (?,?)",
                (keeper_id, absorbed_id),
            ).fetchall()
        }
        assert rows == {keeper_id: keeper_cw, absorbed_id: absorbed_cw}

    # Recoverable: explicit combined content_warnings within 1000 chars succeeds
    ok_resp = client.post(
        "/api/reading-history/merge",
        json={
            "keeper_id": keeper_id,
            "absorbed_ids": [absorbed_id],
            "content_warnings": "War violence; substance abuse",
        },
    )
    assert ok_resp.status_code == 200, ok_resp.text
    assert ok_resp.json()["merged"]["content_warnings"] == "War violence; substance abuse"


def test_merge_preserves_absorbed_openlibrary_work_id_without_read_metadata(database):
    headers = authenticated_headers()
    client = TestClient(app, headers=headers)
    with transaction() as con:
        # Case 1: No read_metadata rows at all; absorbed carries openlibrary_work_id + isbn
        keeper_id = _insert_read(
            con,
            title="Dune",
            author="Frank Herbert",
            rating=5,
            isbn=None,
            openlibrary_work_id="",
        )
        absorbed_id = _insert_read(
            con,
            title="Dune: Deluxe Edition",
            author="Frank Herbert",
            rating=4,
            isbn="9780441172719",
            openlibrary_work_id="OL893415W",
        )

        # Case 2: Absorbed has BOTH openlibrary_work_id and read_metadata
        keeper2_id = _insert_read(
            con,
            title="Children of Dune",
            author="Frank Herbert",
            rating=5,
            isbn=None,
            openlibrary_work_id="",
        )
        absorbed2_id = _insert_read(
            con,
            title="Children of Dune: Anniversary Edition",
            author="Frank Herbert",
            rating=4,
            isbn=None,
            openlibrary_work_id="OL893420W",
        )
        id_hash = read_metadata_identity_hash(
            {
                "title": "Children of Dune: Anniversary Edition",
                "author": "Frank Herbert",
                "isbn": None,
                "openlibrary_work_id": "OL893420W",
            }
        )
        con.execute(
            "INSERT INTO read_metadata(read_id, verified_work_id, identity_provider, "
            "identity_provider_id, identity_hash, description) "
            "VALUES(?, 'OL893420W', 'openlibrary', 'OL893420W', ?, 'Book 3')",
            (absorbed2_id, id_hash),
        )

    resp1 = client.post(
        "/api/reading-history/merge",
        json={"keeper_id": keeper_id, "absorbed_ids": [absorbed_id]},
    )
    assert resp1.status_code == 200, resp1.text

    resp2 = client.post(
        "/api/reading-history/merge",
        json={"keeper_id": keeper2_id, "absorbed_ids": [absorbed2_id]},
    )
    assert resp2.status_code == 200, resp2.text

    with connect() as con:
        k1 = con.execute(
            "SELECT isbn, openlibrary_work_id FROM reads WHERE id=?",
            (keeper_id,),
        ).fetchone()
        assert k1["isbn"] == "9780441172719"
        assert k1["openlibrary_work_id"] == "OL893415W"
        assert (
            con.execute(
                "SELECT 1 FROM read_metadata WHERE read_id=?", (keeper_id,)
            ).fetchone()
            is None
        )

        k2 = con.execute(
            "SELECT * FROM reads WHERE id=?",
            (keeper2_id,),
        ).fetchone()
        assert k2["openlibrary_work_id"] == "OL893420W"
        meta2 = con.execute(
            "SELECT * FROM read_metadata WHERE read_id=?",
            (keeper2_id,),
        ).fetchone()
        assert meta2 is not None
        assert meta2["verified_work_id"] == "OL893420W"
        assert meta2["description"] == "Book 3"
        assert meta2["identity_hash"] == read_metadata_identity_hash(dict(k2))
        projected = read_identity_rows_with_current_verified_work_ids([k2], [meta2])
        assert projected[0]["read_metadata_work_id"] == "/works/OL893420W"


def test_merge_enforces_custom_list_note_limit_and_compacts_affected_lists(database):
    headers = authenticated_headers()
    client = TestClient(app, headers=headers)
    keeper_note = "K" * 300
    absorbed_note = "A" * 250
    with transaction() as con:
        keeper_id = _insert_read(con, title="Piranesi", author="Susanna Clarke", rating=5)
        absorbed_id = _insert_read(
            con,
            title="Piranesi: Hardcover",
            author="Susanna Clarke",
            rating=4,
        )
        other_id = _insert_read(con, title="Jonathan Strange", author="Susanna Clarke", rating=5)
        list_id = int(
            con.execute(
                "INSERT INTO custom_lists(name, description) VALUES('Dreamy Fantasy', '')"
            ).lastrowid
            or 0
        )
        keeper_item_id = int(
            con.execute(
                "INSERT INTO custom_list_items(list_id, read_id, position, note) VALUES(?,?,1,?)",
                (list_id, keeper_id, keeper_note),
            ).lastrowid
            or 0
        )
        absorbed_item_id = int(
            con.execute(
                "INSERT INTO custom_list_items(list_id, read_id, position, note) VALUES(?,?,2,?)",
                (list_id, absorbed_id, absorbed_note),
            ).lastrowid
            or 0
        )
        other_item_id = int(
            con.execute(
                "INSERT INTO custom_list_items(list_id, read_id, position, note) VALUES(?,?,3,?)",
                (list_id, other_id, "Third item"),
            ).lastrowid
            or 0
        )

    # Combined note is 551 chars (> 500) -> rejected with 409 and zero mutations
    with pytest.raises(CustomListNoteConflictError) as exc_info:
        with transaction() as con:
            merge_reading_history_entries(
                con,
                keeper_id=keeper_id,
                absorbed_ids=[absorbed_id],
            )
    assert exc_info.value.status_code == 409
    assert exc_info.value.conflicts[0]["list_name"] == "Dreamy Fantasy"

    conflict_resp = client.post(
        "/api/reading-history/merge",
        json={"keeper_id": keeper_id, "absorbed_ids": [absorbed_id]},
    )
    assert conflict_resp.status_code == 409
    assert "dreamy fantasy" in conflict_resp.json()["detail"].lower()
    assert "500" in conflict_resp.json()["detail"]

    with connect() as con:
        items_before = con.execute(
            "SELECT id, read_id, position, note FROM custom_list_items WHERE list_id=? ORDER BY position ASC",
            (list_id,),
        ).fetchall()
        assert [(int(r["id"]), int(r["position"]), r["note"]) for r in items_before] == [
            (keeper_item_id, 1, keeper_note),
            (absorbed_item_id, 2, absorbed_note),
            (other_item_id, 3, "Third item"),
        ]

    # Shorten notes so combined <= 500 chars, merge, and verify list positions are compacted to [1, 2]
    with transaction() as con:
        con.execute(
            "UPDATE custom_list_items SET note=? WHERE id=?",
            ("Keeper short note", keeper_item_id),
        )
        con.execute(
            "UPDATE custom_list_items SET note=? WHERE id=?",
            ("Absorbed short note", absorbed_item_id),
        )

    ok_resp = client.post(
        "/api/reading-history/merge",
        json={"keeper_id": keeper_id, "absorbed_ids": [absorbed_id]},
    )
    assert ok_resp.status_code == 200, ok_resp.text

    with connect() as con:
        items_after = con.execute(
            "SELECT id, read_id, position, note FROM custom_list_items WHERE list_id=? ORDER BY position ASC",
            (list_id,),
        ).fetchall()
        assert [(int(r["id"]), int(r["read_id"]), int(r["position"])) for r in items_after] == [
            (keeper_item_id, keeper_id, 1),
            (other_item_id, other_id, 2),
        ]
        assert items_after[0]["note"] == "Keeper short note\nAbsorbed short note"


def test_merge_rolls_back_all_child_tables_on_mid_merge_failure(database, monkeypatch):
    with transaction() as con:
        keeper_id = _insert_read(
            con,
            title="The Left Hand of Darkness",
            author="Ursula K. Le Guin",
            rating=5,
            read_at="2024-01-01",
            tags=["sci-fi"],
        )
        absorbed_id = _insert_read(
            con,
            title="The Left Hand of Darkness: 50th Anniversary",
            author="Ursula K. Le Guin",
            rating=4,
            read_at="2025-02-02",
            tags=["classic"],
        )
        other_id = _insert_read(
            con,
            title="Existing Collision",
            author="Ursula K. Le Guin",
            rating=3,
        )
        con.execute(
            "INSERT INTO book_quotes(read_id, quote_text, location_type, location_value, note) "
            "VALUES(?,?,?,?,?)",
            (absorbed_id, "Light is the left hand of darkness.", "page", "233", "Classic"),
        )
        list_id = int(
            con.execute(
                "INSERT INTO custom_lists(name, description) VALUES('Sci-Fi Essentials', '')"
            ).lastrowid
            or 0
        )
        con.execute(
            "INSERT INTO custom_list_items(list_id, read_id, position, note) VALUES(?,?,1,?)",
            (list_id, keeper_id, "Keep"),
        )
        con.execute(
            "INSERT INTO custom_list_items(list_id, read_id, position, note) VALUES(?,?,2,?)",
            (list_id, absorbed_id, "Absorb"),
        )
        con.execute(
            "INSERT INTO book_loans(read_id, direction, counterparty, loaned_at, returned_at) "
            "VALUES(?,?,?,?,?)",
            (absorbed_id, "lent", "Sam", "2024-05-01", "2024-06-01"),
        )
        challenge_id = int(
            con.execute(
                "INSERT INTO reading_challenges(title, year) VALUES('2025 Challenge', '2025')"
            ).lastrowid
            or 0
        )
        prompt_id = int(
            con.execute(
                "INSERT INTO reading_challenge_prompts(challenge_id, title, position, read_id) "
                "VALUES(?,?,0,?)",
                (challenge_id, "Classic sci-fi", absorbed_id),
            ).lastrowid
            or 0
        )
        cand_id = int(
            con.execute(
                "INSERT INTO candidates(title, author, normalized_key) VALUES('Cand','Auth','cand|auth')"
            ).lastrowid
            or 0
        )
        con.execute(
            "INSERT INTO association_evidence(provider, seed_read_id, candidate_id, external_id) "
            "VALUES('openlibrary', ?, ?, 'ext-rollback')",
            (absorbed_id, cand_id),
        )
        con.execute(
            "INSERT INTO embeddings(entity_type, entity_id, backend, model, vector, dimensions, content_hash) "
            "VALUES('read', ?, 'local', 'hashing-768', X'0001', 1, 'hash-rb')",
            (absorbed_id,),
        )

    def _snapshot() -> dict[str, object]:
        with connect() as con:
            return {
                "reads": [
                    dict(r)
                    for r in con.execute(
                        "SELECT id, title, author, rating, tags FROM reads ORDER BY id"
                    ).fetchall()
                ],
                "completions": [
                    dict(r)
                    for r in con.execute(
                        "SELECT read_id, read_at, rating FROM read_completions ORDER BY id"
                    ).fetchall()
                ],
                "quotes": [
                    dict(r)
                    for r in con.execute(
                        "SELECT read_id, quote_text, note FROM book_quotes ORDER BY id"
                    ).fetchall()
                ],
                "list_items": [
                    dict(r)
                    for r in con.execute(
                        "SELECT read_id, position, note FROM custom_list_items ORDER BY id"
                    ).fetchall()
                ],
                "loans": [
                    dict(r)
                    for r in con.execute(
                        "SELECT read_id, counterparty FROM book_loans ORDER BY id"
                    ).fetchall()
                ],
                "prompts": [
                    dict(r)
                    for r in con.execute(
                        "SELECT id, read_id FROM reading_challenge_prompts WHERE id=?",
                        (prompt_id,),
                    ).fetchall()
                ],
                "evidence": [
                    dict(r)
                    for r in con.execute(
                        "SELECT seed_read_id, external_id FROM association_evidence ORDER BY external_id"
                    ).fetchall()
                ],
                "embeddings": [
                    dict(r)
                    for r in con.execute(
                        "SELECT entity_id, content_hash FROM embeddings WHERE entity_type='read' ORDER BY entity_id"
                    ).fetchall()
                ],
            }

    before = _snapshot()

    # 1. Mid-merge UNIQUE(title, author) failure after child-table re-parenting and absorbed delete
    headers = authenticated_headers()
    client = TestClient(app, headers=headers)
    conflict_resp = client.post(
        "/api/reading-history/merge",
        json={
            "keeper_id": keeper_id,
            "absorbed_ids": [absorbed_id],
            "title": "Existing Collision",
        },
    )
    assert conflict_resp.status_code == 409
    assert _snapshot() == before
    assert other_id > 0

    # 2. Simulated unexpected failure late in merge (after UPDATE reads) rolls back entire transaction
    def _boom(*args, **kwargs):
        raise RuntimeError("simulated mid-merge failure")

    monkeypatch.setattr(reading_history_duplicates, "sync_read_from_completions", _boom)
    with pytest.raises(RuntimeError, match="simulated mid-merge failure"):
        with transaction() as con:
            merge_reading_history_entries(
                con,
                keeper_id=keeper_id,
                absorbed_ids=[absorbed_id],
            )
    assert _snapshot() == before


def test_merge_preserves_narrator_and_translator_credits_when_columns_exist(database):
    headers = authenticated_headers()
    client = TestClient(app, headers=headers)
    with transaction() as con:
        keeper_id = _insert_read(
            con,
            title="The Odyssey",
            author="Homer",
            rating=5,
        )
        absorbed_id = _insert_read(
            con,
            title="The Odyssey: Audiobook Edition",
            author="Homer",
            rating=4,
        )
        con.execute(
            "UPDATE reads SET narrator=?, translator=? WHERE id=?",
            (None, "Emily Wilson", keeper_id),
        )
        con.execute(
            "UPDATE reads SET narrator=?, translator=? WHERE id=?",
            ("Claire Danes", "Robert Fagles", absorbed_id),
        )

    scan = client.get("/api/reading-history/duplicates")
    assert scan.status_code == 200
    reads_by_id = {r["id"]: r for r in scan.json()["groups"][0]["reads"]}
    assert reads_by_id[keeper_id]["narrator"] is None
    assert reads_by_id[keeper_id]["translator"] == "Emily Wilson"
    assert reads_by_id[absorbed_id]["narrator"] == "Claire Danes"
    assert reads_by_id[absorbed_id]["translator"] == "Robert Fagles"

    resp = client.post(
        "/api/reading-history/merge",
        json={"keeper_id": keeper_id, "absorbed_ids": [absorbed_id]},
    )
    assert resp.status_code == 200, resp.text
    merged = resp.json()["merged"]
    assert merged["narrator"] == "Claire Danes"
    assert merged["translator"] == "Emily Wilson, Robert Fagles"

    with connect() as con:
        row = con.execute(
            "SELECT narrator, translator FROM reads WHERE id=?",
            (keeper_id,),
        ).fetchone()
        assert row["narrator"] == "Claire Danes"
        assert row["translator"] == "Emily Wilson, Robert Fagles"

    # Explicit overrides for narrator/translator also work cleanly
    with transaction() as con:
        extra_id = _insert_read(
            con,
            title="The Odyssey (Unabridged)",
            author="Homer",
            rating=None,
        )
        con.execute(
            "UPDATE reads SET narrator=?, translator=? WHERE id=?",
            ("Ian McKellen", "Emily Wilson", extra_id),
        )

    override_resp = client.post(
        "/api/reading-history/merge",
        json={
            "keeper_id": keeper_id,
            "absorbed_ids": [extra_id],
            "narrator": "Claire Danes",
            "translator": "Emily Wilson",
        },
    )
    assert override_resp.status_code == 200, override_resp.text
    assert override_resp.json()["merged"]["narrator"] == "Claire Danes"
    assert override_resp.json()["merged"]["translator"] == "Emily Wilson"


def test_overlong_contributor_credits_roll_back_duplicate_merge(database):
    client = TestClient(app, headers=authenticated_headers())
    with transaction() as con:
        keeper = _insert_read(con, title="The Odyssey", author="Homer", rating=5)
        other = _insert_read(con, title="The Odyssey: Audio", author="Homer", rating=4)
        credits = [(keeper, "A" * 160), (other, "B" * 160)]
        for read_id, credit in credits:
            con.execute("UPDATE reads SET narrator=? WHERE id=?", (credit, read_id))

    response = client.post(
        "/api/reading-history/merge",
        json={"keeper_id": keeper, "absorbed_ids": [other]},
    )
    assert response.status_code == 409, response.text
    with transaction() as con:
        for read_id, credit in credits:
            row = con.execute("SELECT narrator FROM reads WHERE id=?", (read_id,)).fetchone()
            assert row is not None and row["narrator"] == credit



def test_duplicate_merge_preserves_acquisition_data_and_rejects_conflicts(database):
    client = TestClient(app, headers=authenticated_headers())
    with transaction() as con:
        keeper = _insert_read(con, title="Emma", author="Jane Austen", rating=5)
        other = _insert_read(con, title="Emma: Novel", author="Jane Austen", rating=4)
        con.execute("UPDATE reads SET shelf_location='Desk', recommended_by='Alice' WHERE id=?", (keeper,))
        con.execute(
            "UPDATE reads SET shelf_location='Hall', purchase_price='12.50', recommended_by='Bob' WHERE id=?",
            (other,),
        )
    payload = {"keeper_id": keeper, "absorbed_ids": [other]}
    assert client.post("/api/reading-history/merge", json=payload).status_code == 409
    with transaction() as con:
        con.execute("UPDATE reads SET recommended_by='Alice' WHERE id=?", (other,))
    resp = client.post("/api/reading-history/merge", json=payload)
    assert resp.status_code == 200
    with transaction() as con:
        row = con.execute("SELECT shelf_location, purchase_price, recommended_by FROM reads WHERE id=?", (keeper,)).fetchone()
        assert tuple(row) == ("Desk", None, "Alice")
        copies = con.execute(
            "SELECT is_primary, shelf_location, purchase_price FROM book_copies WHERE read_id=? ORDER BY is_primary DESC, id ASC",
            (keeper,),
        ).fetchall()
        assert [tuple(c) for c in copies] == [
            (1, "Desk", None),
            (0, "Hall", "12.50"),
        ]


def test_reset_profile_history_clears_dismissed_duplicate_pairs(database):
    client = TestClient(app, headers=authenticated_headers())
    with transaction() as con:
        r1 = _insert_read(
            con,
            title="Mistborn: The Final Empire",
            author="Brandon Sanderson",
            rating=5,
        )
        r2 = _insert_read(
            con,
            title="Mistborn: Boxed Set",
            author="Brandon Sanderson",
            rating=4,
        )
        upsert_setting("unrelated_reset_test_key", "keep-me", connection=con)

    dismiss_resp = client.post(
        "/api/reading-history/duplicates/dismiss",
        json={"read_ids": [r1, r2]},
    )
    assert dismiss_resp.status_code == 200
    assert dismiss_resp.json()["dismissed_pairs_count"] == 1

    reset_result = reset_profile_history()
    assert reset_result["reset"] is True
    assert reset_result["reads_removed"] == 2

    with connect() as con:
        dismissed_row = con.execute(
            "SELECT value FROM settings WHERE key=?",
            (reading_history_duplicates.DISMISSED_DUPLICATE_PAIRS_SETTING_KEY,),
        ).fetchone()
        unrelated_row = con.execute(
            "SELECT value FROM settings WHERE key='unrelated_reset_test_key'"
        ).fetchone()
    assert dismissed_row is None
    assert unrelated_row is not None and unrelated_row["value"] == "keep-me"

    with transaction() as con:
        new_r1 = _insert_read(
            con,
            title="Dune: Deluxe Edition",
            author="Frank Herbert",
            rating=5,
        )
        new_r2 = _insert_read(
            con,
            title="Dune: Collectors Edition",
            author="Frank Herbert",
            rating=4,
        )
    assert (new_r1, new_r2) == (r1, r2)

    scan = client.get("/api/reading-history/duplicates")
    assert scan.status_code == 200
    body = scan.json()
    assert body["total_groups"] == 1
    assert body["dismissed_pairs_count"] == 0
    assert {r["id"] for r in body["groups"][0]["reads"]} == {new_r1, new_r2}


def test_delete_reading_history_entry_prunes_dismissed_duplicate_pairs(database):
    client = TestClient(app, headers=authenticated_headers())
    with transaction() as con:
        unrelated_a = _insert_read(
            con,
            title="Piranesi: Hardcover",
            author="Susanna Clarke",
            rating=5,
        )
        unrelated_b = _insert_read(
            con,
            title="Piranesi: Paperback",
            author="Susanna Clarke",
            rating=4,
        )
        standalone = _insert_read(
            con,
            title="Project Hail Mary",
            author="Andy Weir",
            rating=5,
        )
        target_a = _insert_read(
            con,
            title="Mistborn: The Final Empire",
            author="Brandon Sanderson",
            rating=5,
        )
        target_b = _insert_read(
            con,
            title="Mistborn: Boxed Set",
            author="Brandon Sanderson",
            rating=4,
        )

    assert (
        client.post(
            "/api/reading-history/duplicates/dismiss",
            json={"read_ids": [unrelated_a, unrelated_b]},
        ).status_code
        == 200
    )
    dismiss_second = client.post(
        "/api/reading-history/duplicates/dismiss",
        json={"read_ids": [target_a, target_b]},
    )
    assert dismiss_second.status_code == 200
    assert dismiss_second.json()["dismissed_pairs_count"] == 2

    # Deleting a read not in any dismissed pair leaves existing dismissed pairs intact.
    del_standalone = client.delete(f"/api/reading-history/{standalone}")
    assert del_standalone.status_code == 200
    with connect() as con:
        assert reading_history_duplicates.load_dismissed_duplicate_pairs(con) == {
            (unrelated_a, unrelated_b),
            (target_a, target_b),
        }

    # Deleting the top-ID read prunes its dismissed pair while keeping unrelated pairs.
    del_target = client.delete(f"/api/reading-history/{target_b}")
    assert del_target.status_code == 200
    with connect() as con:
        assert reading_history_duplicates.load_dismissed_duplicate_pairs(con) == {
            (unrelated_a, unrelated_b),
        }

    # A newly inserted duplicate reuses target_b's ID and must not be hidden.
    with transaction() as con:
        recycled_b = _insert_read(
            con,
            title="Mistborn: Anniversary Edition",
            author="Brandon Sanderson",
            rating=4.5,
        )
    assert recycled_b == target_b

    scan = client.get("/api/reading-history/duplicates")
    assert scan.status_code == 200
    body = scan.json()
    assert body["total_groups"] == 1
    assert body["dismissed_pairs_count"] == 1
    assert {r["id"] for r in body["groups"][0]["reads"]} == {target_a, recycled_b}

    # Malformed dismissed-pairs setting must not break single-read deletion.
    with transaction() as con:
        upsert_setting(
            reading_history_duplicates.DISMISSED_DUPLICATE_PAIRS_SETTING_KEY,
            "{not-valid-json",
            connection=con,
        )
    del_recycled = client.delete(f"/api/reading-history/{recycled_b}")
    assert del_recycled.status_code == 200


def test_merge_preserves_recommended_by_and_rejects_conflicting_recommenders(database):
    headers = authenticated_headers()
    client = TestClient(app, headers=headers)
    with transaction() as con:
        keeper_a = _insert_read(con, title="Dune", author="Frank Herbert", rating=5)
        absorbed_a = _insert_read(
            con, title="Dune: Deluxe Edition", author="Frank Herbert", rating=4.5
        )
        con.execute(
            "UPDATE reads SET recommended_by='Alice' WHERE id=?",
            (absorbed_a,),
        )

        keeper_b = _insert_read(con, title="Piranesi", author="Susanna Clarke", rating=5)
        absorbed_b = _insert_read(
            con, title="Piranesi (Hardcover)", author="Susanna Clarke", rating=5
        )
        con.execute(
            "UPDATE reads SET recommended_by='Alice' WHERE id=?",
            (keeper_b,),
        )
        con.execute(
            "UPDATE reads SET recommended_by='Bob' WHERE id=?",
            (absorbed_b,),
        )

    # Absorbed recommender is preserved when keeper has none
    ok_resp = client.post(
        "/api/reading-history/merge",
        json={"keeper_id": keeper_a, "absorbed_ids": [absorbed_a]},
    )
    assert ok_resp.status_code == 200, ok_resp.text
    with connect() as con:
        row = con.execute(
            "SELECT recommended_by FROM reads WHERE id=?", (keeper_a,)
        ).fetchone()
        assert row is not None
        assert row["recommended_by"] == "Alice"

    # Differing non-empty recommenders return 409 and leave both rows intact
    conflict_resp = client.post(
        "/api/reading-history/merge",
        json={"keeper_id": keeper_b, "absorbed_ids": [absorbed_b]},
    )
    assert conflict_resp.status_code == 409
    with connect() as con:
        assert (
            con.execute(
                "SELECT COUNT(*) FROM reads WHERE id IN (?,?)",
                (keeper_b, absorbed_b),
            ).fetchone()[0]
            == 2
        )


def test_merge_recomputes_identity_hash_for_absorbed_metadata_and_inherited_fields(database):
    headers = authenticated_headers()
    client = TestClient(app, headers=headers)

    with transaction() as con:
        # Scenario 1: Absorbed subtitled edition with alternate ISBN transfers read_metadata
        # to a keeper that has its own ISBN and no read_metadata.
        keeper_transfer_id = _insert_read(
            con,
            title="The Left Hand of Darkness",
            author="Ursula K. Le Guin",
            rating=5,
            isbn="9780441478125",
            openlibrary_work_id="",
        )
        absorbed_transfer_id = _insert_read(
            con,
            title="The Left Hand of Darkness: 50th Anniversary Edition",
            author="Ursula K. Le Guin",
            rating=4.5,
            isbn="9780441007318",
            openlibrary_work_id="/works/OL59863W",
        )
        absorbed_transfer_row = dict(
            con.execute("SELECT * FROM reads WHERE id=?", (absorbed_transfer_id,)).fetchone()
        )
        con.execute(
            "INSERT INTO read_metadata(read_id, verified_work_id, identity_provider, "
            "identity_provider_id, identity_hash, description) "
            "VALUES(?, '/works/OL59863W', 'openlibrary', '/works/OL59863W', ?, 'Hainish Cycle')",
            (absorbed_transfer_id, read_metadata_identity_hash(absorbed_transfer_row)),
        )

        # Scenario 2: Verified keeper without ISBN inherits ISBN from absorbed duplicate,
        # which fires read_metadata_clear_on_source_identity_change before step 4b restores it.
        keeper_isbn_id = _insert_read(
            con,
            title="A Wizard of Earthsea",
            author="Ursula K. Le Guin",
            rating=5,
            isbn=None,
            openlibrary_work_id="/works/OL59852W",
        )
        keeper_isbn_before = dict(
            con.execute("SELECT * FROM reads WHERE id=?", (keeper_isbn_id,)).fetchone()
        )
        con.execute(
            "INSERT INTO read_metadata(read_id, verified_work_id, identity_provider, "
            "identity_provider_id, identity_hash, description) "
            "VALUES(?, '/works/OL59852W', 'openlibrary', '/works/OL59852W', ?, 'Earthsea 1')",
            (keeper_isbn_id, read_metadata_identity_hash(keeper_isbn_before)),
        )
        absorbed_isbn_id = _insert_read(
            con,
            title="A Wizard of Earthsea: Illustrated Edition",
            author="Ursula K. Le Guin",
            rating=4,
            isbn="9780547773742",
            openlibrary_work_id="",
        )

        # Scenario 3: Verified keeper without openlibrary_work_id on reads inherits
        # openlibrary_work_id from absorbed duplicate, firing read_metadata_clear_on_work_identity_change.
        keeper_work_id = _insert_read(
            con,
            title="The Dispossessed",
            author="Ursula K. Le Guin",
            rating=5,
            isbn="9780061054884",
            openlibrary_work_id="",
        )
        keeper_work_before = dict(
            con.execute("SELECT * FROM reads WHERE id=?", (keeper_work_id,)).fetchone()
        )
        con.execute(
            "INSERT INTO read_metadata(read_id, verified_work_id, identity_provider, "
            "identity_provider_id, identity_hash, description) "
            "VALUES(?, '/works/OL59861W', 'openlibrary', '/works/OL59861W', ?, 'An Ambiguous Utopia')",
            (keeper_work_id, read_metadata_identity_hash(keeper_work_before)),
        )
        absorbed_work_id = _insert_read(
            con,
            title="The Dispossessed: An Ambiguous Utopia",
            author="Ursula K. Le Guin",
            rating=4.5,
            isbn=None,
            openlibrary_work_id="/works/OL59861W",
        )

    for keeper_id, absorbed_id in (
        (keeper_transfer_id, absorbed_transfer_id),
        (keeper_isbn_id, absorbed_isbn_id),
        (keeper_work_id, absorbed_work_id),
    ):
        resp = client.post(
            "/api/reading-history/merge",
            json={"keeper_id": keeper_id, "absorbed_ids": [absorbed_id]},
        )
        assert resp.status_code == 200, resp.text

    with connect() as con:
        for keeper_id, expected_work_id, expected_isbn, expected_desc in (
            (keeper_transfer_id, "/works/OL59863W", "9780441478125", "Hainish Cycle"),
            (keeper_isbn_id, "/works/OL59852W", "9780547773742", "Earthsea 1"),
            (keeper_work_id, "/works/OL59861W", "9780061054884", "An Ambiguous Utopia"),
        ):
            keeper_row = con.execute("SELECT * FROM reads WHERE id=?", (keeper_id,)).fetchone()
            meta_row = con.execute(
                "SELECT * FROM read_metadata WHERE read_id=?", (keeper_id,)
            ).fetchone()
            assert keeper_row is not None
            assert meta_row is not None
            assert keeper_row["isbn"] == expected_isbn
            assert keeper_row["openlibrary_work_id"] == expected_work_id
            assert meta_row["verified_work_id"] == expected_work_id
            assert meta_row["description"] == expected_desc
            assert meta_row["identity_hash"] == read_metadata_identity_hash(dict(keeper_row))

            projected = read_identity_rows_with_current_verified_work_ids([keeper_row], [meta_row])
            assert projected[0]["read_metadata_work_id"] == expected_work_id
            assert projected[0]["quality_work_id"] == expected_work_id


@pytest.mark.parametrize(
    "override_payload",
    [
        {"title": "Hyperion Cantos"},
        {"author": "D. Simmons"},
        {"isbn": "9780553283686"},
    ],
)
def test_merge_explicit_identity_override_clears_read_metadata(database, override_payload):
    headers = authenticated_headers()
    client = TestClient(app, headers=headers)

    with transaction() as con:
        keeper_id = _insert_read(
            con,
            title="Hyperion",
            author="Dan Simmons",
            rating=5,
            isbn="9780385249492",
            openlibrary_work_id="/works/OL1963268W",
        )
        keeper_before = dict(
            con.execute("SELECT * FROM reads WHERE id=?", (keeper_id,)).fetchone()
        )
        con.execute(
            "INSERT INTO read_metadata(read_id, verified_work_id, identity_provider, "
            "identity_provider_id, identity_hash, description) "
            "VALUES(?, '/works/OL1963268W', 'openlibrary', '/works/OL1963268W', ?, 'Book 1')",
            (keeper_id, read_metadata_identity_hash(keeper_before)),
        )
        absorbed_id = _insert_read(
            con,
            title="Hyperion: Deluxe",
            author="Dan Simmons",
            rating=4,
            isbn="9780385249492",
            openlibrary_work_id="/works/OL1963268W",
        )

    resp = client.post(
        "/api/reading-history/merge",
        json={
            "keeper_id": keeper_id,
            "absorbed_ids": [absorbed_id],
            **override_payload,
        },
    )
    assert resp.status_code == 200, resp.text

    with connect() as con:
        keeper_row = con.execute("SELECT * FROM reads WHERE id=?", (keeper_id,)).fetchone()
        meta_row = con.execute(
            "SELECT * FROM read_metadata WHERE read_id=?", (keeper_id,)
        ).fetchone()
        assert keeper_row is not None
        assert keeper_row["openlibrary_work_id"] == ""
        assert meta_row is None
        projected = read_identity_rows_with_current_verified_work_ids([keeper_row], [])
        assert "read_metadata_work_id" not in projected[0]


def test_merge_prevents_cross_edition_page_count_bleed(database):
    with transaction() as con:
        keeper_id = _insert_read(
            con,
            title="Pride and Prejudice",
            author="Jane Austen",
            isbn="9780141439518",
            page_count=None,
        )
        absorbed_id = _insert_read(
            con,
            title="Pride and Prejudice: Edition",
            author="Jane Austen",
            isbn="9780140430721",
            page_count=450,
        )
        merge_reading_history_entries(con, keeper_id=keeper_id, absorbed_ids=[absorbed_id])

    with connect() as con:
        keeper_row = con.execute("SELECT isbn, page_count FROM reads WHERE id=?", (keeper_id,)).fetchone()
        assert keeper_row is not None
        assert keeper_row["isbn"] == "9780141439518"
        assert keeper_row["page_count"] is None


def test_merge_un_isbnd_keeper_with_isbn_backed_absorbed_row(database):
    with transaction() as con:
        keeper_with_match_id = _insert_read(
            con,
            title="Dune",
            author="Frank Herbert",
            isbn=None,
            page_count=300,
        )
        absorbed_with_pages_id = _insert_read(
            con,
            title="Dune (Paperback)",
            author="Frank Herbert",
            isbn="9780441172719",
            page_count=688,
        )

        keeper_fallback_id = _insert_read(
            con,
            title="Dune Messiah",
            author="Frank Herbert",
            isbn=None,
            page_count=300,
        )
        absorbed_without_pages_id = _insert_read(
            con,
            title="Dune Messiah (Paperback)",
            author="Frank Herbert",
            isbn="9780441172719",
            page_count=None,
        )

        merge_reading_history_entries(
            con,
            keeper_id=keeper_with_match_id,
            absorbed_ids=[absorbed_with_pages_id],
        )
        merge_reading_history_entries(
            con,
            keeper_id=keeper_fallback_id,
            absorbed_ids=[absorbed_without_pages_id],
        )

    with connect() as con:
        matched = con.execute(
            "SELECT isbn, page_count FROM reads WHERE id=?",
            (keeper_with_match_id,),
        ).fetchone()
        fallback = con.execute(
            "SELECT isbn, page_count FROM reads WHERE id=?",
            (keeper_fallback_id,),
        ).fetchone()
        assert matched is not None
        assert matched["isbn"] == "9780441172719"
        assert matched["page_count"] == 688
        assert fallback is not None
        assert fallback["isbn"] == "9780441172719"
        assert fallback["page_count"] == 300


def test_merge_isbn_override_clears_stale_page_count(database):
    with transaction() as con:
        keeper_id = _insert_read(
            con,
            title="Pride and Prejudice",
            author="Jane Austen",
            isbn="9780141439518",
            page_count=480,
        )
        absorbed_id = _insert_read(
            con,
            title="Pride and Prejudice (Copy)",
            author="Jane Austen",
            isbn="9780141439518",
            page_count=480,
        )
        merge_reading_history_entries(
            con,
            keeper_id=keeper_id,
            absorbed_ids=[absorbed_id],
            overrides={"isbn": "9780486284736"},
        )

    with connect() as con:
        keeper_row = con.execute("SELECT isbn, page_count FROM reads WHERE id=?", (keeper_id,)).fetchone()
        assert keeper_row is not None
        assert keeper_row["isbn"] == "9780486284736"
        assert keeper_row["page_count"] is None


def test_merge_matches_isbn10_and_isbn13_equivalence_for_page_count(database):
    with transaction() as con:
        keeper_id = _insert_read(
            con,
            title="Pride and Prejudice",
            author="Jane Austen",
            isbn="9780141439518",
            page_count=None,
        )
        absorbed_id = _insert_read(
            con,
            title="Pride and Prejudice (Penguin)",
            author="Jane Austen",
            isbn="0-14-143951-3",
            page_count=432,
        )
        merge_reading_history_entries(con, keeper_id=keeper_id, absorbed_ids=[absorbed_id])

    with connect() as con:
        keeper_row = con.execute("SELECT isbn, page_count FROM reads WHERE id=?", (keeper_id,)).fetchone()
        assert keeper_row is not None
        assert keeper_row["isbn"] == "9780141439518"
        assert keeper_row["page_count"] == 432


def test_merge_un_isbnd_rows_fallback_to_first_non_null_page_count(database):
    with transaction() as con:
        keeper_id = _insert_read(
            con,
            title="The Left Hand of Darkness",
            author="Ursula K. Le Guin",
            isbn=None,
            page_count=None,
        )
        absorbed_id = _insert_read(
            con,
            title="The Left Hand of Darkness (Copy)",
            author="Ursula K. Le Guin",
            isbn=None,
            page_count=304,
        )
        merge_reading_history_entries(con, keeper_id=keeper_id, absorbed_ids=[absorbed_id])

    with connect() as con:
        keeper_row = con.execute("SELECT isbn, page_count FROM reads WHERE id=?", (keeper_id,)).fetchone()
        assert keeper_row is not None
        assert keeper_row["isbn"] is None
        assert keeper_row["page_count"] == 304


def test_merge_explicit_page_count_override_wins(database):
    with transaction() as con:
        keeper_id = _insert_read(
            con,
            title="Pride and Prejudice",
            author="Jane Austen",
            isbn="9780141439518",
            page_count=432,
        )
        absorbed_id = _insert_read(
            con,
            title="Pride and Prejudice (Other)",
            author="Jane Austen",
            isbn="9780140430721",
            page_count=450,
        )
        merge_reading_history_entries(
            con,
            keeper_id=keeper_id,
            absorbed_ids=[absorbed_id],
            overrides={"isbn": "9780486284736", "page_count": 272},
        )

    with connect() as con:
        keeper_row = con.execute("SELECT isbn, page_count FROM reads WHERE id=?", (keeper_id,)).fetchone()
        assert keeper_row is not None
        assert keeper_row["isbn"] == "9780486284736"
        assert keeper_row["page_count"] == 272


def test_duplicate_scan_detects_authorless_and_named_author_same_title(database):
    with transaction() as con:
        authorless_id = _insert_read(
            con,
            title="Home",
            author="",
            rating=4.0,
            read_at="2024-03-01",
        )
        named_id = _insert_read(
            con,
            title="Home",
            author="Marilynne Robinson",
            rating=5.0,
            read_at="2025-03-01",
        )

    with connect() as con:
        result = reading_history_duplicates.scan_reading_history_duplicates(con)

    assert result["total_groups"] == 1
    group_member_ids = {int(entry["id"]) for entry in result["groups"][0]["reads"]}
    assert group_member_ids == {authorless_id, named_id}




@pytest.mark.parametrize("favorite", ["keeper", "absorbed"])
def test_merge_keeps_favorite_from_either_entry(database, favorite):
    with transaction() as con:
        keeper = _insert_read(con, title="One Book", author="A Writer")
        absorbed = _insert_read(con, title="One Book: Edition", author="A Writer")
        con.execute(
            "UPDATE reads SET is_favorite=1 WHERE id=?",
            (keeper if favorite == "keeper" else absorbed,),
        )
        result = merge_reading_history_entries(con, keeper_id=keeper, absorbed_ids=[absorbed])
    assert result["keeper_row"]["is_favorite"] == 1
