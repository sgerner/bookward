import json

import pytest
from fastapi.testclient import TestClient

from afterword_engine import database, digest, main, profiles
from afterword_engine.database import (
    FOLLOWED_AUTHORS_SETTING_KEY,
    MUTED_AUTHORS_SETTING_KEY,
    follow_author,
    followed_author_keys,
    followed_authors_list,
    initialize,
    is_book_author_followed,
    mute_author,
    muted_authors_list,
    normalize_followed_author_entry,
    parse_followed_authors,
    private_setting,
    unfollow_author,
    validate_saved_filter_preset,
)
from afterword_engine.main import app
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


def test_normalize_and_parse_followed_authors_uses_latin_folded_keys():
    accented = normalize_followed_author_entry("José Saramago")
    assert accented == {"key": "jose saramago", "name": "José Saramago"}

    initials = normalize_followed_author_entry("N. K. Jemisin")
    assert initials == {"key": "nk jemisin", "name": "N. K. Jemisin"}

    assert is_book_author_followed(
        {"author": "Jose Saramago"},
        {"jose saramago"},
    )
    assert is_book_author_followed(
        {"author": "Fonda Lee & José Saramago"},
        {"jose saramago"},
    )
    assert not is_book_author_followed(
        {"author": "Ursula K. Le Guin"},
        {"jose saramago"},
    )

    parsed = parse_followed_authors(
        json.dumps([
            {"key": "jose saramago", "name": "José Saramago"},
            {"key": "jose saramago", "name": "Jose Saramago"},
            "Fonda Lee",
        ])
    )
    assert parsed == [
        {"key": "jose saramago", "name": "José Saramago"},
        {"key": "fonda lee", "name": "Fonda Lee"},
    ]


def test_follow_and_unfollow_author_persistence_and_mutual_exclusivity(isolated_db):
    entry, updated, added = follow_author("Fonda Lee")
    assert added is True
    assert entry == {"key": "fonda lee", "name": "Fonda Lee"}
    assert updated == [entry]
    assert followed_authors_list() == [entry]
    assert followed_author_keys() == frozenset({"fonda lee"})
    assert json.loads(private_setting(FOLLOWED_AUTHORS_SETTING_KEY)) == [entry]

    # Duplicate follow is idempotent
    dup_entry, dup_updated, dup_added = follow_author("fonda lee")
    assert dup_added is False
    assert dup_entry == entry
    assert dup_updated == [entry]

    # Muting a followed author removes them from followed_authors
    muted_entry, muted_list, muted_added = mute_author("Fonda Lee")
    assert muted_added is True
    assert muted_entry == {"key": "fonda lee", "name": "Fonda Lee"}
    assert muted_list == [muted_entry]
    assert followed_authors_list() == []
    assert json.loads(private_setting(FOLLOWED_AUTHORS_SETTING_KEY)) == []

    # Following a muted author removes them from muted_authors
    re_entry, re_list, re_added = follow_author("Fonda Lee")
    assert re_added is True
    assert re_entry == {"key": "fonda lee", "name": "Fonda Lee"}
    assert re_list == [re_entry]
    assert muted_authors_list() == []
    assert json.loads(private_setting(MUTED_AUTHORS_SETTING_KEY)) == []

    # Unfollowing removes the entry
    removed_entry, after_unfollow, removed = unfollow_author("fonda lee")
    assert removed is True
    assert removed_entry == re_entry
    assert after_unfollow == []
    assert followed_authors_list() == []

    # Validation errors on empty input
    with pytest.raises(ValueError, match="Author name is required"):
        follow_author("   ")
    with pytest.raises(ValueError, match="Followed author key is required"):
        unfollow_author("   ")


def test_follow_author_preserves_label_rule_and_removes_hide_rule(isolated_db):
    mute_author("Fonda Lee", mode="label", label_text="Wait for paperback")
    mute_author("José Saramago", mode="hide")

    followed_entry, followed_list, added = follow_author("Fonda Lee")
    assert added is True
    assert followed_entry == {"key": "fonda lee", "name": "Fonda Lee"}
    assert [item["key"] for item in followed_list] == ["fonda lee"]
    assert muted_authors_list() == [
        {
            "key": "fonda lee",
            "name": "Fonda Lee",
            "mode": "label",
            "label_text": "Wait for paperback",
        },
        {"key": "jose saramago", "name": "José Saramago"},
    ]
    assert json.loads(private_setting(MUTED_AUTHORS_SETTING_KEY)) == [
        {
            "key": "fonda lee",
            "name": "Fonda Lee",
            "mode": "label",
            "label_text": "Wait for paperback",
        },
        {"key": "jose saramago", "name": "José Saramago"},
    ]

    # Following a hide-muted author removes the hide rule while leaving label rules intact
    hide_followed, _, hide_added = follow_author("José Saramago")
    assert hide_added is True
    assert hide_followed == {"key": "jose saramago", "name": "José Saramago"}
    assert [item["key"] for item in followed_authors_list()] == [
        "fonda lee",
        "jose saramago",
    ]
    assert muted_authors_list() == [
        {
            "key": "fonda lee",
            "name": "Fonda Lee",
            "mode": "label",
            "label_text": "Wait for paperback",
        }
    ]


