from __future__ import annotations

import asyncio
import csv
import io
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from afterword_engine import database as db_module
from auth_helpers import authenticated_headers
from afterword_engine.call_numbers import (
    extract_openlibrary_ddc,
    extract_openlibrary_lcc,
    normalize_call_number,
    normalize_ddc,
    normalize_lcc,
    resolve_effective_classification,
)
from afterword_engine.covers import _merge_catalog_match
from afterword_engine.database import (
    COPY_CALL_NUMBERS_MIGRATION_VERSION,
    COPY_DISPOSITION_REPLACEMENT_VALUE_MIGRATION_VERSION,
    MIGRATIONS,
    connect,
    initialize,
    rows,
    transaction,
)
from afterword_engine.ingestion import (
    _ReadWorkLookup,
    _persist_read_work_identity_updates,
    import_csv,
)
from afterword_engine.library_export import export_library_csv, export_library_json
from afterword_engine.main import app
from afterword_engine.quality import _open_library_match
from afterword_engine.subjects import extract_classification_subjects


@pytest.fixture
def database():
    initialize(seed_demo=False)
    return db_module.settings.db


def test_extract_classification_subjects_parses_ddc_and_lcc_prefixes():
    ddc, lcc = extract_classification_subjects(
        [
            "Fiction",
            "ddc: 823.914",
            "lcc: PR6062.E33",
            "History",
        ]
    )
    assert ddc == "823.914"
    assert lcc == "PR6062.E33"

    ddc_dewey, lcc_none = extract_classification_subjects(["Dewey: 523.1", "Astronomy"])
    assert ddc_dewey == "523.1"
    assert lcc_none is None

    ddc_numeric, _ = extract_classification_subjects(["940.53 -- World War II"])
    assert ddc_numeric == "940.53"


def test_effective_classification_precedence_and_override_fallback():
    # Work default used when no copies exist
    assert resolve_effective_classification([], work_ddc="813.54", work_lcc="PS3562.E42") == {
        "work_ddc": "813.54",
        "work_lcc": "PS3562.E42",
        "ddc": "813.54",
        "lcc": "PS3562.E42",
        "call_number": None,
    }
    # Primary copy overrides work default, while unset fields inherit work default
    copies = [
        {"is_primary": True, "ddc": "813.6", "lcc": None, "call_number": "FIC LEG"},
        {"is_primary": False, "ddc": "823.9", "lcc": "PR9999", "call_number": "SECOND"},
    ]
    assert resolve_effective_classification(
        copies, work_ddc="813.54", work_lcc="PS3562.E42"
    ) == {
        "work_ddc": "813.54",
        "work_lcc": "PS3562.E42",
        "ddc": "813.6",
        "lcc": "PS3562.E42",
        "call_number": "FIC LEG",
    }


