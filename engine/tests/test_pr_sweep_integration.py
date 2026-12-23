"""Shelf checks, language/country, awards and links must survive the book lifecycle."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from afterword_engine import database
from afterword_engine.database import connect, initialize, reset_profile_history
from afterword_engine.ingestion import import_csv
from afterword_engine.library_export import (
    export_library_csv,
    export_library_json,
    export_library_markdown_zip,
)
from afterword_engine.main import app
from auth_helpers import authenticated_headers

FIELDS = {
    "copy_condition": "good",
    "inventory_status": "present",
    "last_verified_at": "2026-12-01",
    "original_language": "Japanese",
    "country": "Japan",
}


@pytest.fixture()
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setenv("AFTERWORD_DB", str(tmp_path / "afterword.db"))
    monkeypatch.setattr(database.settings, "db", str(tmp_path / "afterword.db"))
    initialize(seed_demo=False)
    return tmp_path


def _candidate(con, title: str, **extra) -> int:
    values = {
        "title": title,
        "author": "Author",
        "status": "saved",
        "normalized_key": f"{title.lower()}::author",
        **extra,
    }
    return int(
        con.execute(
            f"INSERT INTO candidates ({','.join(values)}) "
            f"VALUES ({','.join('?' for _ in values)})",
            tuple(values.values()),
        ).lastrowid
    )


def _fields(table: str, title: str) -> dict:
    with connect() as con:
        row = con.execute(
            f"SELECT {','.join(FIELDS)} FROM {table} WHERE title=?", (title,)
        ).fetchone()
    return dict(row)


def _count(table: str, where: str = "1") -> int:
    with connect() as con:
        return con.execute(f"SELECT COUNT(*) FROM {table} WHERE {where}").fetchone()[0]


def _ok(response):
    assert response.status_code in (200, 201), response.text
    return response.json()


def _setup(client, headers) -> tuple[int, int]:
    with connect() as con:
        book = _candidate(con, "Full Book", **FIELDS)
        other = _candidate(con, "Other Book")
    _ok(
        client.post(
            f"/api/recommendations/{book}/awards",
            json={"award_name": "Hugo", "award_year": 2020, "honor_level": "winner"},
            headers=headers,
        )
    )
    _ok(
        client.post(
            "/api/relationships",
            json={
                "source_candidate_id": book,
                "target_candidate_id": other,
                "relationship_type": "companion",
            },
            headers=headers,
        )
    )
    return book, other


def test_mark_read_delete_restore_export_and_reset_keep_new_data(isolated_db):
    client = TestClient(app)
    headers = authenticated_headers()
    book, _other = _setup(client, headers)

    _ok(client.post(f"/api/recommendations/{book}/read", json={"rating": 5}, headers=headers))
    assert _fields("reads", "Full Book") == FIELDS
    assert _count("book_awards", "read_id IS NOT NULL") == 1
    assert _count("book_relationships", "source_read_id IS NOT NULL") == 1

    with connect() as con:
        read_id = con.execute("SELECT id FROM reads WHERE title='Full Book'").fetchone()[0]
    _ok(client.delete(f"/api/reading-history/{read_id}?target_status=shortlist", headers=headers))
    assert _fields("candidates", "Full Book") == FIELDS
    assert _count("book_awards", "candidate_id IS NOT NULL") == 1
    assert _count("book_relationships", "source_candidate_id IS NOT NULL") == 1

    _ok(client.post(f"/api/recommendations/{book}/read", json={"rating": 5}, headers=headers))
    exported = json.loads(export_library_json())["reads"][0]
    assert {key: exported[key] for key in FIELDS} == FIELDS
    assert exported["awards"][0]["award_name"] == "Hugo"
    markdown = export_library_markdown_zip()
    assert markdown

    csv_text = export_library_csv()
    reset_profile_history()
    assert _count("book_awards", "read_id IS NOT NULL") == 0
    assert _count("book_relationships", "source_read_id IS NOT NULL") == 0

    import_csv(csv_text.encode("utf-8"))
    assert _fields("reads", "Full Book") == FIELDS
    assert _count("book_awards", "read_id IS NOT NULL") == 1


def test_duplicate_merge_keeps_new_data_from_absorbed_read(isolated_db):
    client = TestClient(app)
    headers = authenticated_headers()
    book, _other = _setup(client, headers)
    _ok(client.post(f"/api/recommendations/{book}/read", json={"rating": 5}, headers=headers))
    with connect() as con:
        absorbed = con.execute("SELECT id FROM reads WHERE title='Full Book'").fetchone()[0]
        keeper = con.execute(
            "INSERT INTO reads (title, author, rating, source) "
            "VALUES ('Full Book: A Novel', 'Author', 5, 'manual')"
        ).lastrowid

    _ok(
        client.post(
            "/api/reading-history/merge",
            json={"keeper_id": keeper, "absorbed_ids": [absorbed]},
            headers=headers,
        )
    )
    assert _count("reads") == 1
    with connect() as con:
        title = con.execute("SELECT title FROM reads").fetchone()[0]
    assert _fields("reads", title) == FIELDS
    assert _count("book_awards", f"read_id={keeper}") == 1
    assert _count("book_relationships", f"source_read_id={keeper}") == 1
