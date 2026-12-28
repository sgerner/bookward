"""Catalog matches must not outlive their author evidence."""

import json

import pytest

from afterword_engine import ingestion
from afterword_engine.covers import _field_provenance
from afterword_engine.database import initialize, transaction
from afterword_engine.identity import book_openlibrary_work_id, read_metadata_identity_hash
from afterword_engine.publication_year_metadata import attach_publication_years
from afterword_engine.reading_history_duplicates import merge_reading_history_entries

ISBN = "9780307474278"
TITLE = "Synthetic Catalog Book"
PRIMARY = "Morgan Writer"
WORK = "/works/OL765W"
CHECKED = "2026-12-27T00:00:00+00:00"


def _read(con, rid):
    return dict(con.execute("SELECT * FROM reads WHERE id=?", (rid,)).fetchone())


def _seed(mode="google_isbn", coauthor="Taylor Other"):
    initialize(seed_demo=False)
    with transaction() as con:
        rid = con.execute(
            "INSERT INTO reads(title,author,additional_authors,isbn,rating,read_at,source,"
            "openlibrary_work_id,custom_cover_url) VALUES(?,?,?,?,4,'2024-01-01','goodreads_csv',?,?)",
            (TITLE, PRIMARY, coauthor, ISBN, WORK if mode == "openlibrary_work" else "",
             "https://example.org/custom.jpg"),
        ).lastrowid
        return _read(con, rid)


def _catalog(read, mode, catalog_author):
    provider = "google_books" if mode == "google_isbn" else "openlibrary"
    provider_id = "synthetic-volume" if provider == "google_books" else WORK
    fields = {
        "genres": _field_provenance(provider, provider_id, ["Science fiction"], kind="subjects"),
        "release_date": _field_provenance(
            provider, provider_id, "2001-01-01", source_field="first_publish_year",
        ),
    }
    source = {"provider": provider, "provider_id": provider_id}
    return {
        "work_id": read["openlibrary_work_id"],
        "catalog_title": TITLE, "genres": ["Science fiction"], "release_date": "2001-01-01",
        "metadata_provenance": {
            "fields": fields,
            "fetch_trace": [{**source, "status": "matched",
                             "query_kind": "verified_work_id" if read["openlibrary_work_id"] else "isbn"}],
            "source_payloads": [{**source, "payload": {
                "title": TITLE, "authors": [catalog_author], "identifiers": [ISBN],
                "genres": ["Science fiction"],
            }}],
        },
    }


def _persist(read, catalog, *, isbn_fallback=False):
    lookup = {**read, "openlibrary_work_id": ""} if isbn_fallback else read
    filtered, evidence, work_id = ingestion._verified_read_metadata(catalog, lookup)
    assert evidence
    return ingestion._persist_read_metadata_attempt(
        read, filtered, evidence, work_id, evidence["provider"], evidence["provider_id"],
        filtered["metadata_provenance"], filtered.get("description", ""), filtered.get("description_kind", ""),
        filtered["genres"], [], [], "",
        filtered["release_date"], "first_publication", CHECKED,
    )


def _cache_synopsis(mode):
    read = _seed(mode)
    catalog = _catalog(read, mode, "Taylor Other")
    synopsis = "An ornithologist photographs the albatross in remote island habitats."
    catalog.update(description=synopsis, description_kind="synopsis")
    source = catalog["metadata_provenance"]["source_payloads"][0]
    source["payload"]["description"] = synopsis
    catalog["metadata_provenance"]["fields"]["description"] = _field_provenance(
        source["provider"], source["provider_id"], synopsis, kind="synopsis", source_field="description",
    )
    assert _persist(read, catalog) == 1
    return read, synopsis


@pytest.mark.parametrize("mode", ["google_isbn", "openlibrary_work"])
def test_similarity_synopsis_requires_the_current_read_and_matching_field(mode):
    from afterword_engine.lexical import document

    read, synopsis = _cache_synopsis(mode)
    original = document(read)
    with transaction() as con:
        changes = con.total_changes
        ingestion.attach_verified_read_synopses(con, [read])
        assert read["catalog_synopsis"] == synopsis
        assert original == document(read)
        for mutation in (
            {"exclude_from_recommendations": 1},
            {"additional_authors": "A Different Writer"},
            {"isbn": "9780306406157"},
            {"title": "A different story"},
        ):
            updated = {**read, **mutation}
            ingestion.attach_verified_read_synopses(con, [updated])
            assert "catalog_synopsis" not in updated
        assert con.total_changes == changes