def test_migrations_v90_and_v91_upgrade_populated_database_and_replay_startup(
    tmp_path, monkeypatch
):
    db_file = str(tmp_path / "upgrade_v89.db")
    monkeypatch.setattr(db_module.settings, "db", db_file)

    pre_v90 = [
        item
        for item in MIGRATIONS
        if item[0] < COPY_DISPOSITION_REPLACEMENT_VALUE_MIGRATION_VERSION
    ]
    monkeypatch.setattr(db_module, "MIGRATIONS", pre_v90)
    initialize(seed_demo=False)

    with transaction() as con:
        read_id = con.execute(
            "INSERT INTO reads(title, author, rating, source, owned, shelf_location) "
            "VALUES ('Dune', 'Frank Herbert', 5, 'manual', 1, 'Living Room / Top Shelf')"
        ).lastrowid
        con.execute(
            "INSERT INTO book_copies(read_id, is_primary, book_format, shelf_location) "
            "VALUES (?, 1, 'print', 'Living Room / Top Shelf')",
            (read_id,),
        )

    monkeypatch.setattr(db_module, "MIGRATIONS", MIGRATIONS)
    initialize(seed_demo=False)
    # Replay startup against populated data after both additive migrations.
    initialize(seed_demo=False)

    with connect() as con:
        copy_cols = {
            str(col["name"])
            for col in con.execute("PRAGMA table_info(book_copies)").fetchall()
        }
        rm_cols = {
            str(col["name"])
            for col in con.execute("PRAGMA table_info(read_metadata)").fetchall()
        }
        cq_cols = {
            str(col["name"])
            for col in con.execute("PRAGMA table_info(candidate_quality)").fetchall()
        }
        assert {
            "ddc",
            "lcc",
            "call_number",
            "replacement_value",
            "disposition_status",
            "deaccessioned_at",
            "disposal_proceeds",
        }.issubset(copy_cols)
        assert {"ddc", "lcc"}.issubset(rm_cols)
        assert {"ddc", "lcc"}.issubset(cq_cols)
        assert con.execute(
            "SELECT count(*) FROM schema_migrations WHERE version IN (?, ?)",
            (COPY_DISPOSITION_REPLACEMENT_VALUE_MIGRATION_VERSION,
             COPY_CALL_NUMBERS_MIGRATION_VERSION),
        ).fetchone()[0] == 2

        preserved_read = con.execute(
            "SELECT shelf_location FROM reads WHERE id=?", (read_id,)
        ).fetchone()
        preserved_copy = con.execute(
            "SELECT shelf_location, ddc, lcc, call_number FROM book_copies WHERE read_id=?",
            (read_id,),
        ).fetchone()
        assert preserved_read["shelf_location"] == "Living Room / Top Shelf"
        assert dict(preserved_copy) == {
            "shelf_location": "Living Room / Top Shelf",
            "ddc": None,
            "lcc": None,
            "call_number": None,
        }


def test_openlibrary_search_edition_and_work_metadata_extract_ddc_and_lcc(
    database,
):
    # 1. Open Library search extraction in quality._open_library_match
    ol_payload = {
        "docs": [
            {
                "title": "The Left Hand of Darkness",
                "author_name": ["Ursula K. Le Guin"],
                "key": "/works/OL59863W",
                "ddc": ["813.54", "813"],
                "lcc": ["PS3562.E42 L4"],
                "subject": ["Science fiction"],
                "language": ["eng"],
                "edition_count": 42,
            }
        ]
    }

    async def _run_ol_match():
        transport = httpx.MockTransport(
            lambda request: httpx.Response(200, json=ol_payload)
        )
        async with httpx.AsyncClient(transport=transport) as async_client:
            return await _open_library_match(
                "The Left Hand of Darkness",
                "Ursula K. Le Guin",
                async_client,
            )

    match = asyncio.run(_run_ol_match())
    assert match is not None
    assert match["ddc"] == "813.54"
    assert match["lcc"] == "PS3562.E42 L4"

    # 2. Open Library catalog match merge in covers._merge_catalog_match
    merged: dict[str, object] = {
        "title": "Piranesi",
        "author": "Susanna Clarke",
        "ddc": None,
        "lcc": None,
    }
    _merge_catalog_match(
        merged,
        {
            "ddc": "823.92",
            "lcc": "PR6103.L36",
        },
    )
    assert merged["ddc"] == "823.92"
    assert merged["lcc"] == "PR6103.L36"

    # 3. Open Library edition lookup extraction + persistence into read_metadata
    with transaction() as con:
        read_id = con.execute(
            "INSERT INTO reads(title, author, rating, isbn, source) "
            "VALUES ('The Dispossessed', 'Ursula K. Le Guin', 5, '9780061054884', 'manual')"
        ).lastrowid
        read = dict(con.execute("SELECT * FROM reads WHERE id=?", (read_id,)).fetchone())

    edition_payload = {
        "works": [{"key": "/works/OL59852W"}],
        "dewey_decimal_class": ["813.54"],
        "lc_classifications": ["PZ4.L518 Di"],
    }
    edition_ddc = extract_openlibrary_ddc(edition_payload.get("dewey_decimal_class"))
    edition_lcc = extract_openlibrary_lcc(edition_payload.get("lc_classifications"))
    assert edition_ddc == "813.54"
    assert edition_lcc == "PZ4.L518 Di"

    _persist_read_work_identity_updates(
        [_ReadWorkLookup(read, "OL59852W", "2026-01-01T00:00:00Z", edition_ddc, edition_lcc)]
    )
    meta_rows = rows(
        "SELECT ddc, lcc FROM read_metadata WHERE read_id=?", (read_id,)
    )
    assert meta_rows == [{"ddc": "813.54", "lcc": "PZ4.L518 Di"}]


