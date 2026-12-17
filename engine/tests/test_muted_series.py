import json

import pytest
from fastapi.testclient import TestClient

from afterword_engine import database, digest
from afterword_engine.database import (
    MUTED_SERIES_SETTING_KEY,
    connect,
    initialize,
    is_book_series_muted,
    mute_series,
    muted_series_list,
    normalize_muted_series_entry,
    parse_muted_series,
    private_setting,
    unmute_series,
)
from afterword_engine.identity import StartedSeriesIndex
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


def _insert_read(con, *, title: str, author: str, rating: int = 4) -> int:
    cur = con.execute(
        """
        INSERT INTO reads (title, author, rating, read_at, source)
        VALUES (?, ?, ?, '2026-01-15', 'manual')
        """,
        (title, author, rating),
    )
    return int(cur.lastrowid)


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


def test_normalize_and_parse_muted_series():
    entry = normalize_muted_series_entry("The Expanse #2", author="James S. A. Corey")
    assert entry == {
        "key": "the expanse",
        "name": "The Expanse #2",
        "author_keys": ["james s a corey"],
    }

    assert normalize_muted_series_entry("Book 2") is None
    assert normalize_muted_series_entry("   ") is None

    parsed = parse_muted_series(
        json.dumps(
            [
                {"key": "foundation", "name": "Foundation", "author_keys": ["Isaac Asimov"]},
                {"key": "FOUNDATION", "name": "Foundation", "author_keys": ["Other Author"]},
                {"key": "", "name": ""},
                "The Broken Earth",
            ]
        )
    )
    assert parsed == [
        {
            "key": "foundation",
            "name": "Foundation",
            "author_keys": ["isaac asimov", "other author"],
        },
        {"key": "the broken earth", "name": "The Broken Earth"},
    ]


def test_single_word_series_requires_matching_author_keys():
    muted = [
        {"key": "foundation", "name": "Foundation", "author_keys": ["isaac asimov"]},
        {"key": "the expanse", "name": "The Expanse"},
    ]

    # Single-word series matches same author
    assert is_book_series_muted(
        {"title": "Foundation and Empire (Foundation, #2)", "author": "Isaac Asimov"},
        muted,
    )
    # Single-word series does NOT match unrelated author
    assert not is_book_series_muted(
        {"title": "Stonework (Foundation, #2)", "author": "Jane Builder"},
        muted,
    )
    # Single-word series with no author_keys stored does not suppress anything
    assert not is_book_series_muted(
        {"title": "Foundation and Empire (Foundation, #2)", "author": "Isaac Asimov"},
        [{"key": "foundation", "name": "Foundation"}],
    )
    # Multi-word series matches regardless of author keys
    assert is_book_series_muted(
        {"title": "Caliban's War (The Expanse, #2)", "author": "Any Author"},
        muted,
    )


def test_mute_and_unmute_series_persists_in_settings_table(isolated_db):
    entry, updated, added = mute_series("Red Rising", author="Pierce Brown")
    assert added is True
    assert entry == {
        "key": "red rising",
        "name": "Red Rising",
        "author_keys": ["pierce brown"],
    }
    assert updated == [entry]

    # Idempotent mute for same normalized series and author
    entry2, updated2, added2 = mute_series("  red   rising ", author="Pierce Brown")
    assert added2 is False
    assert entry2 == entry
    assert updated2 == [entry]

    raw = private_setting(MUTED_SERIES_SETTING_KEY)
    assert json.loads(raw) == [entry]

    removed_entry, remaining, removed = unmute_series("red rising")
    assert removed is True
    assert removed_entry == entry
    assert remaining == []
    assert muted_series_list() == []


def test_started_series_index_excludes_muted_series():
    reads = [
        {"title": "Red Rising (Red Rising, #1)", "author": "Pierce Brown"},
        {"title": "Foundation (Foundation, #1)", "author": "Isaac Asimov"},
        {"title": "Leviathan Wakes (The Expanse, #1)", "author": "James S. A. Corey"},
    ]
    muted = [
        {"key": "red rising", "name": "Red Rising", "author_keys": ["pierce brown"]},
        {"key": "foundation", "name": "Foundation", "author_keys": ["different author"]},
    ]
    index = StartedSeriesIndex.from_reads(reads, muted_series=muted)
    assert "red rising" not in index.entries
    assert "foundation" in index.entries
    assert "the expanse" in index.entries

    is_cont, _ = index.match_candidate(
        {"title": "Golden Son (Red Rising, #2)", "author": "Pierce Brown"},
        series_name="Red Rising",
    )
    assert is_cont is False

    is_cont_foundation, _ = index.match_candidate(
        {"title": "Foundation and Empire (Foundation, #2)", "author": "Isaac Asimov"},
        series_name="Foundation",
    )
    assert is_cont_foundation is True


