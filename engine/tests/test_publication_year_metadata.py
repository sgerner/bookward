from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sqlite3

import pytest

from afterword_engine.config import settings
from afterword_engine.database import initialize, normalize_key, transaction
from afterword_engine.identity import read_metadata_identity_hash
from afterword_engine.ingestion import read_identity_rows_with_current_verified_work_ids
from afterword_engine.publication_year_metadata import attach_publication_years


@pytest.fixture()
def database(tmp_path: Path):
    settings.db = str(tmp_path / "publication-year.db")
    initialize()
    return settings.db


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _insert_ledger(con, entity_type, entity_id, field, work_id, publication_value, source_field):
    source_payload = {
        "field": field,
        "field_provenance": {
            "provider": "openlibrary",
            "provider_id": work_id,
            "source_field": field,
        },
        # This is the shape persisted in metadata_field_provenance.source_payload.
        "payload": {
            "key": work_id,
            "publication_date": publication_value,
            "publication_date_source_field": source_field,
        },
    }
    con.execute(
        "INSERT INTO metadata_field_provenance("
        "entity_type,entity_id,field,provider,provider_id,source_payload) "
        "VALUES(?,?,?,?,?,?)",
        (
            entity_type,
            entity_id,
            field,
            "openlibrary",
            work_id,
            json.dumps(source_payload, sort_keys=True),
        ),
    )


def _insert_candidate(con, title, work_id, *, release_date=""):
    source_id = con.execute(
        "SELECT id FROM sources WHERE url='builtin://upcoming'"
    ).fetchone()[0]
    candidate_id = con.execute(
        "INSERT INTO candidates(title,author,release_date,normalized_key,source_id) "
        "VALUES(?,?,?,?,?)",
        (title, "A Writer", release_date, normalize_key(title, "A Writer"), source_id),
    ).lastrowid
    con.execute(
        "UPDATE candidate_quality SET quality_status='accepted',provider='openlibrary',"
        "provider_id=?,work_id=? WHERE candidate_id=?",
        (work_id, work_id, candidate_id),
    )
    return int(candidate_id)


def _insert_read(con, title, work_id, *, read_at="2024-01-01", release_date="1984-01-01"):
    read_id = con.execute(
        "INSERT INTO reads(title,author,rating,read_at,source,openlibrary_work_id) "
        "VALUES(?,?,5,?,'fixture',?)",
        (title, "A Reader", read_at, work_id),
    ).lastrowid
    read = dict(con.execute("SELECT * FROM reads WHERE id=?", (read_id,)).fetchone())
    provenance = {
        "fields": {
            "release_date": {
                "provider": "openlibrary",
                "provider_id": work_id,
                "source_field": "first_publish_date",
                "value_sha256": _hash(release_date),
            }
        }
    }
    identity_hash = read_metadata_identity_hash(read)
    con.execute(
        "INSERT INTO read_metadata(read_id,verified_work_id,identity_hash,release_date,metadata_provenance) "
        "VALUES(?,?,?,?,?)",
        (read_id, work_id, identity_hash, release_date, json.dumps(provenance)),
    )
    return read


def _insert_projected_read(con):
    work_id = "/works/OL765W"
    read_id = con.execute(
        "INSERT INTO reads(title,author,isbn,rating,read_at,source) "
        "VALUES('Projected Read','A Reader','9780140328721',5,'2024-01-01','fixture')"
    ).lastrowid
    read = dict(con.execute("SELECT * FROM reads WHERE id=?", (read_id,)).fetchone())
    provenance = {"fields": {"release_date": {
        "provider": "openlibrary", "provider_id": work_id,
        "source_field": "first_publish_year", "value_sha256": _hash("1984-01-01"),
    }}}
    con.execute(
        "INSERT INTO read_metadata(read_id,verified_work_id,identity_provider,"
        "identity_provider_id,identity_hash,release_date,metadata_provenance) "
        "VALUES(?,?,'openlibrary',?,?,?,?)",
        (read_id, work_id, work_id, read_metadata_identity_hash(read),
         "1984-01-01", json.dumps(provenance)),
    )
    metadata = dict(con.execute("SELECT * FROM read_metadata WHERE read_id=?", (read_id,)).fetchone())
    projected = read_identity_rows_with_current_verified_work_ids([read], [metadata])[0]
    assert projected["quality_work_id"] == work_id
    return read, metadata, projected