@pytest.mark.parametrize("damage", [
    "stale", "kind", "provider", "missing", "changed", "ledger", "confidence", "work", "value", "payload",
])
def test_untrusted_synopsis_stays_out_of_local_similarity(damage):
    read, _ = _cache_synopsis("openlibrary_work")
    with transaction() as con:
        if damage in {"stale", "kind", "value", "work"}:
            change = {
                "stale": "identity_hash='old'",
                "kind": "description_kind='opening_sentence'",
                "value": "description='Edited'",
                "work": "verified_work_id='/works/OL22W'",
            }[damage]
            con.execute(f"UPDATE read_metadata SET {change} WHERE read_id=?", (read["id"],))
        elif damage in {"ledger", "confidence"}:
            statement = "DELETE FROM" if damage == "ledger" else "UPDATE"
            set_clause = "" if damage == "ledger" else "SET confidence=0.5"
            con.execute(
                f"{statement} metadata_field_provenance {set_clause} "
                "WHERE entity_type='read' AND entity_id=? AND field='description'", (read["id"],),
            )
        else:
            provenance = json.loads(con.execute(
                "SELECT metadata_provenance FROM read_metadata WHERE read_id=?", (read["id"],),
            ).fetchone()[0])
            field = provenance["fields"]["description"]
            if damage == "payload":
                provenance["source_payloads"] = []
            elif damage == "missing":
                field.pop("value_sha256")
            elif damage == "changed":
                field["value_sha256"] = "changed"
            else:
                field["provider_id"] = "/works/OL44W"
            con.execute(
                "UPDATE read_metadata SET metadata_provenance=? WHERE read_id=?",
                (json.dumps(provenance), read["id"]),
            )
        ingestion.attach_verified_read_synopses(con, [read])
        assert "catalog_synopsis" not in read


def _reimport(con):
    reconciler = ingestion.ExistingReadReconciler(con)
    reconciler.upsert_import_batch([
        (TITLE, PRIMARY, "Unrelated Person", 4, "2024-01-01", ISBN, "goodreads_csv")
    ])
    return reconciler.items[0]


def _assert_catalog(con, read, *, retained, has_work):
    ingestion.attach_verified_read_subjects(con, [read])
    attach_publication_years(con, [read], [])
    assert read.get("catalog_subjects", []) == (["Science fiction"] if retained else [])
    assert read["publication_work_id"] == (WORK if has_work else None)
    assert read["first_publication_year"] == (2001 if has_work else None)
    assert read["custom_cover_url"] == "https://example.org/custom.jpg"
    if not retained:
        assert not read["openlibrary_work_id"]
        assert not con.execute("SELECT 1 FROM read_metadata WHERE read_id=?", (read["id"],)).fetchone()
        assert not con.execute(
            "SELECT 1 FROM metadata_field_provenance WHERE entity_type='read' AND entity_id=?",
            (read["id"],),
        ).fetchone()


@pytest.mark.parametrize("mode", ["openlibrary_work", "openlibrary_isbn", "google_isbn"])
@pytest.mark.parametrize("primary_remains_valid", [False, True])
def test_reimport_rechecks_catalog_authors(mode, primary_remains_valid):
    before = _seed(mode)
    metadata = _catalog(before, mode, PRIMARY if primary_remains_valid else "Taylor Other")
    assert _persist(before, metadata)
    with transaction() as con:
        _assert_catalog(con, before, retained=True, has_work=mode != "google_isbn")
        projected = _reimport(con)
        after = _read(con, before["id"])
        assert after["additional_authors"] == "Unrelated Person"
        assert bool(ingestion._verified_read_metadata(metadata, after)[1]) is primary_remains_valid
        has_work = primary_remains_valid and mode != "google_isbn"
        assert book_openlibrary_work_id(projected) == (WORK if has_work else "")
        _assert_catalog(con, after, retained=primary_remains_valid, has_work=has_work)