def test_recommendation_rows_filters_muted_series_and_keeps_shortlist_and_standalones(
    isolated_db,
):
    with database.transaction() as con:
        _insert_read(con, title="Red Rising (Red Rising, #1)", author="Pierce Brown")
        rec_muted = _insert_candidate(
            con,
            title="Golden Son (Red Rising, #2)",
            author="Pierce Brown",
            status="recommended",
        )
        new_muted = _insert_candidate(
            con,
            title="Morning Star (Red Rising, #3)",
            author="Pierce Brown",
            status="new",
        )
        rec_standalone_same_author = _insert_candidate(
            con,
            title="A Standalone Tale",
            author="Pierce Brown",
            status="recommended",
        )
        rec_other_series_same_author = _insert_candidate(
            con,
            title="First Book (Other Saga, #1)",
            author="Pierce Brown",
            status="recommended",
        )
        saved_muted = _insert_candidate(
            con,
            title="Iron Gold (Red Rising, #4)",
            author="Pierce Brown",
            status="saved",
        )
        imported_muted = _insert_candidate(
            con,
            title="Dark Age (Red Rising, #5)",
            author="Pierce Brown",
            status="imported",
        )
        rejected_muted = _insert_candidate(
            con,
            title="Light Bringer (Red Rising, #6)",
            author="Pierce Brown",
            status="rejected",
        )
        con.execute(
            "INSERT INTO feedback (candidate_id, action) VALUES (?, 'reject')",
            (rejected_muted,),
        )

    mute_series("Red Rising", author="Pierce Brown")

    with connect() as con:
        rec_ids = {
            row["id"]
            for row in _recommendation_rows(con, statuses=("recommended", "new"), limit=None)
        }
        assert rec_muted not in rec_ids
        assert new_muted not in rec_ids
        assert rec_standalone_same_author in rec_ids
        assert rec_other_series_same_author in rec_ids

        started_filter_ids = {
            row["id"]
            for row in _recommendation_rows(
                con,
                statuses=("recommended",),
                series_mode="started_series",
                limit=None,
            )
        }
        assert rec_muted not in started_filter_ids

        shortlist_ids = {
            row["id"]
            for row in _recommendation_rows(
                con, statuses=("saved", "imported"), include_imported=True, limit=None
            )
        }
        assert saved_muted in shortlist_ids
        assert imported_muted in shortlist_ids

        archive_ids = {
            row["id"]
            for row in _recommendation_rows(con, statuses=("rejected",), limit=None)
        }
        assert rejected_muted in archive_ids


def test_digest_candidate_rows_excludes_muted_series(isolated_db):
    with database.transaction() as con:
        muted_id = _insert_candidate(
            con,
            title="Golden Son (Red Rising, #2)",
            author="Pierce Brown",
            status="recommended",
            score=95.0,
        )
        standalone_id = _insert_candidate(
            con,
            title="Standalone Pierce",
            author="Pierce Brown",
            status="recommended",
            score=90.0,
        )

    mute_series("Red Rising", author="Pierce Brown")

    preview = digest.digest_preview({"minimum_score": 50, "maximum_books": 10})
    candidate_ids = {row["id"] for row in preview["items"]}
    assert muted_id not in candidate_ids
    assert standalone_id in candidate_ids

    unmute_series("red rising")
    preview_after = digest.digest_preview({"minimum_score": 50, "maximum_books": 10})
    candidate_ids_after = {row["id"] for row in preview_after["items"]}
    assert muted_id in candidate_ids_after
    assert standalone_id in candidate_ids_after


