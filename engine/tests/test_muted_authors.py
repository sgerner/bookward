import json

import pytest
from fastapi.testclient import TestClient

from afterword_engine import database, digest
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


def test_inverted_author_names_match_bidirectionally_and_self_heal():
    assert normalize_muted_author_entry("Atkinson, Kate") == {
        "key": "kate atkinson",
        "name": "Atkinson, Kate",
    }
    assert normalize_muted_author_entry("Kate Atkinson") == {
        "key": "kate atkinson",
        "name": "Kate Atkinson",
    }
    assert normalize_muted_author_entry("Le Guin, Ursula K.") == {
        "key": "ursula k le guin",
        "name": "Le Guin, Ursula K.",
    }
    assert normalize_muted_author_entry("Ursula K. Le Guin") == {
        "key": "ursula k le guin",
        "name": "Ursula K. Le Guin",
    }

    # Previously saved inverted entries self-heal on read to canonical First Last keys.
    healed = parse_muted_authors(
        json.dumps(
            [
                {"key": "atkinson kate", "name": "Atkinson, Kate"},
                {"key": "le guin ursula k", "name": "Le Guin, Ursula K."},
            ]
        )
    )
    assert healed == [
        {"key": "kate atkinson", "name": "Atkinson, Kate"},
        {"key": "ursula k le guin", "name": "Le Guin, Ursula K."},
    ]

    # Bidirectional matching in is_book_author_muted.
    assert is_book_author_muted({"author": "Atkinson, Kate"}, {"kate atkinson"})
    assert is_book_author_muted({"author": "Kate Atkinson"}, {"kate atkinson"})
    assert is_book_author_muted({"author": "Le Guin, Ursula K."}, {"ursula k le guin"})
    assert is_book_author_muted({"author": "Ursula K. Le Guin"}, {"ursula k le guin"})
    assert not is_book_author_muted({"author": "Morton, Kate"}, {"kate atkinson"})


def test_inverted_author_names_filtered_bidirectionally_in_discover_and_digest(
    isolated_db,
):
    with database.transaction() as con:
        atkinson_inverted = _insert_candidate(
            con,
            title="Life After Life",
            author="Atkinson, Kate",
            status="recommended",
            score=92.0,
        )
        atkinson_direct = _insert_candidate(
            con,
            title="Transcription",
            author="Kate Atkinson",
            status="recommended",
            score=91.0,
        )
        leguin_inverted = _insert_candidate(
            con,
            title="The Dispossessed",
            author="Le Guin, Ursula K.",
            status="recommended",
            score=90.0,
        )
        leguin_direct = _insert_candidate(
            con,
            title="The Left Hand of Darkness",
            author="Ursula K. Le Guin",
            status="recommended",
            score=89.0,
        )
        visible_id = _insert_candidate(
            con,
            title="Piranesi",
            author="Susanna Clarke",
            status="recommended",
            score=85.0,
        )

    # Muting "Kate Atkinson" hides both "Atkinson, Kate" and "Kate Atkinson",
    # and muting "Le Guin, Ursula K." hides both "Ursula K. Le Guin" and "Le Guin, Ursula K.".
    mute_author("Kate Atkinson")
    mute_author("Le Guin, Ursula K.")

    with connect() as con:
        discover_ids = {
            row["id"] for row in _recommendation_rows(con, statuses=("recommended",))
        }
    assert atkinson_inverted not in discover_ids
    assert atkinson_direct not in discover_ids
    assert leguin_inverted not in discover_ids
    assert leguin_direct not in discover_ids
    assert visible_id in discover_ids

    preview = digest.digest_preview({"minimum_score": 50, "maximum_books": 10})
    preview_ids = {item["id"] for item in preview["items"]}
    assert atkinson_inverted not in preview_ids
    assert atkinson_direct not in preview_ids
    assert leguin_inverted not in preview_ids
    assert leguin_direct not in preview_ids
    assert visible_id in preview_ids

    # Reverse direction: mute "Atkinson, Kate" and "Ursula K. Le Guin".
    unmute_author("kate atkinson")
    unmute_author("ursula k le guin")
    mute_author("Atkinson, Kate")
    mute_author("Ursula K. Le Guin")

    with connect() as con:
        discover_ids_rev = {
            row["id"] for row in _recommendation_rows(con, statuses=("recommended",))
        }
    assert atkinson_inverted not in discover_ids_rev
    assert atkinson_direct not in discover_ids_rev
    assert leguin_inverted not in discover_ids_rev
    assert leguin_direct not in discover_ids_rev
    assert visible_id in discover_ids_rev

    preview_rev = digest.digest_preview({"minimum_score": 50, "maximum_books": 10})
    preview_ids_rev = {item["id"] for item in preview_rev["items"]}
    assert atkinson_inverted not in preview_ids_rev
    assert atkinson_direct not in preview_ids_rev
    assert leguin_inverted not in preview_ids_rev
    assert leguin_direct not in preview_ids_rev
    assert visible_id in preview_ids_rev


def test_inverted_middle_name_and_multi_initial_muting_and_non_collision():
    cases = [
        ("Martin, George R. R.", "George R. R. Martin", "george r r martin"),
        ("Poe, Edgar Allan", "Edgar Allan Poe", "edgar allan poe"),
        ("Doyle, Arthur Conan", "Arthur Conan Doyle", "arthur conan doyle"),
        ("Wallace, David Foster", "David Foster Wallace", "david foster wallace"),
        ("Stowe, Harriet Beecher", "Harriet Beecher Stowe", "harriet beecher stowe"),
        ("Le Guin, Ursula Kroeber", "Ursula Kroeber Le Guin", "ursula kroeber le guin"),
    ]
    for inverted, direct, expected_key in cases:
        assert normalize_muted_author_entry(inverted) == {
            "key": expected_key,
            "name": inverted,
        }
        assert normalize_muted_author_entry(direct) == {
            "key": expected_key,
            "name": direct,
        }
        assert is_book_author_muted({"author": inverted}, {expected_key})
        assert is_book_author_muted({"author": direct}, {expected_key})

    # Bare surname non-collision: muting "Martin, George R. R." must not mute "Martin, Mary Jane".
    assert not is_book_author_muted({"author": "Martin, Mary Jane"}, {"george r r martin"})
    assert not is_book_author_muted({"author": "Mary Jane Martin"}, {"george r r martin"})

    # Read-time self-healing upgrades stored bare-surname keys when full display name is intact.
    healed = parse_muted_authors(
        json.dumps(
            [
                {"key": "martin", "name": "Martin, George R. R."},
                {"key": "poe", "name": "Poe, Edgar Allan"},
                {"key": "le guin", "name": "Le Guin, Ursula Kroeber"},
            ]
        )
    )
    assert healed == [
        {"key": "george r r martin", "name": "Martin, George R. R."},
        {"key": "edgar allan poe", "name": "Poe, Edgar Allan"},
        {"key": "ursula kroeber le guin", "name": "Le Guin, Ursula Kroeber"},
    ]