def test_follow_author_endpoint_preserves_label_rule(isolated_db):
    with TestClient(app) as client:
        headers = authenticated_headers()

        label_res = client.post(
            "/api/settings/muted-authors",
            json={
                "author": "Tamsyn Muir",
                "mode": "label",
                "label_text": "Wait for paperback",
            },
            headers=headers,
        )
        assert label_res.status_code == 200

        follow_res = client.post(
            "/api/settings/followed-authors",
            json={"author": "Tamsyn Muir"},
            headers=headers,
        )
        assert follow_res.status_code == 200
        payload = follow_res.json()
        assert payload["added"] is True
        assert payload["followed_authors"] == [
            {"key": "tamsyn muir", "name": "Tamsyn Muir"}
        ]
        assert payload["muted_authors"] == [
            {
                "key": "tamsyn muir",
                "name": "Tamsyn Muir",
                "mode": "label",
                "label_text": "Wait for paperback",
            }
        ]

        summary_res = client.get(
            "/api/authors/summary",
            params={"author": "Tamsyn Muir"},
            headers=headers,
        )
        assert summary_res.status_code == 200
        summary = summary_res.json()
        assert summary["followed"] is True
        assert summary["muted"] is False


def test_saved_filter_preset_accepts_followed_authors():
    preset = validate_saved_filter_preset(
        {
            "name": "Upcoming Favorites",
            "view": "discover",
            "filters": {
                "author_familiarity": "followed_authors",
                "release_status": "upcoming",
            },
        }
    )
    assert preset["filters"]["author_familiarity"] == "followed_authors"
    assert preset["filters"]["release_status"] == "upcoming"

    with pytest.raises(ValueError, match="followed_authors"):
        validate_saved_filter_preset(
            {
                "name": "Invalid",
                "view": "discover",
                "filters": {"author_familiarity": "unknown_mode"},
            }
        )