@pytest.mark.parametrize("keep_cached_read", [True, False])
@pytest.mark.parametrize("catalog_author", ["Kate Atkinson", PRIMARY])
def test_merge_uses_final_author_list_for_keeper_and_absorbed(keep_cached_read, catalog_author):
    read = _seed(coauthor="Atkinson, Kate")
    catalog = _catalog(read, "google_isbn", catalog_author)
    assert _persist(read, catalog)
    with transaction() as con:
        other = con.execute(
            "INSERT INTO reads(title,author,additional_authors,isbn,rating,source) "
            "VALUES(?,?,'Other Writer',?,4,'manual')", (TITLE + ": Edition", PRIMARY, ISBN)
        ).lastrowid
        keeper, absorbed = (read["id"], other) if keep_cached_read else (other, read["id"])
        merge_reading_history_entries(con, keeper_id=keeper, absorbed_ids=[absorbed])
        after = _read(con, keeper)
        assert "Atkinson, Kate" in after["additional_authors"]
        assert "Other Writer" in after["additional_authors"]
        _assert_catalog(con, after, retained=catalog_author == PRIMARY, has_work=False)


@pytest.mark.parametrize("missing_payload", [False, True])
def test_reimport_rechecks_all_subject_sources_even_when_the_identity_provider_still_matches(
    missing_payload,
):
    read = _seed()
    catalog = _catalog(read, "openlibrary_isbn", PRIMARY)
    other = _catalog(read, "google_isbn", "Taylor Other")["metadata_provenance"]
    provenance = catalog["metadata_provenance"]
    provenance["source_payloads"].extend(other["source_payloads"])
    provenance["fetch_trace"].extend(other["fetch_trace"])
    original = provenance["fields"]["genres"]
    provenance["fields"]["genres"] = {**original, "sources": [original, other["fields"]["genres"]]}
    assert _persist(read, catalog)
    with transaction() as con:
        stored = con.execute("SELECT * FROM read_metadata WHERE read_id=?", (read["id"],)).fetchone()
        assert stored["identity_provider"] == "openlibrary"
        if missing_payload:
            saved = json.loads(stored["metadata_provenance"])
            saved["source_payloads"] = saved["source_payloads"][:1]
            con.execute("UPDATE read_metadata SET metadata_provenance=? WHERE read_id=?",
                        (json.dumps(saved), read["id"]))
        _assert_catalog(con, read, retained=True, has_work=True)
        _reimport(con)
        _assert_catalog(con, _read(con, read["id"]), retained=False, has_work=False)


def test_inflight_metadata_fetch_cannot_restore_an_old_coauthor_match():
    read = _seed()
    metadata = _catalog(read, "google_isbn", "Taylor Other")
    with transaction() as con:
        _reimport(con)
    assert _persist(read, metadata) == 0
    with transaction() as con:
        _assert_catalog(con, _read(con, read["id"]), retained=False, has_work=False)


@pytest.mark.parametrize("with_legacy_cache", [True, False])
def test_replaced_coauthor_preserves_independent_work_id_and_classifications(with_legacy_cache):
    read = _seed("openlibrary_work")
    with transaction() as con:
        con.execute("UPDATE reads SET openlibrary_lookup_attempted_at=?", (CHECKED,))
        if with_legacy_cache:
            con.execute(
                "INSERT INTO read_metadata(read_id,verified_work_id,identity_provider,identity_provider_id,"
                "identity_hash,ddc) VALUES(?,?,'openlibrary',?,?,'813.54')",
                (read["id"], WORK, WORK, read_metadata_identity_hash(read)),
            )
        projected = _reimport(con)
        after = _read(con, read["id"])
        assert after["openlibrary_lookup_attempted_at"] == CHECKED
        assert book_openlibrary_work_id(projected) == after["openlibrary_work_id"] == WORK
        if with_legacy_cache:
            assert con.execute("SELECT ddc FROM read_metadata").fetchone()[0] == "813.54"


