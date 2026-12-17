import json

import pytest
from fastapi.testclient import TestClient

from afterword_engine import database, digest
from afterword_engine.database import (
    MUTED_GENRES_SETTING_KEY,
    canonical_genre_key,
    connect,
    initialize,
    is_book_genre_muted,
    mute_genre,
    muted_genre_keys,
    muted_genres_list,
    normalize_muted_genre_entry,
    parse_muted_genres,
    private_setting,
    unmute_genre,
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
    genres: str = '["Science Fiction"]',
    normalized_key: str | None = None,
    quality_status: str = "accepted",
) -> int:
    key = normalized_key or f"{title.lower()}::{author.lower()}::{status}"
    cur = con.execute(
        """
        INSERT INTO candidates (
            title, author, description, cover_url, source_url, source_id,
            genres, score, explanation, status, normalized_key
        ) VALUES (?, ?, ?, '', '', ?, ?, ?, '["Strong match"]', ?, ?)
        """,
        (title, author, f"Synopsis for {title}", source_id, genres, score, status, key),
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


def test_normalize_and_parse_muted_genres():
    assert canonical_genre_key("  Science   Fiction  ") == "science fiction"
    assert canonical_genre_key("\uff33\uff43\uff49\uff45\uff4e\uff43\uff45 Fiction") == "science fiction"
    assert canonical_genre_key("   ,,,  ") == ""

    assert normalize_muted_genre_entry("  True   Crime ") == {
        "key": "true crime",
        "name": "True Crime",
    }
    assert normalize_muted_genre_entry("   ") is None

    parsed = parse_muted_genres(
        json.dumps(
            [
                {"key": "HORROR", "name": "Horror"},
                {"key": "  horror  ", "name": "horror"},
                {"key": "", "name": ""},
                "True Crime",
                "TRUE   CRIME",
                "\uff32\uff4f\uff4d\uff41\uff4e\uff43\uff45",
            ]
        )
    )
    assert parsed == [
        {"key": "horror", "name": "Horror"},
        {"key": "true crime", "name": "True Crime"},
        {"key": "romance", "name": "Romance"},
    ]


def test_is_book_genre_muted_matches_beyond_display_cap_and_bisac():
    # 10 subjects where the muted genre appears at position 10 (beyond the 8-item display cap)
    many_genres = [
        "Adventure",
        "Mystery",
        "Historical Fiction",
        "Biographical",
        "Thriller",
        "Suspense",
        "Drama",
        "Literary",
        "Psychological",
        "Horror",
    ]
    assert is_book_genre_muted({"genres": json.dumps(many_genres)}, frozenset({"horror"})) is True
    assert is_book_genre_muted({"genres": json.dumps(many_genres)}, frozenset({"romance"})) is False

    # BISAC slash-separated subject splits into normalized segments
    bisac_book = {"genres": '["FICTION / Horror / Supernatural"]'}
    assert is_book_genre_muted(bisac_book, frozenset({"horror"})) is True
    assert is_book_genre_muted(bisac_book, frozenset({"supernatural"})) is True
    assert is_book_genre_muted(bisac_book, frozenset({"cozy mystery"})) is False


def test_mute_and_unmute_genre_persistence_and_deduplication(isolated_db):
    entry, updated, added = mute_genre("  Horror  ")
    assert added is True
    assert entry == {"key": "horror", "name": "Horror"}
    assert updated == [{"key": "horror", "name": "Horror"}]
    assert json.loads(private_setting(MUTED_GENRES_SETTING_KEY)) == updated

    # Duplicate variant collapses cleanly
    entry2, updated2, added2 = mute_genre("HORROR")
    assert added2 is False
    assert entry2 == {"key": "horror", "name": "Horror"}
    assert updated2 == [{"key": "horror", "name": "Horror"}]

    mute_genre("True Crime")
    assert muted_genre_keys() == frozenset({"horror", "true crime"})
    assert len(muted_genres_list()) == 2

    removed_entry, remaining, removed = unmute_genre("HORROR")
    assert removed is True
    assert removed_entry == {"key": "horror", "name": "Horror"}
    assert remaining == [{"key": "true crime", "name": "True Crime"}]

    missing_entry, still_remaining, removed_missing = unmute_genre("Nonexistent")
    assert removed_missing is False
    assert missing_entry is None
    assert still_remaining == [{"key": "true crime", "name": "True Crime"}]


def test_recommendation_rows_filters_muted_genres_and_preserves_shortlist_and_archive(
    isolated_db,
):
    ten_genres_with_horror_last = json.dumps(
        [
            "Adventure",
            "Mystery",
            "Historical Fiction",
            "Biographical",
            "Thriller",
            "Suspense",
            "Drama",
            "Literary",
            "Psychological",
            "Horror",
        ]
    )
    with database.transaction() as con:
        rec_muted = _insert_candidate(
            con,
            title="Haunted House",
            author="Author A",
            status="recommended",
            genres='["Horror", "Mystery"]',
        )
        rec_deep_muted = _insert_candidate(
            con,
            title="Deep Tag Horror",
            author="Author B",
            status="recommended",
            genres=ten_genres_with_horror_last,
        )
        new_muted = _insert_candidate(
            con,
            title="New Chiller",
            author="Author C",
            status="new",
            genres='["FICTION / Horror / Ghost Stories"]',
        )
        rec_kept = _insert_candidate(
            con,
            title="Starlight Voyage",
            author="Author D",
            status="recommended",
            genres='["Science Fiction", "Space Opera"]',
        )
        saved_muted = _insert_candidate(
            con,
            title="Shortlisted Spook",
            author="Author E",
            status="saved",
            genres='["Horror"]',
        )
        imported_muted = _insert_candidate(
            con,
            title="Imported Spook",
            author="Author F",
            status="imported",
            genres='["Horror"]',
        )
        rejected_muted = _insert_candidate(
            con,
            title="Rejected Spook",
            author="Author G",
            status="rejected",
            genres='["Horror"]',
        )
        con.execute(
            "INSERT INTO feedback (candidate_id, action) VALUES (?, 'reject')",
            (rejected_muted,),
        )

    mute_genre("Horror")

    with connect() as con:
        rec_ids = {
            row["id"]
            for row in _recommendation_rows(con, statuses=("recommended", "new"), limit=None)
        }
        assert rec_muted not in rec_ids
        assert rec_deep_muted not in rec_ids
        assert new_muted not in rec_ids
        assert rec_kept in rec_ids

        # Explicit genre filter for a muted genre still applies global mutes
        filtered_ids = {
            row["id"]
            for row in _recommendation_rows(
                con,
                statuses=("recommended",),
                genre="Horror",
                limit=None,
            )
        }
        assert filtered_ids == set()

        # Shortlist remains untouched
        shortlist_ids = {
            row["id"]
            for row in _recommendation_rows(
                con, statuses=("saved", "imported"), include_imported=True, limit=None
            )
        }
        assert saved_muted in shortlist_ids
        assert imported_muted in shortlist_ids

        # Decision archive remains untouched
        archive_ids = {
            row["id"]
            for row in _recommendation_rows(con, statuses=("rejected",), limit=None)
        }
        assert rejected_muted in archive_ids


def test_digest_candidate_rows_excludes_muted_genres(isolated_db):
    with database.transaction() as con:
        muted_id = _insert_candidate(
            con,
            title="Midnight Terror",
            author="Author A",
            status="recommended",
            score=95.0,
            genres='["Horror", "Thriller"]',
        )
        kept_id = _insert_candidate(
            con,
            title="Orbital Mechanics",
            author="Author B",
            status="recommended",
            score=90.0,
            genres='["Science Fiction"]',
        )

    mute_genre("Horror")

    preview = digest.digest_preview({"minimum_score": 50, "maximum_books": 10})
    candidate_ids = {row["id"] for row in preview["items"]}
    assert muted_id not in candidate_ids
    assert kept_id in candidate_ids

    unmute_genre("horror")
    preview_after = digest.digest_preview({"minimum_score": 50, "maximum_books": 10})
    candidate_ids_after = {row["id"] for row in preview_after["items"]}
    assert muted_id in candidate_ids_after
    assert kept_id in candidate_ids_after


def test_muted_genres_api_endpoints_and_settings_payload(isolated_db):
    with TestClient(app) as client:
        headers = authenticated_headers()

        mute_resp = client.post(
            "/api/settings/muted-genres",
            json={"genre": "  True   Crime  "},
            headers=headers,
        )
        assert mute_resp.status_code == 200
        body = mute_resp.json()
        assert body["added"] is True
        assert body["muted"] == {"key": "true crime", "name": "True Crime"}
        assert body["muted_genres"] == [{"key": "true crime", "name": "True Crime"}]

        # Duplicate variant does not duplicate
        dup_resp = client.post(
            "/api/settings/muted-genres",
            json={"genre": "TRUE CRIME"},
            headers=headers,
        )
        assert dup_resp.status_code == 200
        assert dup_resp.json()["added"] is False
        assert dup_resp.json()["muted_genres"] == [{"key": "true crime", "name": "True Crime"}]

        # Blank genre is rejected
        bad_resp = client.post(
            "/api/settings/muted-genres",
            json={"genre": "   "},
            headers=headers,
        )
        assert bad_resp.status_code == 400

        # Settings payload exposes muted_genres
        overview_resp = client.get("/api/overview", headers=headers)
        assert overview_resp.status_code == 200
        assert overview_resp.json()["settings"]["muted_genres"] == [
            {"key": "true crime", "name": "True Crime"}
        ]

        # Unmute removes it
        unmute_resp = client.post(
            "/api/settings/muted-genres/unmute",
            json={"key": "true crime"},
            headers=headers,
        )
        assert unmute_resp.status_code == 200
        unmute_body = unmute_resp.json()
        assert unmute_body["removed"] is True
        assert unmute_body["unmuted"] == {"key": "true crime", "name": "True Crime"}
        assert unmute_body["muted_genres"] == []