def test_muted_series_api_endpoints_and_started_series_route(isolated_db):
    with database.transaction() as con:
        _insert_read(con, title="Red Rising (Red Rising, #1)", author="Pierce Brown")
        _insert_read(con, title="Leviathan Wakes (The Expanse, #1)", author="James S. A. Corey")
        _insert_candidate(
            con,
            title="Golden Son (Red Rising, #2)",
            author="Pierce Brown",
            status="recommended",
        )
        _insert_candidate(
            con,
            title="Caliban's War (The Expanse, #2)",
            author="James S. A. Corey",
            status="recommended",
        )

    with TestClient(app) as client:
        headers = authenticated_headers()

        before = client.get("/api/reading-history/started-series", headers=headers)
        assert before.status_code == 200
        before_keys = {item["series_key"] for item in before.json()}
        assert {"red rising", "the expanse"} <= before_keys

        # Mute Red Rising
        mute_resp = client.post(
            "/api/settings/muted-series",
            json={"series": "Red Rising", "author": "Pierce Brown"},
            headers=headers,
        )
        assert mute_resp.status_code == 200
        payload = mute_resp.json()
        assert payload["added"] is True
        assert payload["muted"]["key"] == "red rising"
        assert payload["muted"]["author_keys"] == ["pierce brown"]

        # Settings payload includes muted_series
        settings_resp = client.get("/api/settings", headers=headers)
        assert settings_resp.status_code == 200
        assert settings_resp.json()["muted_series"] == [payload["muted"]]

        # Started series excludes Red Rising, keeps The Expanse
        after_mute = client.get("/api/reading-history/started-series", headers=headers)
        assert after_mute.status_code == 200
        after_keys = {item["series_key"] for item in after_mute.json()}
        assert "red rising" not in after_keys
        assert "the expanse" in after_keys

        # Unmute Red Rising
        unmute_resp = client.post(
            "/api/settings/muted-series/unmute",
            json={"key": "red rising"},
            headers=headers,
        )
        assert unmute_resp.status_code == 200
        assert unmute_resp.json()["removed"] is True
        assert unmute_resp.json()["muted_series"] == []

        # Started series restores Red Rising
        restored = client.get("/api/reading-history/started-series", headers=headers)
        assert restored.status_code == 200
        restored_keys = {item["series_key"] for item in restored.json()}
        assert "red rising" in restored_keys


def test_started_series_index_combines_include_excluded_and_muted_series():
    reads = [
        {
            "title": "All Systems Red (The Murderbot Diaries, #1)",
            "author": "Martha Wells",
            "exclude_from_recommendations": 0,
        },
        {
            "title": "Gideon the Ninth (The Locked Tomb, #1)",
            "author": "Tamsyn Muir",
            "exclude_from_recommendations": 1,
        },
        {
            "title": "Dune",
            "author": "Frank Herbert",
            "exclude_from_recommendations": 0,
        },
    ]
    muted = [
        {"key": "the murderbot diaries", "name": "The Murderbot Diaries"},
        {"key": "dune", "name": "Dune", "author_keys": ["frank herbert"]},
    ]

    default_index = StartedSeriesIndex.from_reads(reads, muted_series=muted)
    assert default_index.entries == {}
    assert default_index.eponymous_titles == {}

    included_index = StartedSeriesIndex.from_reads(
        reads, include_excluded=True, muted_series=muted
    )
    assert set(included_index.entries.keys()) == {"the locked tomb"}
    assert included_index.eponymous_titles == {}


def test_resolve_started_series_respects_exclude_muted_and_eponymous_titles(
    isolated_db,
):
    from afterword_engine.main import _resolve_started_series

    with database.transaction() as con:
        _insert_read(con, title="Dune", author="Frank Herbert")
    mute_series("Dune", author="Frank Herbert")

    statements: list[str] = []
    with connect() as con:
        con.set_trace_callback(statements.append)
        unfiltered = _resolve_started_series(connection=con)
        assert "dune" in unfiltered.eponymous_titles
        assert not any("FROM settings" in stmt for stmt in statements)

        statements.clear()
        filtered = _resolve_started_series(connection=con, exclude_muted=True)
        assert "dune" not in filtered.eponymous_titles
        assert filtered.match_candidate(
            {"title": "Dune Messiah (Dune, #2)", "author": "Frank Herbert"},
            series_name="Dune",
            series_label="Dune #2",
        ) == (False, None)
        assert any("FROM settings" in stmt for stmt in statements)