@pytest.mark.parametrize("author", [PRIMARY, "Taylor Other"])
@pytest.mark.parametrize("negative_refresh", [True, False])
def test_edition_lookup_keeps_author_evidence_through_failed_metadata_fetch(author, negative_refresh):
    read = _seed()
    update = ingestion._ReadWorkLookup(read, WORK, CHECKED, "813.54", None, (author,))
    assert ingestion._persist_read_work_identity_updates([update]) == (1, False)
    assert ingestion.read_metadata_refresh_remaining() == 1
    if negative_refresh:
        with transaction() as con:
            existing = _read(con, read["id"])
        ingestion._persist_read_metadata_attempt(
            existing, {}, {}, "", "", "", {"attempt_status": "no_verified_record", "source_payloads": []},
            "", "", [], [], [], "", "", "", CHECKED,
        )
    with transaction() as con:
        projected = _reimport(con)
        after = _read(con, read["id"])
        if author == PRIMARY:
            assert book_openlibrary_work_id(projected) == after["openlibrary_work_id"] == WORK
            assert con.execute("SELECT ddc FROM read_metadata").fetchone()[0] == "813.54"
        else:
            assert not after["openlibrary_lookup_attempted_at"]
            assert not book_openlibrary_work_id(projected)
            _assert_catalog(con, after, retained=False, has_work=False)


def test_merge_preserves_payloadless_work_with_equivalent_primary_author():
    read = _seed("openlibrary_work")
    with transaction() as con:
        keeper = con.execute(
            "INSERT INTO reads(title,author,rating,source) VALUES(?,'M. Writer',5,'manual')",
            (TITLE,),
        ).lastrowid
        merge_reading_history_entries(con, keeper_id=keeper, absorbed_ids=[read["id"]])
        assert _read(con, keeper)["openlibrary_work_id"] == WORK


@pytest.mark.parametrize("work_author", [None, PRIMARY, "Taylor Other"])
@pytest.mark.parametrize("isbn_author", [PRIMARY, "Taylor Other"])
def test_title_variant_validates_work_and_isbn_matches_separately(work_author, isbn_author):
    read = _seed()
    authors = (work_author,) if work_author else ()
    update = ingestion._ReadWorkLookup(read, WORK, CHECKED, "813.54", None, authors)
    assert ingestion._persist_read_work_identity_updates([update]) == (1, False)
    with transaction() as con:
        current = _read(con, read["id"])
    assert _persist(current, _catalog(read, "google_isbn", isbn_author), isbn_fallback=True)
    with transaction() as con:
        projected = _reimport(con)
        after = _read(con, read["id"])
        work_retained = work_author != "Taylor Other"
        assert book_openlibrary_work_id(projected) == (WORK if work_retained else "")
        if work_retained:
            ingestion.attach_verified_read_subjects(con, [after])
            assert after.get("catalog_subjects", []) == (["Science fiction"] if isbn_author == PRIMARY else [])
            record = con.execute("SELECT * FROM read_metadata").fetchone()
            assert record["ddc"] == "813.54"
            if isbn_author != PRIMARY:
                assert record["metadata_checked_at"] is None
                assert json.loads(record["metadata_provenance"]).get("work_lookup_authors", []) == list(authors)
        else:
            _assert_catalog(con, after, retained=False, has_work=False)


@pytest.mark.parametrize("work_id", ["", WORK])
@pytest.mark.parametrize("field,value", [
    ("additional_authors", "Another Author"), ("isbn", "9780441172719"),
    ("openlibrary_work_id", "/works/OL99W"), ("title", "Corrected Title"),
])
def test_inflight_work_lookup_does_not_stamp_a_corrected_read(work_id, field, value):
    read = _seed()
    with transaction() as con:
        con.execute(f"UPDATE reads SET {field}=? WHERE id=?", (value, read["id"]))
        before_return = _read(con, read["id"])
    update = ingestion._ReadWorkLookup(read, work_id, CHECKED, "813.54", "PS3552")
    assert ingestion._persist_read_work_identity_updates([update]) == (0, True)
    with transaction() as con:
        assert _read(con, read["id"]) == before_return
        assert not con.execute("SELECT 1 FROM read_metadata").fetchone()


def test_inflight_author_mismatch_cannot_clear_current_work():
    read = _seed("openlibrary_work")
    with transaction() as con:
        con.execute("UPDATE reads SET additional_authors='New Writer' WHERE id=?", (read["id"],))
    assert not ingestion._clear_contradicted_read_work_id(read)
    with transaction() as con:
        assert _read(con, read["id"])["openlibrary_work_id"] == WORK
