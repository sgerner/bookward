from __future__ import annotations

import csv
import io
import sqlite3
import zipfile
from pathlib import Path

from auth_helpers import authenticated_headers
import pytest
from fastapi.testclient import TestClient

from afterword_engine import profiles
from afterword_engine.book_link_transfers import (
    transfer_book_custom_field_values_in_connection,
    transfer_book_links_in_connection,
)
from afterword_engine.config import settings
from afterword_engine.custom_fields import (
    MAX_CUSTOM_FIELD_DEFINITIONS,
    MAX_CUSTOM_FIELD_OPTIONS,
    MAX_CUSTOM_FIELD_TEXT_LENGTH,
    create_custom_field_definition,
    get_book_custom_field_values,
    set_book_custom_field_values,
)
from afterword_engine.database import (
    CANDIDATE_USER_LINK_RETENTION_REFS,
    CUSTOM_FIELDS_MIGRATION_VERSION,
    MIGRATIONS,
    PUBLISHER_IMPRINT_MIGRATION_VERSION,
    connect,
    initialize,
)
from afterword_engine.library_export import (
    LIBRARY_CSV_HEADERS,
    build_library_export_payload,
    export_library_csv,
    export_library_markdown_zip,
)
from afterword_engine.library_search import search_library
from afterword_engine.main import app


@pytest.fixture()
def database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    db_path = tmp_path / "test_custom_fields.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    monkeypatch.setattr(settings, "backup_dir", "")
    initialize(seed_demo=False)
    profiles.initialize_auth()
    return db_path


def _insert_candidate(con: sqlite3.Connection, title: str, author: str, status: str = "saved") -> int:
    cursor = con.execute(
        "INSERT INTO candidates (title, author, normalized_key, status) VALUES (?, ?, ?, ?)",
        (title, author, f"{title.lower()}::{author.lower()}", status),
    )
    return int(cursor.lastrowid or 0)


def _insert_read(con: sqlite3.Connection, title: str, author: str) -> int:
    cursor = con.execute(
        "INSERT INTO reads (title, author, rating, source) VALUES (?, ?, ?, ?)",
        (title, author, 4.5, "manual"),
    )
    return int(cursor.lastrowid or 0)


