from __future__ import annotations

from datetime import date, timedelta
import json

from fastapi.testclient import TestClient

from afterword_engine.database import connect, initialize, mutate_saved_filter_presets
from afterword_engine.identity import is_series_starter_volume
from afterword_engine.main import _matches_recommendation_filter, _normalize_series_mode, app
from auth_helpers import authenticated_headers


def _insert_source(con, name: str = "Feed A") -> int:
    cur = con.execute(
        "INSERT INTO sources(name, url, enabled) VALUES (?, ?, 1)",
        (name, f"https://example.com/{name.lower().replace(' ', '-')}.xml"),
    )
    return int(cur.lastrowid)


def _insert_candidate(
    con,
    *,
    source_id: int,
    title: str,
    author: str,
    status: str = "recommended",
    genres: list[str] | None = None,
    release_date: str | None = "2024-05-01",
    date_kind: str = "publication",
    score: float = 82.0,
) -> int:
    normalized_key = f"{title.lower()}::{author.lower()}"
    cur = con.execute(
        "INSERT INTO candidates("
        "source_id, title, author, description, genres, explanation, "
        "release_date, date_kind, score, status, normalized_key"
        ") VALUES (?, ?, ?, '', ?, '[]', ?, ?, ?, ?, ?)",
        (
            source_id,
            title,
            author,
            json.dumps(genres or ["Science Fiction"]),
            release_date,
            date_kind,
            score,
            status,
            normalized_key,
        ),
    )
    candidate_id = int(cur.lastrowid)
    con.execute(
        "INSERT OR REPLACE INTO candidate_quality(candidate_id, quality_status, flags_json) VALUES (?, 'accepted', '[]')",
        (candidate_id,),
    )
    return candidate_id


def test_is_series_starter_volume_semantics():
    assert is_series_starter_volume("1") is True
    assert is_series_starter_volume("1.0") is True
    assert is_series_starter_volume(" 01 ") is True
    assert is_series_starter_volume("0.5") is False
    assert is_series_starter_volume("1.5") is False
    assert is_series_starter_volume("2") is False
    assert is_series_starter_volume("1-3") is False
    assert is_series_starter_volume("") is False
    assert is_series_starter_volume(None) is False


def test_normalize_and_match_series_starter_filter():
    assert _normalize_series_mode("series_starter") == "series_starter"
    assert _normalize_series_mode("  SERIES_STARTER  ") == "series_starter"

    book_1 = {
        "title": "Gideon the Ninth (The Locked Tomb, #1)",
        "author": "Tamsyn Muir",
        "genres": '["Science Fiction"]',
    }
    book_1_decimal = {
        "title": "Starter Book",
        "author": "Author A",
        "genres": '["Fantasy"]',
        "is_standalone": False,
        "series_continuation": False,
        "series_label": "Example Saga #1.0",
        "series_name": "Example Saga",
        "series_volume": "1.0",
    }
    novella_05 = {
        "title": "Prequel Novella (The Locked Tomb, #0.5)",
        "author": "Tamsyn Muir",
        "genres": '["Science Fiction"]',
    }
    novella_15 = {
        "title": "Bridge Novella (The Locked Tomb, #1.5)",
        "author": "Tamsyn Muir",
        "genres": '["Science Fiction"]',
    }
    book_2 = {
        "title": "Harrow the Ninth (The Locked Tomb, #2)",
        "author": "Tamsyn Muir",
        "genres": '["Science Fiction"]',
    }
    standalone = {
        "title": "Piranesi",
        "author": "Susanna Clarke",
        "genres": '["Fantasy"]',
    }

    assert _matches_recommendation_filter(book_1, series_mode="series_starter") is True
    assert _matches_recommendation_filter(book_1_decimal, series_mode="series_starter") is True
    assert _matches_recommendation_filter(novella_05, series_mode="series_starter") is False
    assert _matches_recommendation_filter(novella_15, series_mode="series_starter") is False
    assert _matches_recommendation_filter(book_2, series_mode="series_starter") is False
    assert _matches_recommendation_filter(standalone, series_mode="series_starter") is False