def test_projected_metadata_work_identity_preserves_publication_year(database):
    with transaction() as con:
        read, _, projected = _insert_projected_read(con)
        attach_publication_years(con, [read, projected], [])
    assert [(r["first_publication_year"], r["publication_work_id"]) for r in (read, projected)] == [
        (1984, "/works/OL765W"), (1984, "/works/OL765W"),
    ]


@pytest.mark.parametrize("change", [
    {"title": "Changed title"},
    {"isbn": "9780140328722"},
    {"openlibrary_work_id": "/works/OL999W"},
    {"quality_work_id": "/works/OL999W"},
    {"work_id": "/works/OL999W"},
    {"quality_openlibrary_work_id": "/works/OL999W"},
    {"quality_provider": "google_books"},
    {"read_metadata_work_id": "/works/OL999W"},
    {"read_metadata_identity_provider": "google_books"},
    {"read_metadata_identity_provider_id": "/works/OL999W"},
    {"read_metadata_identity_hash": "stale"},
])
def test_projected_read_rejects_stale_or_conflicting_identity(database, change):
    with transaction() as con:
        _, _, projected = _insert_projected_read(con)
        projected.update(change)
        attach_publication_years(con, [projected], [])
    assert projected["first_publication_year"] is None
    assert projected["publication_work_id"] is None


def test_projected_read_rejects_metadata_changed_after_projection(database):
    with transaction() as con:
        _, _, projected = _insert_projected_read(con)
        con.execute("UPDATE read_metadata SET identity_hash='stale' WHERE read_id=?", (projected["id"],))
        attach_publication_years(con, [projected], [])
    assert projected["first_publication_year"] is None
    assert projected["publication_work_id"] is None


def test_raw_work_identity_does_not_mask_conflicting_projection(database):
    with transaction() as con:
        read = _insert_read(con, "Raw Work Read", "/works/OL123W")
        read["quality_work_id"] = "/works/OL999W"
        read["quality_provider"] = "openlibrary"
        attach_publication_years(con, [read], [])
    assert read["first_publication_year"] is None
    assert read["publication_work_id"] is None


def test_projected_read_rejects_changed_metadata_provider(database):
    with transaction() as con:
        _, _, projected = _insert_projected_read(con)
        con.execute(
            "UPDATE read_metadata SET identity_provider_id='/works/OL999W' WHERE read_id=?",
            (projected["id"],),
        )
        attach_publication_years(con, [projected], [])
    assert projected["first_publication_year"] is None
    assert projected["publication_work_id"] is None


def test_single_book_and_batch_read_year_projection_match(database):
    from afterword_engine.scoring import _load_library_status_context, _prepare_single_book_scoring_item

    with transaction() as con:
        read, _, _ = _insert_projected_read(con)
        batch_read = dict(read)
        attach_publication_years(con, [batch_read], [])
    projected = _load_library_status_context([read])["projected_reads"]
    _prepare_single_book_scoring_item(projected, {"title": "New Book", "author": "A Writer"}, None)
    assert projected[0]["first_publication_year"] == batch_read["first_publication_year"] == 1984
    assert projected[0]["publication_work_id"] == batch_read["publication_work_id"] == "/works/OL765W"


def test_loads_hash_verified_read_and_original_work_payload_candidate(database):
    work_id = "/works/OL123W"
    with transaction() as con:
        read = _insert_read(con, "A Read Novel", work_id)
        candidate_id = _insert_candidate(
            con, "An Unread Novel", "/works/OL456W", release_date="2018-06-01"
        )
        _insert_ledger(
            con,
            "candidate",
            candidate_id,
            "description",
            "/works/OL456W",
            "1984",
            "first_publish_year",
        )
        # The candidate's edition-level release date must not override its
        # explicitly retained work-level first-publication payload.
        _insert_ledger(
            con,
            "candidate",
            candidate_id,
            "release_date",
            "/works/OL456W",
            "2018-06-01",
            "publishedDate",
        )
        candidates = [{
            "id": candidate_id,
            "quality_work_id": "/works/OL456W",
            "release_date": "2018-06-01",
        }]

        attach_publication_years(con, [read], candidates)

    assert read["first_publication_year"] == 1984
    assert candidates[0]["first_publication_year"] == 1984