def test_copy_endpoints_override_and_clear_call_numbers_for_reads_and_shortlist(
    database,
):
    with transaction() as con:
        read_id = con.execute(
            "INSERT INTO reads(title, author, rating, source, owned, shelf_location) "
            "VALUES ('Piranesi', 'Susanna Clarke', 5, 'manual', 1, 'Study / Shelf B')"
        ).lastrowid
        con.execute(
            "INSERT INTO read_metadata(read_id, verified_work_id, identity_provider, identity_provider_id, identity_hash, ddc, lcc) "
            "VALUES (?, '', 'openlibrary', 'OL1W', '', '823.92', 'PR6103.L36')",
            (read_id,),
        )
        source_id = con.execute(
            "INSERT INTO sources(name, url, kind, enabled) VALUES ('Test', 'https://example.org/rss', 'rss', 1)"
        ).lastrowid
        cand_id = con.execute(
            "INSERT INTO candidates(source_id, title, author, normalized_key, status, owned, shelf_location) "
            "VALUES (?, 'Jonathan Strange', 'Susanna Clarke', 'jonathan strange::susanna clarke', 'saved', 1, 'Hallway')"
            "",
            (source_id,),
        ).lastrowid
        con.execute(
            "INSERT OR REPLACE INTO candidate_quality(candidate_id, quality_status, ddc, lcc) "
            "VALUES (?, 'accepted', '823.92', 'PR6103.L36 J66')",
            (cand_id,),
        )

    client = TestClient(app, headers=authenticated_headers())

    # Initial reading history exposes work defaults
    history_payload = client.get("/api/reading-history").json()
    history_items = (
        history_payload["items"]
        if isinstance(history_payload, dict)
        else history_payload
    )
    item = next(row for row in history_items if row["id"] == read_id)
    assert item["work_ddc"] == "823.92"
    assert item["work_lcc"] == "PR6103.L36"
    assert item["ddc"] == "823.92"
    assert item["lcc"] == "PR6103.L36"
    assert item["call_number"] is None
    assert item["shelf_location"] == "Study / Shelf B"

    # Create primary copy with manual overrides
    created = client.post(
        f"/api/reading-history/{read_id}/copies",
        json={
            "book_format": "print",
            "shelf_location": "Study / Shelf B",
            "ddc": "823.9201",
            "lcc": "PR6103.L36 P57",
            "call_number": "FIC CLA",
            "is_primary": True,
        },
    )
    assert created.status_code == 200
    body = created.json()
    copy_id = body["copy"]["id"]
    assert body["ddc"] == "823.9201"
    assert body["lcc"] == "PR6103.L36 P57"
    assert body["call_number"] == "FIC CLA"
    assert body["shelf_location"] == "Study / Shelf B"

    # Clear copy DDC override -> falls back to work_ddc while keeping copy LCC & call_number
    cleared = client.put(
        f"/api/reading-history/{read_id}/copies/{copy_id}",
        json={"ddc": None},
    )
    assert cleared.status_code == 200
    cleared_body = cleared.json()
    assert cleared_body["copy"]["ddc"] is None
    assert cleared_body["ddc"] == "823.92"
    assert cleared_body["lcc"] == "PR6103.L36 P57"
    assert cleared_body["call_number"] == "FIC CLA"

    # Shortlist candidate copy override + clear
    cand_created = client.post(
        f"/api/recommendations/{cand_id}/copies",
        json={
            "book_format": "print",
            "ddc": "823.99",
            "call_number": "SF CLA",
            "is_primary": True,
        },
    )
    assert cand_created.status_code == 200
    cand_body = cand_created.json()
    assert cand_body["work_ddc"] == "823.92"
    assert cand_body["ddc"] == "823.99"
    assert cand_body["lcc"] == "PR6103.L36 J66"
    assert cand_body["call_number"] == "SF CLA"