def _insert_provenance_series_tags(con, candidate_id: int, series_tags: list[str]) -> None:
    con.execute(
        """
        INSERT INTO metadata_field_provenance (
            entity_type, entity_id, field, provider, source_payload
        ) VALUES ('candidate', ?, 'genres', 'openlibrary', ?)
        """,
        (candidate_id, json.dumps({"payload": {"series_tags": series_tags}})),
    )


def test_provenance_only_series_tags_muted_in_discover_and_digest(isolated_db, monkeypatch):
    from afterword_engine import main as main_module

    with database.transaction() as con:
        rec_muted = _insert_candidate(
            con,
            title="The Shadow of What Was Lost",
            author="James Islington",
            status="recommended",
            genres='["Fantasy"]',
            score=95.0,
        )
        new_muted = _insert_candidate(
            con,
            title="An Echo of Things to Come",
            author="James Islington",
            status="new",
            genres='["Fantasy"]',
            score=92.0,
        )
        standalone_id = _insert_candidate(
            con,
            title="A Standalone Fantasy",
            author="James Islington",
            status="recommended",
            genres='["Fantasy"]',
            score=88.0,
        )
        saved_muted = _insert_candidate(
            con,
            title="The Light of All That Falls",
            author="James Islington",
            status="saved",
            genres='["Fantasy"]',
            score=91.0,
        )
        imported_muted = _insert_candidate(
            con,
            title="Licanius Companion",
            author="James Islington",
            status="imported",
            genres='["Fantasy"]',
            score=90.0,
        )
        rejected_muted = _insert_candidate(
            con,
            title="Licanius Deleted Scene",
            author="James Islington",
            status="rejected",
            genres='["Fantasy"]',
            score=89.0,
        )
        con.execute(
            "INSERT INTO feedback (candidate_id, action) VALUES (?, 'reject')",
            (rejected_muted,),
        )
        _insert_provenance_series_tags(con, rec_muted, ["series:The Licanius Trilogy #1"])
        _insert_provenance_series_tags(con, new_muted, ["series:The Licanius Trilogy #2"])
        _insert_provenance_series_tags(con, saved_muted, ["series:The Licanius Trilogy #3"])
        _insert_provenance_series_tags(con, imported_muted, ["series:The Licanius Trilogy #4"])
        _insert_provenance_series_tags(con, rejected_muted, ["series:The Licanius Trilogy #5"])

    mute_series("The Licanius Trilogy", author="James Islington")

    prov_calls: list[list[int]] = []
    real_load_prov = main_module._load_candidate_provenance_series_tags

    def tracking_load_prov(candidate_ids, connection=None):
        prov_calls.append(sorted(int(cid) for cid in candidate_ids if cid is not None))
        return real_load_prov(candidate_ids, connection=connection)

    monkeypatch.setattr(
        main_module, "_load_candidate_provenance_series_tags", tracking_load_prov
    )

    with connect() as con:
        rec_ids = {
            row["id"]
            for row in _recommendation_rows(con, statuses=("recommended", "new"), limit=None)
        }
        assert rec_muted not in rec_ids
        assert new_muted not in rec_ids
        assert standalone_id in rec_ids

        # When both muted_series and series_mode/search are active, provenance is queried once
        prov_calls.clear()
        filtered_ids = {
            row["id"]
            for row in _recommendation_rows(
                con,
                statuses=("recommended",),
                series_mode="series_starter",
                search="Licanius",
                limit=None,
            )
        }
        assert filtered_ids == set()
        assert len(prov_calls) == 1

        # Shortlist and decision archive visibility rules remain preserved
        shortlist_ids = {
            row["id"]
            for row in _recommendation_rows(
                con, statuses=("saved", "imported"), include_imported=True, limit=None
            )
        }
        assert saved_muted in shortlist_ids
        assert imported_muted in shortlist_ids

        archive_ids = {
            row["id"]
            for row in _recommendation_rows(con, statuses=("rejected",), limit=None)
        }
        assert rejected_muted in archive_ids

    digest_cfg = {"minimum_score": 50, "maximum_books": 10, "only_new": False}
    digest_ids = {row["id"] for row in digest._candidate_rows(digest_cfg)}
    assert rec_muted not in digest_ids
    assert standalone_id in digest_ids

    unmute_series("the licanius trilogy")
    with connect() as con:
        unmuted_discover_ids = {
            row["id"]
            for row in _recommendation_rows(con, statuses=("recommended",), limit=None)
        }
        assert rec_muted in unmuted_discover_ids
    unmuted_digest_ids = {row["id"] for row in digest._candidate_rows(digest_cfg)}
    assert rec_muted in unmuted_digest_ids