def test_rejects_edition_fields_mismatched_work_ids_and_stale_read_identity(database):
    with transaction() as con:
        read = _insert_read(con, "A Dated Read", "/works/OL123W")
        future_read = _insert_read(
            con, "A Future Dated Read", "/works/OL124W", read_at="1980-01-01"
        )
        stale_read = _insert_read(con, "A Stale Read", "/works/OL125W")
        con.execute(
            "UPDATE read_metadata SET identity_hash='stale' WHERE read_id=?",
            (stale_read["id"],),
        )
        edition_candidate_id = _insert_candidate(
            con, "Edition Date Only", "/works/OL201W", release_date="2018-06-01"
        )
        mismatch_candidate_id = _insert_candidate(
            con, "Mismatched Work", "/works/OL202W"
        )
        _insert_ledger(
            con,
            "candidate",
            edition_candidate_id,
            "release_date",
            "/works/OL201W",
            "2018-06-01",
            "publishedDate",
        )
        _insert_ledger(
            con,
            "candidate",
            mismatch_candidate_id,
            "description",
            "/works/OL-otherW",
            "1984",
            "first_publish_year",
        )
        candidates = [
            {"id": edition_candidate_id, "quality_work_id": "/works/OL201W", "release_date": "2018-06-01"},
            {"id": mismatch_candidate_id, "quality_work_id": "/works/OL202W"},
        ]
        reads = [read, future_read, stale_read]

        attach_publication_years(con, reads, candidates)

    assert reads[0]["first_publication_year"] == 1984
    assert reads[1]["first_publication_year"] is None
    assert reads[2]["first_publication_year"] is None
    assert [item["first_publication_year"] for item in candidates] == [None, None]


def test_conflicting_verified_work_years_fail_closed(database):
    work_id = "/works/OL303W"
    with transaction() as con:
        candidate_id = _insert_candidate(
            con, "Conflicting Evidence", work_id, release_date="1984-01-01"
        )
        direct = {
            "field": "release_date",
            "field_provenance": {
                "provider": "openlibrary",
                "provider_id": work_id,
                "source_field": "first_publish_date",
                "value_sha256": _hash("1984-01-01"),
            },
            "payload": {
                "key": work_id,
                "publication_date": "1984-01-01",
                "publication_date_source_field": "first_publish_date",
            },
        }
        con.execute(
            "INSERT INTO metadata_field_provenance("
            "entity_type,entity_id,field,provider,provider_id,source_payload) "
            "VALUES('candidate',?,'release_date','openlibrary',?,?)",
            (candidate_id, work_id, json.dumps(direct)),
        )
        _insert_ledger(
            con,
            "candidate",
            candidate_id,
            "description",
            work_id,
            "1985",
            "first_publish_year",
        )
        candidate = {
            "id": candidate_id,
            "quality_work_id": work_id,
            "release_date": "1984-01-01",
            "first_publication_year": 1990,
        }

        attach_publication_years(con, [], [candidate])

    assert candidate["first_publication_year"] is None


def test_attach_publication_years_coerces_none_read_fields_consistently(database):
    work_id = "/works/OL777W"
    with transaction() as con:
        read = _insert_read(con, "", work_id)
        partial_read = {
            "id": read["id"],
            "title": None,
            "author": None,
            "isbn": None,
            "read_at": "2024-01-01",
            "openlibrary_work_id": work_id,
        }
        con.execute(
            "UPDATE read_metadata SET identity_hash=? WHERE read_id=?",
            (read_metadata_identity_hash(partial_read), read["id"]),
        )
        attach_publication_years(con, [partial_read], [])

    assert partial_read["first_publication_year"] == 1984
    assert partial_read["publication_work_id"] == work_id