def test_reading_history_includes_derived_series_metadata_and_started_series_endpoint():
    initialize(seed_demo=False)
    future_date = (date.today() + timedelta(days=90)).isoformat()

    with connect() as con:
        con.execute("DELETE FROM reads")
        con.execute("DELETE FROM candidates")
        source_id = _insert_source(con, "Series Feed")

        # Started series 1: The Locked Tomb (volumes 1 and 3 read)
        con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source) VALUES (?, ?, ?, ?, ?)",
            ("Gideon the Ninth (The Locked Tomb, #1)", "Tamsyn Muir", 5.0, "2025-01-10", "manual"),
        )
        con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source) VALUES (?, ?, ?, ?, ?)",
            ("Nona the Ninth (The Locked Tomb, #3)", "Tamsyn Muir", 4.5, "2026-02-15", "manual"),
        )
        # Started series 2: Wayfarers (volume 2 read)
        con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source) VALUES (?, ?, ?, ?, ?)",
            ("A Closed and Common Orbit (Wayfarers, #2)", "Becky Chambers", 5.0, "2025-11-01", "manual"),
        )
        # Standalone read
        con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source) VALUES (?, ?, ?, ?, ?)",
            ("Piranesi", "Susanna Clarke", 4.0, "2025-08-01", "manual"),
        )

        # Candidates for The Locked Tomb: #2 in Discover, #4 upcoming in Discover
        _insert_candidate(
            con,
            source_id=source_id,
            title="Harrow the Ninth (The Locked Tomb, #2)",
            author="Tamsyn Muir",
            status="recommended",
            release_date="2020-08-04",
        )
        _insert_candidate(
            con,
            source_id=source_id,
            title="Alecto the Ninth (The Locked Tomb, #4)",
            author="Tamsyn Muir",
            status="recommended",
            release_date=future_date,
        )
        # Candidates for Wayfarers: #3 shortlisted, #4 in Discover
        _insert_candidate(
            con,
            source_id=source_id,
            title="Record of a Spaceborn Few (Wayfarers, #3)",
            author="Becky Chambers",
            status="saved",
            release_date="2018-07-24",
        )
        _insert_candidate(
            con,
            source_id=source_id,
            title="The Galaxy, and the Ground Within (Wayfarers, #4)",
            author="Becky Chambers",
            status="recommended",
            release_date="2021-04-20",
        )
        # Series starter candidate (new series Book 1) + novella + standalone
        _insert_candidate(
            con,
            source_id=source_id,
            title="Jade City (The Green Bone Saga, #1)",
            author="Fonda Lee",
            status="recommended",
            release_date="2017-11-07",
        )
        _insert_candidate(
            con,
            source_id=source_id,
            title="Jade Shards (The Green Bone Saga, #0.5)",
            author="Fonda Lee",
            status="recommended",
            release_date="2023-07-11",
        )
        _insert_candidate(
            con,
            source_id=source_id,
            title="The Left Hand of Darkness",
            author="Ursula K. Le Guin",
            status="recommended",
            release_date="1969-03-01",
        )
        con.commit()

    with TestClient(app) as client:
        headers = authenticated_headers()

        # 1. GET /api/reading-history returns a JSON array with derived series fields
        hist_res = client.get("/api/reading-history", headers=headers)
        assert hist_res.status_code == 200
        history_items = hist_res.json()
        assert isinstance(history_items, list)
        by_title = {item["title"]: item for item in history_items}

        nona = by_title["Nona the Ninth (The Locked Tomb, #3)"]
        assert nona["series_label"] == "The Locked Tomb #3"
        assert nona["series_name"] == "The Locked Tomb"
        assert nona["series_volume"] == "3"
        assert nona["series_key"] == "the locked tomb"

        piranesi = by_title["Piranesi"]
        assert piranesi["series_label"] is None
        assert piranesi["series_name"] is None
        assert piranesi["series_volume"] is None
        assert piranesi["series_key"] is None

        # 2. GET /api/reading-history/started-series returns grouped overview
        started_res = client.get("/api/reading-history/started-series", headers=headers)
        assert started_res.status_code == 200
        started_items = started_res.json()
        assert isinstance(started_items, list)
        assert len(started_items) == 2

        by_key = {item["series_key"]: item for item in started_items}
        locked_tomb = by_key["the locked tomb"]
        assert locked_tomb["display_name"] == "The Locked Tomb"
        assert locked_tomb["author"] == "Tamsyn Muir"
        assert locked_tomb["read_volumes"] == ["1", "3"]
        assert locked_tomb["latest_volume"] == "3"
        assert locked_tomb["read_count"] == 2
        assert locked_tomb["discover_count"] == 2
        assert locked_tomb["shortlist_count"] == 0
        assert locked_tomb["upcoming_count"] == 1
        assert locked_tomb["next_candidate_title"] == "Alecto the Ninth (The Locked Tomb, #4)"
        assert locked_tomb["next_candidate_volume"] == "4"

        wayfarers = by_key["wayfarers"]
        assert wayfarers["display_name"] == "Wayfarers"
        assert wayfarers["author"] == "Becky Chambers"
        assert wayfarers["read_volumes"] == ["2"]
        assert wayfarers["latest_volume"] == "2"
        assert wayfarers["read_count"] == 1
        assert wayfarers["discover_count"] == 1
        assert wayfarers["shortlist_count"] == 1
        assert wayfarers["upcoming_count"] == 0
        assert wayfarers["next_candidate_title"] == "Record of a Spaceborn Few (Wayfarers, #3)"
        assert wayfarers["next_candidate_volume"] == "3"

        # 3. GET /api/recommendations?series_mode=series_starter returns only Book 1 entries
        rec_res = client.get(
            "/api/recommendations?status=recommended&series_mode=series_starter",
            headers=headers,
        )
        assert rec_res.status_code == 200
        rec_titles = [item["title"] for item in rec_res.json()]
        assert rec_titles == ["Jade City (The Green Bone Saga, #1)"]


