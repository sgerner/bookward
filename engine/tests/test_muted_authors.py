import json

import pytest
from fastapi.testclient import TestClient

from afterword_engine import database, digest, main
from afterword_engine.database import (
    MUTED_AUTHORS_SETTING_KEY,
    connect,
    initialize,
    is_book_author_muted,
    mute_author,
    muted_author_keys,
    muted_authors_list,
    normalize_muted_author_entry,
    parse_muted_authors,
    private_setting,
    unmute_author,
)
from afterword_engine.main import _recommendation_rows, app
from auth_helpers import authenticated_headers


def _insert_candidate(
    con,
    *,
    title: str,
    author: str,
    status: str = "recommended",
    score: float = 85.0,
    source_id: int = 10,
    normalized_key: str | None = None,
    quality_status: str = "accepted",
) -> int:
    key = normalized_key or f"{title.lower()}::{author.lower()}::{status}"
    cur = con.execute(
        """
        INSERT INTO candidates (
            title, author, description, cover_url, source_url, source_id,
            genres, score, explanation, status, normalized_key
        ) VALUES (?, ?, ?, '', '', ?, '["Science Fiction"]', ?, '["Strong match"]', ?, ?)
        """,
        (title, author, f"Synopsis for {title}", source_id, score, status, key),
    )
    candidate_id = int(cur.lastrowid)
    con.execute(
        """
        INSERT OR REPLACE INTO candidate_quality (
            candidate_id, quality_status, metadata_confidence, flags_json
        ) VALUES (?, ?, 0.9, '[]')
        """,
        (candidate_id, quality_status),
    )
    con.execute(
        "INSERT OR IGNORE INTO candidate_sources (candidate_id, source_id) VALUES (?, ?)",
        (candidate_id, source_id),
    )
    return candidate_id


@pytest.fixture()
def isolated_db(tmp_path, monkeypatch):
    db_path = tmp_path / "afterword.db"
    monkeypatch.setenv("AFTERWORD_DB", str(db_path))
    monkeypatch.setattr(database.settings, "db", str(db_path))
    initialize(seed_demo=False)
    with database.transaction() as con:
        con.execute(
            "INSERT OR REPLACE INTO sources (id, name, url, kind, enabled, is_default) "
            "VALUES (10, 'Test Source', 'https://example.com/books', 'web', 1, 0)"
        )
    return db_path


def test_normalize_and_parse_muted_authors_uses_latin_folded_keys():
    accented = normalize_muted_author_entry("José Saramago")
    assert accented == {"key": "jose saramago", "name": "José Saramago"}

    initials = normalize_muted_author_entry("N. K. Jemisin")
    assert initials == {"key": "nk jemisin", "name": "N. K. Jemisin"}

    assert is_book_author_muted(
        {"author": "Jose Saramago"},
        {"jose saramago"},
    )
    assert is_book_author_muted(
        {"author": "N.K. Jemisin"},
        {"nk jemisin"},
    )
    assert is_book_author_muted(
        {"author": "Tamsyn Muir & Co-Author"},
        {"tamsyn muir"},
    )
    assert not is_book_author_muted(
        {"author": "Ursula K. Le Guin"},
        {"tamsyn muir"},
    )

    parsed = parse_muted_authors(
        json.dumps(
            [
                {"key": "tamsyn muir", "name": "Tamsyn Muir"},
                {"key": "TAMSYN MUIR", "name": "Tamsyn Muir"},
                {"key": "", "name": ""},
                "José Saramago",
            ]
        )
    )
    assert parsed == [
        {"key": "tamsyn muir", "name": "Tamsyn Muir"},
        {"key": "jose saramago", "name": "José Saramago"},
    ]


def test_mute_and_unmute_author_persists_in_settings_table(isolated_db):
    entry, updated, added = mute_author("Tamsyn Muir")
    assert added is True
    assert entry == {"key": "tamsyn muir", "name": "Tamsyn Muir"}
    assert updated == [entry]

    # Idempotent mute for same normalized author
    entry2, updated2, added2 = mute_author("  tamsyn   muir ")
    assert added2 is False
    assert entry2 == entry
    assert updated2 == [entry]

    raw = private_setting(MUTED_AUTHORS_SETTING_KEY)
    assert json.loads(raw) == [{"key": "tamsyn muir", "name": "Tamsyn Muir"}]
    assert muted_author_keys() == frozenset({"tamsyn muir"})

    removed_entry, remaining, removed = unmute_author("tamsyn muir")
    assert removed is True
    assert removed_entry == entry
    assert remaining == []
    assert muted_authors_list() == []
    assert muted_author_keys() == frozenset()