def test_rejects_future_candidate_work_years_beyond_next_year_and_ignores_other_providers(database):
    from datetime import UTC, datetime

    next_year = datetime.now(UTC).date().year + 1
    far_future_year = 2099
    with transaction() as con:
        near_id = _insert_candidate(
            con, "Forthcoming Work", "/works/OL801W", release_date=f"{next_year}-01-01"
        )
        _insert_ledger(
            con,
            "candidate",
            near_id,
            "release_date",
            "/works/OL801W",
            str(next_year),
            "first_publish_year",
        )
        con.execute(
            "INSERT INTO metadata_field_provenance("
            "entity_type,entity_id,field,provider,provider_id,source_payload) "
            "VALUES('candidate',?,'release_date','source','1','{}')",
            (near_id,),
        )

        far_id = _insert_candidate(
            con, "Polluted Future Work", "/works/OL802W", release_date=f"{far_future_year}-01-01"
        )
        _insert_ledger(
            con,
            "candidate",
            far_id,
            "release_date",
            "/works/OL802W",
            str(far_future_year),
            "first_publish_year",
        )

        items = [
            {"id": near_id, "quality_work_id": "/works/OL801W", "release_date": f"{next_year}-01-01"},
            {"id": far_id, "quality_work_id": "/works/OL802W", "release_date": f"{far_future_year}-01-01"},
        ]
        attach_publication_years(con, [], items)

    assert items[0]["first_publication_year"] == next_year
    assert items[0]["publication_work_id"] == "/works/OL801W"
    assert items[1]["first_publication_year"] is None
    assert items[1]["publication_work_id"] is None


def test_attach_publication_years_tolerates_missing_provenance_table():
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    try:
        con.execute(
            "CREATE TABLE read_metadata(read_id INTEGER PRIMARY KEY, "
            "verified_work_id TEXT, identity_hash TEXT, release_date TEXT, "
            "metadata_provenance TEXT)"
        )
        con.execute(
            "CREATE TABLE candidate_quality(candidate_id INTEGER PRIMARY KEY, "
            "quality_status TEXT, provider TEXT, work_id TEXT)"
        )
        con.execute(
            "INSERT INTO candidate_quality VALUES(10, 'accepted', 'openlibrary', '/works/OL1W')"
        )
        read = {"id": 1, "title": "A Read", "author": "A Writer", "read_at": "2024-01-01"}
        candidate = {"id": 10, "release_date": "1984-01-01"}
        attach_publication_years(con, [read], [candidate])
    finally:
        con.close()
    assert read["first_publication_year"] is None
    assert candidate["first_publication_year"] is None
    assert candidate["publication_work_id"] is None


def test_attach_publication_years_propagates_other_provenance_errors():
    class _Cursor:
        def fetchall(self):
            return []

    class _LockedProvenanceDb:
        def execute(self, sql, *args):
            if "candidate_quality" in sql:
                return _Cursor()
            raise sqlite3.OperationalError("database is locked")

    candidate = {"id": 10, "release_date": "1984-01-01"}
    with pytest.raises(sqlite3.OperationalError, match="database is locked"):
        attach_publication_years(_LockedProvenanceDb(), [], [candidate])


def test_attach_publication_years_guards_publication_work_id_on_openlibrary_provider(
    database,
):
    with transaction() as con:
        cases = [
            ("Google Books Row", "/works/OL901W", "google_books", "gb-123"),
            ("Mismatched OL Provider ID", "/works/OL902W", "openlibrary", "/works/OL999W"),
            ("Missing OL Provider ID", "/works/OL903W", "openlibrary", ""),
            ("Empty Provider Without Verified Year", "/works/OL904W", "", ""),
            ("Matching OL Provider", "/works/OL905W", "openlibrary", "/works/OL905W"),
        ]
        reads = []
        for title, work_id, provider, provider_id in cases:
            read_id = int(
                con.execute(
                    "INSERT INTO reads(title, author, rating, read_at, source) "
                    "VALUES(?, 'A Reader', 5, '2024-01-01', 'fixture')",
                    (title,),
                ).lastrowid
                or 0
            )
            read = dict(
                con.execute("SELECT * FROM reads WHERE id=?", (read_id,)).fetchone()
            )
            con.execute(
                "INSERT INTO read_metadata(read_id, verified_work_id, identity_provider, "
                "identity_provider_id, identity_hash) VALUES(?, ?, ?, ?, ?)",
                (
                    read_id,
                    work_id,
                    provider,
                    provider_id,
                    read_metadata_identity_hash(read),
                ),
            )
            reads.append(read)

        attach_publication_years(con, reads, [])

    assert reads[0]["publication_work_id"] is None
    assert reads[1]["publication_work_id"] is None
    assert reads[2]["publication_work_id"] is None
    assert reads[3]["publication_work_id"] is None
    assert reads[4]["publication_work_id"] == "/works/OL905W"