def test_csv_import_export_round_trip_and_formula_neutralization(database):
    raw_csv = (
        "Title,Author,Rating,Date Read,Shelf Location,Dewey Decimal,LCC,Call Number\n"
        "A Wizard of Earthsea,Ursula K. Le Guin,5,2025-05-01,Living Room / Case 1,813.54,PZ7.L5215 Wi,FIC LEG\n"
        "Formula Book,Test Author,4,2025-05-02,Office,=813.54,+PS3562.E42,@CALL-1\n"
    ).encode("utf-8")

    result = import_csv(raw_csv)
    assert result["imported"] == 2

    # Verify DB separation between shelf_location and call_number
    read_row = rows(
        "SELECT id, shelf_location FROM reads WHERE title='A Wizard of Earthsea'"
    )[0]
    assert read_row["shelf_location"] == "Living Room / Case 1"
    copy_row = rows(
        "SELECT shelf_location, ddc, lcc, call_number FROM book_copies WHERE read_id=?",
        (read_row["id"],),
    )[0]
    assert copy_row == {
        "shelf_location": "Living Room / Case 1",
        "ddc": "813.54",
        "lcc": "PZ7.L5215 Wi",
        "call_number": "FIC LEG",
    }

    # Verify JSON & CSV export include DDC, LCC, Call Number and neutralize formulas
    json_payload = json.loads(export_library_json())
    exported_read = next(
        r for r in json_payload["reads"] if r["title"] == "A Wizard of Earthsea"
    )
    assert exported_read["ddc"] == "813.54"
    assert exported_read["lcc"] == "PZ7.L5215 Wi"
    assert exported_read["call_number"] == "FIC LEG"

    csv_text = export_library_csv()
    reader = list(csv.DictReader(io.StringIO(csv_text)))
    assert "DDC" in reader[0]
    assert "LCC" in reader[0]
    assert "Call Number" in reader[0]

    earthsea = next(r for r in reader if r["Title"] == "A Wizard of Earthsea")
    assert earthsea["Shelf Location"] == "Living Room / Case 1"
    assert earthsea["DDC"] == "813.54"
    assert earthsea["LCC"] == "PZ7.L5215 Wi"
    assert earthsea["Call Number"] == "FIC LEG"

    formula_row = next(r for r in reader if r["Title"] == "Formula Book")
    assert formula_row["DDC"].startswith("'")
    assert formula_row["LCC"].startswith("'")
    assert formula_row["Call Number"].startswith("'")

    # Round-trip re-import into a clean DB preserves DDC, LCC, Call Number and Shelf Location
    with transaction() as con:
        con.execute("DELETE FROM book_copies")
        con.execute("DELETE FROM reads")
    reimport = import_csv(csv_text.encode("utf-8"))
    assert reimport["imported"] == 2
    reimported_read = rows(
        "SELECT id, shelf_location FROM reads WHERE title='A Wizard of Earthsea'"
    )[0]
    reimported_copy = rows(
        "SELECT shelf_location, ddc, lcc, call_number FROM book_copies WHERE read_id=?",
        (reimported_read["id"],),
    )[0]
    assert reimported_copy == {
        "shelf_location": "Living Room / Case 1",
        "ddc": "813.54",
        "lcc": "PZ7.L5215 Wi",
        "call_number": "FIC LEG",
    }


def test_call_number_normalizers_collapse_whitespace():
    assert normalize_ddc("  813.54  ") == "813.54"
    assert normalize_lcc("  PS3562 .E42  ") == "PS3562 .E42"
    assert normalize_call_number("  FIC   LEG  ") == "FIC LEG"
    assert normalize_ddc("   ") is None