def test_recommendation_rows_filters_muted_authors_for_recommended_and_new_only(
    isolated_db,
):
    with database.transaction() as con:
        rec_muted = _insert_candidate(
            con, title="Gideon the Ninth", author="Tamsyn Muir", status="recommended"
        )
        new_muted = _insert_candidate(
            con, title="Harrow the Ninth", author="Tamsyn Muir", status="new"
        )
        rec_visible = _insert_candidate(
            con, title="The Left Hand of Darkness", author="Ursula K. Le Guin", status="recommended"
        )
        saved_muted = _insert_candidate(
            con, title="Nona the Ninth", author="Tamsyn Muir", status="saved"
        )
        imported_muted = _insert_candidate(
            con, title="Alecto the Ninth", author="Tamsyn Muir", status="imported"
        )
        rejected_muted = _insert_candidate(
            con, title="Rejected Muir", author="Tamsyn Muir", status="rejected"
        )
        con.execute(
            "INSERT INTO feedback (candidate_id, action) VALUES (?, 'reject')",
            (rejected_muted,),
        )
        later_muted = _insert_candidate(
            con, title="Later Muir", author="Tamsyn Muir", status="maybe_later"
        )
        con.execute(
            "INSERT INTO feedback (candidate_id, action) VALUES (?, 'maybe_later')",
            (later_muted,),
        )

    mute_author("Tamsyn Muir")

    with connect() as con:
        discover_ids = {
            row["id"] for row in _recommendation_rows(con, statuses=("recommended",))
        }
        new_ids = {
            row["id"] for row in _recommendation_rows(con, statuses=("new",))
        }
        shortlist_ids = {
            row["id"]
            for row in _recommendation_rows(
                con, statuses=("saved", "imported"), include_imported=True
            )
        }
        history_ids = {
            row["id"]
            for row in _recommendation_rows(con, statuses=("rejected", "maybe_later"))
        }

    assert rec_muted not in discover_ids
    assert rec_visible in discover_ids
    assert new_muted not in new_ids
    assert {saved_muted, imported_muted}.issubset(shortlist_ids)
    assert {rejected_muted, later_muted}.issubset(history_ids)

    # Unmuting restores recommended and new candidates immediately at read time
    unmute_author("tamsyn muir")
    with connect() as con:
        discover_after = {
            row["id"] for row in _recommendation_rows(con, statuses=("recommended",))
        }
        new_after = {
            row["id"] for row in _recommendation_rows(con, statuses=("new",))
        }
    assert rec_muted in discover_after
    assert new_muted in new_after


def test_digest_candidate_rows_excludes_muted_authors(isolated_db):
    with database.transaction() as con:
        rec_muted = _insert_candidate(
            con, title="Gideon the Ninth", author="Tamsyn Muir", status="recommended", score=95.0
        )
        rec_visible = _insert_candidate(
            con, title="Piranesi", author="Susanna Clarke", status="recommended", score=88.0
        )

    mute_author("Tamsyn Muir")
    preview = digest.digest_preview({"minimum_score": 50, "maximum_books": 10})
    preview_ids = [item["id"] for item in preview["items"]]
    assert rec_muted not in preview_ids
    assert rec_visible in preview_ids

    unmute_author("tamsyn muir")
    preview_after = digest.digest_preview({"minimum_score": 50, "maximum_books": 10})
    preview_ids_after = [item["id"] for item in preview_after["items"]]
    assert rec_muted in preview_ids_after
    assert rec_visible in preview_ids_after


def test_muted_authors_http_endpoints_and_settings_roundtrip(tmp_path, monkeypatch):
    db_path = tmp_path / "afterword.db"
    monkeypatch.setenv("AFTERWORD_DB", str(db_path))
    monkeypatch.setattr(database.settings, "db", str(db_path))

    with TestClient(app) as client:
        headers = authenticated_headers()
        mute_resp = client.post(
            "/api/settings/muted-authors",
            json={"author": "José Saramago"},
            headers=headers,
        )
        assert mute_resp.status_code == 200
        body = mute_resp.json()
        assert body["added"] is True
        assert body["muted"] == {"key": "jose saramago", "name": "José Saramago"}
        assert body["muted_authors"] == [{"key": "jose saramago", "name": "José Saramago"}]

        settings_resp = client.get("/api/settings", headers=headers)
        assert settings_resp.status_code == 200
        assert settings_resp.json()["muted_authors"] == [
            {"key": "jose saramago", "name": "José Saramago"}
        ]

        unmute_resp = client.post(
            "/api/settings/muted-authors/unmute",
            json={"key": "jose saramago"},
            headers=headers,
        )
        assert unmute_resp.status_code == 200
        unmute_body = unmute_resp.json()
        assert unmute_body["removed"] is True
        assert unmute_body["unmuted"] == {"key": "jose saramago", "name": "José Saramago"}
        assert unmute_body["muted_authors"] == []