def test_saved_filter_preset_accepts_series_starter():
    initialize(seed_demo=False)
    affected, updated, changed = mutate_saved_filter_presets(
        "add",
        name="Book 1 starters",
        view="discover",
        filters={"series_mode": "series_starter"},
    )
    assert changed is True
    assert affected is not None
    assert affected["filters"]["series_mode"] == "series_starter"
    assert any(p["filters"]["series_mode"] == "series_starter" for p in updated)


def test_recommendations_search_hydrates_provenance_only_series_tags(monkeypatch):
    import afterword_engine.main as main_module

    initialize(seed_demo=False)

    with connect() as con:
        con.execute("DELETE FROM reads")
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM metadata_field_provenance")
        source_id = _insert_source(con, "Provenance Feed")

        discover_id = _insert_candidate(
            con,
            source_id=source_id,
            title="The Obelisk Gate",
            author="N. K. Jemisin",
            status="recommended",
            genres=["Fantasy"],
            release_date="2016-08-16",
        )
        shortlist_id = _insert_candidate(
            con,
            source_id=source_id,
            title="The Stone Sky",
            author="N. K. Jemisin",
            status="saved",
            genres=["Fantasy"],
            release_date="2017-08-15",
        )
        _insert_candidate(
            con,
            source_id=source_id,
            title="Piranesi",
            author="Susanna Clarke",
            status="recommended",
            genres=["Fantasy"],
            release_date="2020-09-15",
        )
        for cid in (discover_id, shortlist_id):
            con.execute(
                """INSERT INTO metadata_field_provenance(
                    entity_type, entity_id, field, provider, source_payload
                ) VALUES ('candidate', ?, 'genres', 'openlibrary', ?)""",
                (
                    cid,
                    json.dumps({"payload": {"series_tags": ["series:The Broken Earth"]}}),
                ),
            )
        con.commit()

    real_load_prov = main_module._load_candidate_provenance_series_tags
    prov_calls: list[list[int]] = []

    def tracking_load_prov(candidate_ids, connection=None):
        prov_calls.append(list(candidate_ids))
        return real_load_prov(candidate_ids, connection=connection)

    monkeypatch.setattr(
        main_module, "_load_candidate_provenance_series_tags", tracking_load_prov
    )

    with TestClient(app) as client:
        headers = authenticated_headers()

        discover_res = client.get(
            "/api/recommendations?status=recommended&search=The%20Broken%20Earth",
            headers=headers,
        )
        assert discover_res.status_code == 200
        discover_items = discover_res.json()
        assert [item["title"] for item in discover_items] == ["The Obelisk Gate"]
        assert discover_items[0]["series_name"] == "The Broken Earth"
        # Hydrated once during filtering and not re-queried post-slice
        assert len(prov_calls) == 1

        prov_calls.clear()
        shortlist_res = client.get(
            "/api/recommendations?status=saved&search=The%20Broken%20Earth",
            headers=headers,
        )
        assert shortlist_res.status_code == 200
        shortlist_items = shortlist_res.json()
        assert [item["title"] for item in shortlist_items] == ["The Stone Sky"]
        assert shortlist_items[0]["series_name"] == "The Broken Earth"
        assert len(prov_calls) == 1