def test_migration_110_upgrades_from_109_idempotently(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    db_path = tmp_path / "upgrade_109_to_110.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    monkeypatch.setattr(settings, "backup_dir", "")

    initialize(seed_demo=False)
    # Simulate an existing DB at migration 109 by dropping 110 tables and version row.
    with connect() as con:
        con.execute("DROP TABLE book_custom_field_values")
        con.execute("DROP TABLE custom_field_definitions")
        con.execute(
            "DELETE FROM schema_migrations WHERE version = ?",
            (CUSTOM_FIELDS_MIGRATION_VERSION,),
        )
        max_before = con.execute("SELECT MAX(version) AS v FROM schema_migrations").fetchone()["v"]
        assert max_before == PUBLISHER_IMPRINT_MIGRATION_VERSION

    # Re-running initialize upgrades cleanly from 109 -> 110.
    initialize(seed_demo=False)
    # Running initialize a second time is idempotent.
    initialize(seed_demo=False)

    with connect() as con:
        applied = {
            r["version"]
            for r in con.execute("SELECT version FROM schema_migrations").fetchall()
        }
        assert CUSTOM_FIELDS_MIGRATION_VERSION in applied
        assert MIGRATIONS[-1][0] >= CUSTOM_FIELDS_MIGRATION_VERSION
        tables = {
            r["name"]
            for r in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        assert "custom_field_definitions" in tables
        assert "book_custom_field_values" in tables
        assert ("book_custom_field_values", "candidate_id") in CANDIDATE_USER_LINK_RETENTION_REFS


def test_custom_fields_crud_reorder_caps_and_cascade_delete(database: Path):
    with TestClient(app) as client:
        headers = authenticated_headers()

        # Create all 5 field types.
        r_text = client.post(
            "/api/custom-fields",
            json={"label": "Gift giver", "field_type": "text"},
            headers=headers,
        )
        assert r_text.status_code == 201, r_text.text
        f_text = r_text.json()
        assert f_text["slug"] == "gift_giver"

        r_bool = client.post(
            "/api/custom-fields",
            json={"label": "Signed copy", "field_type": "boolean"},
            headers=headers,
        )
        assert r_bool.status_code == 201
        f_bool = r_bool.json()

        r_num = client.post(
            "/api/custom-fields",
            json={"label": "Printing number", "field_type": "number"},
            headers=headers,
        )
        assert r_num.status_code == 201
        f_num = r_num.json()

        r_date = client.post(
            "/api/custom-fields",
            json={"label": "Signed date", "field_type": "date"},
            headers=headers,
        )
        assert r_date.status_code == 201
        f_date = r_date.json()

        r_select = client.post(
            "/api/custom-fields",
            json={
                "label": "Book club",
                "field_type": "select",
                "options": ["January 2026", "February 2026"],
            },
            headers=headers,
        )
        assert r_select.status_code == 201
        f_select = r_select.json()
        assert f_select["options"] == ["January 2026", "February 2026"]

        # Rename and edit select options.
        r_upd = client.put(
            f"/api/custom-fields/{f_select['id']}",
            json={
                "label": "Book club month",
                "options": ["January 2026", "February 2026", "March 2026"],
            },
            headers=headers,
        )
        assert r_upd.status_code == 200
        assert r_upd.json()["label"] == "Book club month"
        assert r_upd.json()["options"] == ["January 2026", "February 2026", "March 2026"]

        # Reorder fields.
        new_order = [f_select["id"], f_bool["id"], f_text["id"], f_num["id"], f_date["id"]]
        r_reorder = client.put(
            "/api/custom-fields/reorder",
            json={"ordered_ids": new_order},
            headers=headers,
        )
        assert r_reorder.status_code == 200
        assert [d["id"] for d in r_reorder.json()["definitions"]] == new_order

        # Populate a candidate value then delete the field -> cascades value deletion.
        with connect() as con:
            cid = _insert_candidate(con, "The Left Hand of Darkness", "Ursula K. Le Guin")
        r_save = client.put(
            f"/api/custom-fields/books/candidate/{cid}",
            json={
                "values": {
                    f_text["slug"]: "Aunt Claire",
                    f_bool["slug"]: True,
                    f_num["slug"]: 0,
                    f_date["slug"]: "2026-03-14",
                    f_select["slug"]: "March 2026",
                }
            },
            headers=headers,
        )
        assert r_save.status_code == 200, r_save.text
        saved_values = r_save.json()["values"]
        assert saved_values == {
            f_select["slug"]: "March 2026",
            f_bool["slug"]: True,
            f_text["slug"]: "Aunt Claire",
            f_num["slug"]: 0,
            f_date["slug"]: "2026-03-14",
        }

        # Delete definition and verify cascade.
        r_del = client.delete(f"/api/custom-fields/{f_text['id']}", headers=headers)
        assert r_del.status_code == 200
        with connect() as con:
            remaining = con.execute(
                "SELECT COUNT(*) AS c FROM book_custom_field_values WHERE field_id = ?",
                (f_text["id"],),
            ).fetchone()["c"]
            assert remaining == 0

        # Invalid select options cap (>50).
        r_too_many_opts = client.post(
            "/api/custom-fields",
            json={
                "label": "Too many options",
                "field_type": "select",
                "options": [f"Opt {i}" for i in range(MAX_CUSTOM_FIELD_OPTIONS + 1)],
            },
            headers=headers,
        )
        assert r_too_many_opts.status_code == 422


def test_custom_field_definition_limit_50(database: Path):
    with connect() as con:
        for i in range(MAX_CUSTOM_FIELD_DEFINITIONS):
            create_custom_field_definition(con, label=f"Field {i}", field_type="text")
        with pytest.raises(ValueError, match=str(MAX_CUSTOM_FIELD_DEFINITIONS)):
            create_custom_field_definition(con, label="Overflow field", field_type="text")


def test_custom_field_value_validation_returns_422(database: Path):
    with TestClient(app) as client:
        headers = authenticated_headers()
        f_text = client.post(
            "/api/custom-fields",
            json={"label": "Provenance", "field_type": "text"},
            headers=headers,
        ).json()
        f_bool = client.post(
            "/api/custom-fields",
            json={"label": "Signed", "field_type": "boolean"},
            headers=headers,
        ).json()
        f_num = client.post(
            "/api/custom-fields",
            json={"label": "Edition", "field_type": "number"},
            headers=headers,
        ).json()
        f_date = client.post(
            "/api/custom-fields",
            json={"label": "Gifted on", "field_type": "date"},
            headers=headers,
        ).json()
        f_select = client.post(
            "/api/custom-fields",
            json={"label": "Club", "field_type": "select", "options": ["Spring", "Fall"]},
            headers=headers,
        ).json()

        with connect() as con:
            rid = _insert_read(con, "Solaris", "Stanislaw Lem")

        # Non-numeric string for number -> 422.
        resp = client.put(
            f"/api/custom-fields/books/read/{rid}",
            json={"values": {f_num["slug"]: "not-a-number"}},
            headers=headers,
        )
        assert resp.status_code == 422
        assert "valid number" in resp.json()["detail"].lower()

        # Invalid ISO date -> 422.
        resp = client.put(
            f"/api/custom-fields/books/read/{rid}",
            json={"values": {f_date["slug"]: "2026-02-30"}},
            headers=headers,
        )
        assert resp.status_code == 422
        assert "calendar date" in resp.json()["detail"].lower()

        # Unlisted select option -> 422.
        resp = client.put(
            f"/api/custom-fields/books/read/{rid}",
            json={"values": {f_select["slug"]: "Winter"}},
            headers=headers,
        )
        assert resp.status_code == 422
        assert "not an allowed option" in resp.json()["detail"].lower()

        # Invalid boolean -> 422.
        resp = client.put(
            f"/api/custom-fields/books/read/{rid}",
            json={"values": {f_bool["slug"]: "maybe"}},
            headers=headers,
        )
        assert resp.status_code == 422
        assert "boolean" in resp.json()["detail"].lower()

        # Text > 500 chars -> 422.
        resp = client.put(
            f"/api/custom-fields/books/read/{rid}",
            json={"values": {f_text["slug"]: "x" * (MAX_CUSTOM_FIELD_TEXT_LENGTH + 1)}},
            headers=headers,
        )
        assert resp.status_code == 422
        assert str(MAX_CUSTOM_FIELD_TEXT_LENGTH) in resp.json()["detail"]

        # Valid false boolean and 0 number persist properly (no truthy coercion bug).
        resp_ok = client.put(
            f"/api/custom-fields/books/read/{rid}",
            json={"values": {f_bool["slug"]: False, f_num["slug"]: 0}},
            headers=headers,
        )
        assert resp_ok.status_code == 200
        assert resp_ok.json()["values"] == {f_bool["slug"]: False, f_num["slug"]: 0}


def test_transfer_custom_field_values_bidirectional_and_dedup(database: Path):
    with connect() as con:
        f_signed = create_custom_field_definition(con, label="Signed copy", field_type="boolean")
        f_club = create_custom_field_definition(
            con, label="Book club", field_type="select", options=["April", "May"]
        )
        f_gift = create_custom_field_definition(con, label="Gift giver", field_type="text")

        cid = _insert_candidate(con, "Piranesi", "Susanna Clarke")
        rid = _insert_read(con, "Piranesi", "Susanna Clarke")

        set_book_custom_field_values(
            con,
            candidate_id=cid,
            values={
                f_signed["slug"]: True,
                f_club["slug"]: "April",
                f_gift["slug"]: "Elena",
            },
        )
        # Pre-existing value on target read for f_club should be preserved without duplicate error.
        set_book_custom_field_values(
            con,
            read_id=rid,
            values={f_club["slug"]: "May"},
        )

        counts = transfer_book_links_in_connection(
            con,
            source_kind="candidate",
            source_id=cid,
            target_kind="read",
            target_id=rid,
        )
        assert counts["book_custom_field_values"] == 2
        assert get_book_custom_field_values(con, candidate_id=cid) == {}
        assert get_book_custom_field_values(con, read_id=rid) == {
            f_signed["slug"]: True,
            f_club["slug"]: "May",
            f_gift["slug"]: "Elena",
        }

        # Transfer back from read -> candidate.
        moved_back = transfer_book_custom_field_values_in_connection(
            con,
            source_kind="read",
            source_id=rid,
            target_kind="candidate",
            target_id=cid,
        )
        assert moved_back == 3
        assert get_book_custom_field_values(con, read_id=rid) == {}
        assert get_book_custom_field_values(con, candidate_id=cid) == {
            f_signed["slug"]: True,
            f_club["slug"]: "May",
            f_gift["slug"]: "Elena",
        }


def test_unified_search_matches_custom_text_and_select_fields(database: Path):
    with connect() as con:
        f_gift = create_custom_field_definition(con, label="Gift giver", field_type="text")
        f_club = create_custom_field_definition(
            con,
            label="Book club",
            field_type="select",
            options=["Solstice Circle", "Midnight Readers"],
        )
        cid = _insert_candidate(con, "The Dispossessed", "Ursula K. Le Guin", status="saved")
        rid = _insert_read(con, "A Wizard of Earthsea", "Ursula K. Le Guin")

        set_book_custom_field_values(
            con, candidate_id=cid, values={f_gift["slug"]: "Grandmother Miriam"}
        )
        set_book_custom_field_values(
            con, read_id=rid, values={f_club["slug"]: "Solstice Circle"}
        )

        res_text = search_library(con, query="Miriam")
        book_ids = {(item["kind"], item["id"]) for item in res_text["groups"]["books"]["items"]}
        assert ("candidate", cid) in book_ids
        cand_match = next(
            item for item in res_text["groups"]["books"]["items"] if item["id"] == cid
        )
        assert cand_match["matched_field"] == "custom_field:Gift giver"
        assert "Miriam" in cand_match["snippet"]

        res_select = search_library(con, query="Solstice")
        read_ids = {(item["kind"], item["id"]) for item in res_select["groups"]["books"]["items"]}
        assert ("read", rid) in read_ids
        read_match = next(
            item for item in res_select["groups"]["books"]["items"] if item["id"] == rid
        )
        assert read_match["matched_field"] == "custom_field:Book club"


def test_json_csv_and_markdown_exports_include_custom_fields_and_neutralize_csv(
    database: Path,
):
    with connect() as con:
        f_signed = create_custom_field_definition(con, label="Signed copy", field_type="boolean")
        f_provenance = create_custom_field_definition(con, label="Provenance", field_type="text")
        f_club = create_custom_field_definition(
            con, label="Book club", field_type="select", options=["March 2026"]
        )
        rid = _insert_read(con, "The Memory Police", "Yoko Ogawa")
        cid = _insert_candidate(con, "Invisible Cities", "Italo Calvino", status="saved")

        set_book_custom_field_values(
            con,
            read_id=rid,
            values={
                f_signed["slug"]: True,
                f_provenance["slug"]: "=SUM(A1:A2) gift",
                f_club["slug"]: "March 2026",
            },
        )
        set_book_custom_field_values(
            con,
            candidate_id=cid,
            values={f_signed["slug"]: False},
        )

    payload = build_library_export_payload()
    assert len(payload["custom_field_definitions"]) == 3
    read_entry = next(item for item in payload["reads"] if item["title"] == "The Memory Police")
    assert read_entry["custom_fields"] == {
        "signed_copy": True,
        "provenance": "=SUM(A1:A2) gift",
        "book_club": "March 2026",
    }
    shortlist_entry = next(
        item for item in payload["shortlist"] if item["title"] == "Invisible Cities"
    )
    assert shortlist_entry["custom_fields"] == {"signed_copy": False}

    # CSV export keeps 57 built-in headers unchanged and appends Custom: columns with neutralization.
    csv_text = export_library_csv(payload)
    rows = list(csv.reader(io.StringIO(csv_text)))
    headers = rows[0]
    assert tuple(headers[: len(LIBRARY_CSV_HEADERS)]) == LIBRARY_CSV_HEADERS
    assert headers[len(LIBRARY_CSV_HEADERS) :] == [
        "Custom: Signed copy",
        "Custom: Provenance",
        "Custom: Book club",
    ]
    read_row = next(r for r in rows[1:] if r[0] == "The Memory Police")
    assert read_row[headers.index("Custom: Signed copy")] == "true"
    assert read_row[headers.index("Custom: Provenance")] == "'=SUM(A1:A2) gift"
    assert read_row[headers.index("Custom: Book club")] == "March 2026"

    # Markdown ZIP export (Obsidian) includes custom_fields in YAML frontmatter.
    obsidian_zip = export_library_markdown_zip(payload, pkm_preset="obsidian")
    with zipfile.ZipFile(io.BytesIO(obsidian_zip)) as zf:
        md_files = [name for name in zf.namelist() if "memory police" in name.lower()]
        assert md_files, zf.namelist()
        md_content = zf.read(md_files[0]).decode("utf-8")
        assert "custom_fields:" in md_content
        assert "  signed_copy: true" in md_content
        assert '  book_club: "March 2026"' in md_content

    # Markdown ZIP export (Logseq) includes custom_ properties.
    logseq_zip = export_library_markdown_zip(payload, pkm_preset="logseq")
    with zipfile.ZipFile(io.BytesIO(logseq_zip)) as zf:
        md_files = [name for name in zf.namelist() if "memory police" in name.lower()]
        assert md_files, zf.namelist()
        md_content = zf.read(md_files[0]).decode("utf-8")
        assert "custom_signed_copy:: true" in md_content
        assert "custom_book_club:: March 2026" in md_content