def test_followed_authors_endpoints_and_recommendations_filtering(isolated_db):
    with TestClient(app) as client:
        headers = authenticated_headers()
        with database.transaction() as con:
            _insert_candidate(
                con,
                title="The Last Contract of Isako",
                author="Fonda Lee",
                status="recommended",
                score=92.0,
            )
            _insert_candidate(
                con,
                title="Blindness",
                author="José Saramago",
                status="recommended",
                score=88.0,
            )
            _insert_candidate(
                con,
                title="Co-authored Novel",
                author="Other Writer & Fonda Lee",
                status="saved",
                score=86.0,
            )
            _insert_candidate(
                con,
                title="Unfollowed Book",
                author="Stephen Graham Jones",
                status="recommended",
                score=95.0,
            )

        # Empty followed list returns no recommendations when filtering by followed_authors
        empty_res = client.get(
            "/api/recommendations",
            params={"status": "recommended", "author_familiarity": "followed_authors"},
            headers=headers,
        )
        assert empty_res.status_code == 200
        assert empty_res.json() == []

        # Mute Fonda Lee first, then follow her — verify mutual exclusivity via API
        mute_res = client.post(
            "/api/settings/muted-authors",
            json={"author": "Fonda Lee"},
            headers=headers,
        )
        assert mute_res.status_code == 200
        assert len(mute_res.json()["muted_authors"]) == 1

        follow_res = client.post(
            "/api/settings/followed-authors",
            json={"author": "Fonda Lee"},
            headers=headers,
        )
        assert follow_res.status_code == 200
        payload = follow_res.json()
        assert payload["added"] is True
        assert payload["followed"] == {"key": "fonda lee", "name": "Fonda Lee"}
        assert payload["followed_authors"] == [{"key": "fonda lee", "name": "Fonda Lee"}]
        assert payload["muted_authors"] == []

        # Follow accented author using ASCII spelling
        follow_saramago = client.post(
            "/api/settings/followed-authors",
            json={"author": "Jose Saramago"},
            headers=headers,
        )
        assert follow_saramago.status_code == 200

        # Overview settings exposes followed_authors
        overview = client.get("/api/overview", headers=headers)
        assert overview.status_code == 200
        assert [a["key"] for a in overview.json()["settings"]["followed_authors"]] == [
            "fonda lee",
            "jose saramago",
        ]

        # Discover filtered by followed_authors returns only matching books
        discover_res = client.get(
            "/api/recommendations",
            params={"status": "recommended", "author_familiarity": "followed_authors"},
            headers=headers,
        )
        assert discover_res.status_code == 200
        titles = {item["title"] for item in discover_res.json()}
        assert titles == {"The Last Contract of Isako", "Blindness"}

        # Shortlist filtered by followed_authors matches co-author credit
        saved_res = client.get(
            "/api/recommendations",
            params={"status": "saved", "author_familiarity": "followed_authors"},
            headers=headers,
        )
        assert saved_res.status_code == 200
        assert [item["title"] for item in saved_res.json()] == ["Co-authored Novel"]

        # v1 API also supports author_familiarity=followed_authors
        token = profiles.create_profile_api_token("legacy", "test-followed")["token"]
        v1_res = client.get(
            "/api/v1/recommendations",
            params={"status": "recommended", "author_familiarity": "followed_authors"},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert v1_res.status_code == 200
        assert {item["title"] for item in v1_res.json()} == {
            "The Last Contract of Isako",
            "Blindness",
        }

        # Muting a followed author via API removes them from followed_authors
        remute_res = client.post(
            "/api/settings/muted-authors",
            json={"author": "Fonda Lee"},
            headers=headers,
        )
        assert remute_res.status_code == 200
        assert [a["key"] for a in remute_res.json()["followed_authors"]] == ["jose saramago"]

        # Unfollow remaining author
        unfollow_res = client.post(
            "/api/settings/followed-authors/unfollow",
            json={"key": "jose saramago"},
            headers=headers,
        )
        assert unfollow_res.status_code == 200
        assert unfollow_res.json()["removed"] is True
        assert unfollow_res.json()["followed_authors"] == []


def test_digest_selection_filters_by_followed_authors_and_excludes_muted(isolated_db):
    with database.transaction() as con:
        _insert_candidate(
            con,
            title="Followed Pick",
            author="Fonda Lee",
            status="recommended",
            score=91.0,
        )
        _insert_candidate(
            con,
            title="Unfollowed Pick",
            author="Catherine Chidgey",
            status="recommended",
            score=94.0,
        )
        _insert_candidate(
            con,
            title="Muted Co-author Pick",
            author="Fonda Lee & Muted Writer",
            status="recommended",
            score=96.0,
        )

    follow_author("Fonda Lee")
    mute_author("Muted Writer")

    preset_id = "followed-releases"
    database.upsert_setting(
        database.SAVED_FILTER_PRESETS_SETTING_KEY,
        json.dumps([
            {
                "id": preset_id,
                "name": "Followed Authors",
                "view": "discover",
                "filters": {
                    "q": "",
                    "genre": "",
                    "exclude_genres": [],
                    "source_id": None,
                    "published_after": None,
                    "published_before": None,
                    "length": "",
                    "series_mode": "all",
                    "author_familiarity": "followed_authors",
                    "release_status": "all",
                    "shortlist_sort": "score",
                    "tag": "",
                },
            }
        ]),
    )
    database.upsert_setting("digest_filter_preset_id", preset_id)
    database.upsert_setting("digest_minimum_score", "50")
    database.upsert_setting("digest_maximum_books", "10")

    preview = digest.digest_preview(database.private_settings())
    assert [book["title"] for book in preview["items"]] == ["Followed Pick"]


def test_followed_authors_scoped_per_profile(isolated_db):
    with TestClient(app) as client:
        admin_headers = authenticated_headers()
        secondary = profiles.create_account("reader2", "TempCred-1234!")
        profiles.update_password(secondary["id"], "ReaderTwo-Cred-5678!")
        main._ensure_profile_database(secondary["profile_id"], queue_initial_sync=False)
        session_id, _ = profiles.create_session(secondary["id"])
        secondary_headers = {"x-bookward-session": session_id}

        res1 = client.post(
            "/api/settings/followed-authors",
            json={"author": "Fonda Lee"},
            headers=admin_headers,
        )
        assert res1.status_code == 200

        overview2 = client.get("/api/overview", headers=secondary_headers)
        assert overview2.status_code == 200
        assert overview2.json()["settings"]["followed_authors"] == []

        res2 = client.post(
            "/api/settings/followed-authors",
            json={"author": "Sarah Penner"},
            headers=secondary_headers,
        )
        assert res2.status_code == 200

        overview1 = client.get("/api/overview", headers=admin_headers)
        assert [a["key"] for a in overview1.json()["settings"]["followed_authors"]] == [
            "fonda lee"
        ]
        overview2_after = client.get("/api/overview", headers=secondary_headers)
        assert [a["key"] for a in overview2_after.json()["settings"]["followed_authors"]] == [
            "sarah penner"
        ]