def test_provenance_only_series_tags_discover_and_digest_filter_parity(isolated_db):
    with database.transaction() as con:
        _insert_read(
            con,
            title="The Fifth Season (The Broken Earth, #1)",
            author="N. K. Jemisin",
        )
        starter_id = _insert_candidate(
            con,
            title="The Shadow of What Was Lost",
            author="James Islington",
            status="recommended",
            genres='["Fantasy"]',
            score=95.0,
        )
        continuation_id = _insert_candidate(
            con,
            title="The Obelisk Gate",
            author="N. K. Jemisin",
            status="recommended",
            genres='["Fantasy"]',
            score=92.0,
        )
        standalone_id = _insert_candidate(
            con,
            title="Piranesi",
            author="Susanna Clarke",
            status="recommended",
            genres='["Fantasy"]',
            score=90.0,
        )
        _insert_provenance_series_tags(con, starter_id, ["series:The Licanius Trilogy #1"])
        _insert_provenance_series_tags(con, continuation_id, ["series:The Broken Earth #2"])

    digest_cfg = {"minimum_score": 50, "maximum_books": 10, "only_new": False}
    cases = [
        ({"series_mode": "standalone"}, {standalone_id}),
        ({"series_mode": "series_starter"}, {starter_id}),
        ({"series_mode": "started_series"}, {continuation_id}),
        ({"q": "Licanius"}, {starter_id}),
    ]

    with connect() as con:
        for filters, expected_ids in cases:
            discover_ids = {
                row["id"]
                for row in _recommendation_rows(
                    con,
                    statuses=("recommended",),
                    series_mode=filters.get("series_mode"),
                    search=filters.get("q"),
                    limit=None,
                )
            }
            digest_ids = {
                row["id"]
                for row in digest._candidate_rows(
                    digest_cfg,
                    preset={"filters": filters},
                )
            }
            assert discover_ids == expected_ids
            assert digest_ids == expected_ids


def test_provenance_hydration_skips_unfiltered_queries_and_tolerates_missing_table(
    isolated_db, monkeypatch
):
    from afterword_engine import main as main_module
    from afterword_engine import recommendation_filters

    with database.transaction() as con:
        standalone_id = _insert_candidate(
            con,
            title="Piranesi",
            author="Susanna Clarke",
            status="recommended",
            genres='["Fantasy"]',
            score=90.0,
        )

    prov_calls: list[list[int]] = []
    real_load_prov = recommendation_filters.load_candidate_provenance_series_tags

    def tracking_load_prov(candidate_ids, connection=None):
        prov_calls.append(sorted(int(cid) for cid in candidate_ids if cid is not None))
        return real_load_prov(candidate_ids, connection=connection)

    monkeypatch.setattr(
        recommendation_filters, "load_candidate_provenance_series_tags", tracking_load_prov
    )
    monkeypatch.setattr(
        main_module, "_load_candidate_provenance_series_tags", tracking_load_prov
    )

    digest_cfg = {"minimum_score": 50, "maximum_books": 10, "only_new": False}
    with connect() as con:
        discover_rows = _recommendation_rows(con, statuses=("recommended",), limit=None)
    digest_rows = digest._candidate_rows(digest_cfg)
    assert [row["id"] for row in discover_rows] == [standalone_id]
    assert [row["id"] for row in digest_rows] == [standalone_id]
    assert prov_calls == []

    # Databases without metadata_field_provenance continue to work without errors
    with database.transaction() as con:
        con.execute("DROP TABLE metadata_field_provenance")
    mute_series("The Licanius Trilogy", author="James Islington")

    with connect() as con:
        discover_after_drop = _recommendation_rows(
            con,
            statuses=("recommended",),
            series_mode="standalone",
            search="Piranesi",
            limit=None,
        )
    digest_after_drop = digest._candidate_rows(
        digest_cfg,
        preset={"filters": {"series_mode": "standalone", "q": "Piranesi"}},
    )
    assert [row["id"] for row in discover_after_drop] == [standalone_id]
    assert [row["id"] for row in digest_after_drop] == [standalone_id]

