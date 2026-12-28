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


def test_excluded_reads_omitted_from_discover_digests_and_started_series_and_imported_sequels_included():
    from afterword_engine.digest import _candidate_rows as digest_candidate_rows

    initialize(seed_demo=False)
    future_date = (date.today() + timedelta(days=90)).isoformat()

    with connect() as con:
        con.execute("DELETE FROM reads")
        con.execute("DELETE FROM candidates")
        source_id = _insert_source(con, "Exclusion Series Feed")

        # Excluded-only series: The Locked Tomb #1 (marked exclude_from_recommendations=1)
        cur_excluded = con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source, exclude_from_recommendations) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            ("Gideon the Ninth (The Locked Tomb, #1)", "Tamsyn Muir", 2.0, "2025-01-10", "manual", 1),
        )
        excluded_read_id = int(cur_excluded.lastrowid)

        # Mixed-exclusion series: Murderbot #1 included, #2 excluded (with a different author spelling)
        con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source, exclude_from_recommendations) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            ("All Systems Red (The Murderbot Diaries, #1)", "Martha Wells", 5.0, "2025-02-01", "manual", 0),
        )
        con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source, exclude_from_recommendations) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            ("Artificial Condition (The Murderbot Diaries, #2)", "Martha Wells (Excluded)", 2.0, "2025-03-01", "manual", 1),
        )

        # Candidate matching the excluded read itself: must still be suppressed as already read
        _insert_candidate(
            con,
            source_id=source_id,
            title="Gideon the Ninth (The Locked Tomb, #1)",
            author="Tamsyn Muir",
            status="recommended",
            release_date="2019-09-10",
        )
        # Sequel to the excluded-only series: should NOT be surfaced under started_series or labeled Continues
        _insert_candidate(
            con,
            source_id=source_id,
            title="Harrow the Ninth (The Locked Tomb, #2)",
            author="Tamsyn Muir",
            status="recommended",
            release_date="2020-08-04",
        )
        # Sequels to the mixed series:
        # - #3 imported shortlist (upcoming)
        # - #4 saved shortlist
        # - #5 recommended in Discover
        _insert_candidate(
            con,
            source_id=source_id,
            title="Rogue Protocol (The Murderbot Diaries, #3)",
            author="Martha Wells",
            status="imported",
            release_date=future_date,
        )
        _insert_candidate(
            con,
            source_id=source_id,
            title="Exit Strategy (The Murderbot Diaries, #4)",
            author="Martha Wells",
            status="saved",
            release_date="2018-10-02",
        )
        _insert_candidate(
            con,
            source_id=source_id,
            title="Network Effect (The Murderbot Diaries, #5)",
            author="Martha Wells",
            status="recommended",
            release_date="2020-05-05",
        )
        # Standalone candidate for digest standalone preset check
        _insert_candidate(
            con,
            source_id=source_id,
            title="Piranesi",
            author="Susanna Clarke",
            status="recommended",
            release_date="2020-09-15",
        )
        con.commit()

    with TestClient(app) as client:
        headers = authenticated_headers()

        # 1. Discover with series_mode=started_series omits sequels of excluded-only reads
        started_rec_res = client.get(
            "/api/recommendations?status=recommended&series_mode=started_series",
            headers=headers,
        )
        assert started_rec_res.status_code == 200
        started_recs = started_rec_res.json()
        assert [item["title"] for item in started_recs] == [
            "Network Effect (The Murderbot Diaries, #5)"
        ]
        assert started_recs[0]["series_continuation"] is True
        assert started_recs[0]["series_context"] == (
            "Continues The Murderbot Diaries (read #1)"
        )

        # 2. Discover (all recommended):
        #    - suppresses the excluded read itself (Gideon the Ninth) as already read
        #    - does not attach "Continues The Locked Tomb" to Harrow the Ninth
        all_rec_res = client.get("/api/recommendations?status=recommended", headers=headers)
        assert all_rec_res.status_code == 200
        by_title = {item["title"]: item for item in all_rec_res.json()}
        assert "Gideon the Ninth (The Locked Tomb, #1)" not in by_title
        harrow = by_title["Harrow the Ninth (The Locked Tomb, #2)"]
        assert harrow["series_continuation"] is False
        assert harrow["series_context"] is None

        # 3. Digest _candidate_rows with started_series preset omits excluded-only sequels
        digest_cfg = {"minimum_score": 0, "maximum_books": 20, "only_new": False}
        digest_started = digest_candidate_rows(
            digest_cfg,
            preset={"name": "Started", "filters": {"series_mode": "started_series"}},
        )
        assert [item["title"] for item in digest_started] == [
            "Network Effect (The Murderbot Diaries, #5)"
        ]

        # Digest _candidate_rows with standalone preset keeps only standalone candidates
        # (and never treats excluded-only reads as continuations or surfaces the excluded read)
        digest_standalone = digest_candidate_rows(
            digest_cfg,
            preset={"name": "Standalone", "filters": {"series_mode": "standalone"}},
        )
        assert [item["title"] for item in digest_standalone] == ["Piranesi"]

        # 4. GET /api/reading-history/started-series:
        #    - omits excluded-only series (The Locked Tomb)
        #    - counts only included reads (read_count=1, read_volumes=["1"], latest_volume="1")
        #    - includes both imported (#3, upcoming) and saved (#4) shortlist sequels
        overview_res = client.get("/api/reading-history/started-series", headers=headers)
        assert overview_res.status_code == 200
        overview = overview_res.json()
        assert [item["series_key"] for item in overview] == ["the murderbot diaries"]

        murderbot = overview[0]
        assert murderbot["display_name"] == "The Murderbot Diaries"
        assert murderbot["author"] == "Martha Wells"
        assert murderbot["read_volumes"] == ["1"]
        assert murderbot["latest_volume"] == "1"
        assert murderbot["read_count"] == 1
        assert murderbot["discover_count"] == 1
        assert murderbot["shortlist_count"] == 2
        assert murderbot["upcoming_count"] == 1
        assert murderbot["next_candidate_title"] == "Rogue Protocol (The Murderbot Diaries, #3)"
        assert murderbot["next_candidate_volume"] == "3"

        # 5. Cache invalidation: clearing exclude_from_recommendations makes The Locked Tomb appear
        with connect() as con:
            con.execute(
                "UPDATE reads SET exclude_from_recommendations = 0 WHERE id = ?",
                (excluded_read_id,),
            )
            con.commit()

        refreshed_res = client.get(
            "/api/recommendations?status=recommended&series_mode=started_series",
            headers=headers,
        )
        assert refreshed_res.status_code == 200
        refreshed_titles = {item["title"] for item in refreshed_res.json()}
        assert refreshed_titles == {
            "Network Effect (The Murderbot Diaries, #5)",
            "Harrow the Ninth (The Locked Tomb, #2)",
        }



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


def test_started_series_endpoint_returns_missing_volumes_roles_and_fail_closed_pub_years():
    import hashlib
    from afterword_engine.identity import read_metadata_identity_hash

    initialize(seed_demo=False)

    with connect() as con:
        con.execute("DELETE FROM reads")
        con.execute("DELETE FROM candidates")
        source_id = _insert_source(con, "Classification Feed")

        # Series 1: Read #1, #2, #4 -> missing_volumes == ["3"]
        r1 = int(
            con.execute(
                "INSERT INTO reads(title, author, rating, read_at, source, openlibrary_work_id) VALUES (?, ?, ?, ?, ?, ?)",
                ("First Book (Gap Chronicles, #1)", "Ada Writer", 5.0, "2024-05-01", "manual", "/works/OL101W"),
            ).lastrowid
        )
        con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source) VALUES (?, ?, ?, ?, ?)",
            ("Second Book (Gap Chronicles, #2)", "Ada Writer", 4.5, "2024-06-01", "manual"),
        )
        con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source) VALUES (?, ?, ?, ?, ?)",
            ("Fourth Book (Gap Chronicles, #4)", "Ada Writer", 4.0, "2024-07-01", "manual"),
        )

        # Attach verified fail-closed publication year (2018) to read #1 only
        read_row_1 = dict(
            con.execute(
                "SELECT id,title,author,additional_authors,isbn,openlibrary_work_id,read_at FROM reads WHERE id=?",
                (r1,),
            ).fetchone()
        )
        r1_release = "2018-04-10"
        r1_hash = hashlib.sha256(r1_release.encode("utf-8")).hexdigest()
        con.execute(
            """
            INSERT INTO read_metadata(
                read_id, identity_hash, verified_work_id, identity_provider,
                identity_provider_id, release_date, metadata_provenance
            ) VALUES (?, ?, ?, 'openlibrary', ?, ?, ?)
            """,
            (
                r1,
                read_metadata_identity_hash(read_row_1),
                "/works/OL101W",
                "/works/OL101W",
                r1_release,
                json.dumps(
                    {
                        "fields": {
                            "release_date": {
                                "provider": "openlibrary",
                                "provider_id": "/works/OL101W",
                                "source_field": "first_publish_date",
                                "value_sha256": r1_hash,
                            }
                        }
                    }
                ),
            ),
        )

        # Candidate #3 (missing core volume) with verified publication year 2020
        c3 = _insert_candidate(
            con,
            source_id=source_id,
            title="Third Book (Gap Chronicles, #3)",
            author="Ada Writer",
            status="recommended",
            release_date="2020-09-15",
        )
        c3_release = "2020-09-15"
        c3_hash = hashlib.sha256(c3_release.encode("utf-8")).hexdigest()
        con.execute(
            "UPDATE candidate_quality SET provider='openlibrary', work_id='/works/OL103W' WHERE candidate_id=?",
            (c3,),
        )
        con.execute(
            """
            INSERT INTO metadata_field_provenance(
                entity_type, entity_id, field, provider, provider_id, source_payload
            ) VALUES ('candidate', ?, 'release_date', 'openlibrary', '/works/OL103W', ?)
            """,
            (
                c3,
                json.dumps(
                    {
                        "field": "release_date",
                        "field_provenance": {
                            "provider": "openlibrary",
                            "provider_id": "/works/OL103W",
                            "source_field": "first_publish_date",
                            "value_sha256": c3_hash,
                        },
                        "payload": {
                            "key": "/works/OL103W",
                            "publication_date": "2020",
                            "publication_date_source_field": "first_publish_year",
                        },
                    }
                ),
            ),
        )

        # Unverified candidate #5 (must fail closed to first_publication_year=None)
        _insert_candidate(
            con,
            source_id=source_id,
            title="Fifth Book (Gap Chronicles, #5)",
            author="Ada Writer",
            status="saved",
            release_date="2023-02-01",
        )

        # Series 2: Novella #0.5 + Omnibus #1-3 + Core #4 -> no gaps
        con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source) VALUES (?, ?, ?, ?, ?)",
            ("Origin Short (Omni Saga, #0.5)", "Ben Author", 4.0, "2024-01-01", "manual"),
        )
        con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source) VALUES (?, ?, ?, ?, ?)",
            ("Trilogy Omnibus (Omni Saga, #1-3)", "Ben Author", 5.0, "2024-02-01", "manual"),
        )
        con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source) VALUES (?, ?, ?, ?, ?)",
            ("Fourth Novel (Omni Saga, #4)", "Ben Author", 4.5, "2024-03-01", "manual"),
        )
        con.commit()

    with TestClient(app) as client:
        headers = authenticated_headers()
        res = client.get("/api/reading-history/started-series", headers=headers)
        assert res.status_code == 200
        by_key = {item["series_key"]: item for item in res.json()}

        gap = by_key["gap chronicles"]
        assert gap["missing_volumes"] == ["3"]
        assert gap["read_volumes"] == ["1", "2", "4"]
        assert gap["latest_volume"] == "4"
        assert gap["next_candidate_title"] == "Fifth Book (Gap Chronicles, #5)"
        assert [e["volume"] for e in gap["entries"]] == ["1", "2", "3", "4", "5"]
        assert [e["role"] for e in gap["entries"]] == ["core", "core", "core", "core", "core"]
        assert [e["status"] for e in gap["entries"]] == ["read", "read", "candidate", "read", "candidate"]
        assert [e["first_publication_year"] for e in gap["entries"]] == [2018, None, 2020, None, None]

        omni = by_key["omni saga"]
        assert omni["missing_volumes"] == []
        assert [e["volume"] for e in omni["entries"]] == ["0.5", "1-3", "4"]
        assert [e["role"] for e in omni["entries"]] == ["novella", "omnibus", "core"]
        assert all(e["first_publication_year"] is None for e in omni["entries"])



def test_omnibus_suggestion_and_excluded_reads_do_not_create_gaps():
    initialize()
    with connect() as con:
        source_id = _insert_source(con)
        for volume, excluded in ((1, 0), (2, 1), (3, 0)):
            con.execute(
                "INSERT INTO reads(title, author, source, exclude_from_recommendations) "
                "VALUES (?, 'Cy Author', 'manual', ?)",
                (f"Part {volume} (Tide Cycle, #{volume})", excluded),
            )
        for title in ("Tide Collected (Tide Cycle, #1-4)", "Fourth (Tide Cycle, #4)"):
            _insert_candidate(con, source_id=source_id, title=title, author="Cy Author")
        con.commit()

    with TestClient(app) as client:
        res = client.get(
            "/api/reading-history/started-series", headers=authenticated_headers()
        )
    [series] = res.json()
    assert series["missing_volumes"] == []
    assert series["next_candidate_volume"] == "4"


def test_starter_filter_rejects_conflicting_explicit_series_numbers_across_surfaces():
    from afterword_engine.digest import _candidate_rows as digest_candidate_rows

    initialize(seed_demo=False)
    with connect() as con:
        source_id = _insert_source(con, "Starter Evidence")
        titles = {
            "starter": "Genuine First (Genuine Saga, #1)",
            "decimal": "2025 Guide (Genuine Cycle, #1.0)",
            "multiple": "Equal Rites (Discworld, #3) (Witches, #1)",
            "fraction": "Bridge (Parent Cycle, #0.5) (New Cycle, #1)",
            "range": "Collected (Parent Cycle, #1-3) (New Saga, #1)",
            "tag": "Tagged Start (Side Saga, #1)",
            "saved": "Saved Start (Side Story, #1)",
        }
        ids = {
            name: _insert_candidate(
                con, source_id=source_id, title=title, author=f"Writer {name}",
                status="saved" if name == "saved" else "recommended",
            )
            for name, title in titles.items()
        }
        for name in ("tag", "saved"):
            con.execute(
                "INSERT INTO metadata_field_provenance(entity_type,entity_id,field,provider,source_payload) "
                "VALUES ('candidate',?,'genres','openlibrary',?)",
                (ids[name], json.dumps({"payload": {"series_tags": ["series:Parent Saga #3"]}})),
            )
        con.commit()

    with TestClient(app, headers=authenticated_headers()) as client:
        all_recs = client.get("/api/recommendations", params={"status": "recommended"})
        assert all_recs.status_code == 200
        by_id = {item["id"]: item for item in all_recs.json()}
        assert by_id[ids["multiple"]]["series_label"] == "Witches #1"
        assert by_id[ids["multiple"]]["series_volume"] == "1"
        assert by_id[ids["multiple"]]["is_series_starter"] is False
        assert by_id[ids["tag"]]["is_series_starter"] is False
        assert by_id[ids["starter"]]["is_series_starter"] is True

        all_saved = client.get("/api/recommendations", params={"status": "saved"})
        assert all_saved.status_code == 200
        assert all_saved.json()[0]["is_series_starter"] is False

        discover = client.get(
            "/api/recommendations",
            params={"status": "recommended", "series_mode": "series_starter"},
        )
        assert discover.status_code == 200
        assert {item["id"] for item in discover.json()} == {ids["starter"], ids["decimal"]}
        shortlist = client.get(
            "/api/recommendations", params={"status": "saved", "series_mode": "series_starter"},
        )
        assert shortlist.status_code == 200
        assert not shortlist.json()

    digest = digest_candidate_rows(
        {"minimum_score": 0, "maximum_books": 20, "only_new": False},
        preset={"name": "Starters", "filters": {"series_mode": "series_starter"}},
    )
    assert {item["id"] for item in digest} == {ids["starter"], ids["decimal"]}

    # Overview's decision archive has a separate formatting path.
    with TestClient(app, headers=authenticated_headers()) as client:
        assert client.post(
            f"/api/recommendations/{ids['tag']}/feedback", json={"action": "reject"}
        ).status_code == 200
        overview = client.get("/api/overview")
        assert overview.status_code == 200
        decision = next(item for item in overview.json()["decisions"] if item["id"] == ids["tag"])
        assert decision["series_label"] == "Side Saga #1"
        assert decision["is_series_starter"] is False


def test_starter_marker_checks_preserve_unrelated_numbers_and_earlier_tags():
    from afterword_engine.identity import has_nonstarter_series_evidence

    assert not has_nonstarter_series_evidence("2025 Bestseller (New Saga, #1)", ["science fiction"])
    assert not has_nonstarter_series_evidence("First (New Saga, #1.0)", ["series:Parent #01"])
    assert has_nonstarter_series_evidence("Entry (Parent, #2) (Child, #1)")
    assert has_nonstarter_series_evidence("Entry (Parent #2, Child #1)")
    assert has_nonstarter_series_evidence("Entry (Parent, #1-3) (Child, #1)")
    assert has_nonstarter_series_evidence("Entry (Parent, Vol. II) (Child, #1)")
    assert has_nonstarter_series_evidence("Entry: Book Three of the Parent Cycle (Child, #1)")
    assert has_nonstarter_series_evidence("Entry (Parent, Books 1–3) (Child, #1)")
    assert has_nonstarter_series_evidence("Entry (Parent ＃２) (Child, #1)")
    assert not has_nonstarter_series_evidence("Best Books 2020 (Child, #1)")
    assert not has_nonstarter_series_evidence("A #2 Bestseller (Child, #1)")
    assert not has_nonstarter_series_evidence("Notebook II (Child, #1)")
    assert has_nonstarter_series_evidence("Entry (Child, #1)", ["series:Child #1", "series:Parent #2"])
    assert has_nonstarter_series_evidence("Entry (Child, #1)", ["series:Parent #2, Child #1"])
    assert _matches_recommendation_filter(
        {"title": "Entry (Child, #1)", "genres": '["series:Parent #2"]'},
        series_mode="series_starter",
    ) is False


def test_precomputed_series_labels_check_provenance_only_for_possible_starters():
    from afterword_engine.recommendation_filters import hydrate_recommendation_series_labels

    items = [
        {"id": 4, "title": "Fourth", "series_label": "Outer #4"},
        {"id": 5, "title": "New beginnings", "series_label": "Inner #1"},
        {"id": 6, "title": "Other book", "series_label": None},
    ]
    lookups = []

    def provenance(ids, _connection):
        lookups.append(ids)
        return {5: ["series:Inner #1", "series:Outer #5"]}

    for _ in range(2):
        hydrate_recommendation_series_labels(items, provenance_loader=provenance)
        assert [item["is_series_starter"] for item in items] == [False, False, False]
    assert lookups == [[5]]
    assert items[1]["series_label"] == "Inner #1"
    assert not _matches_recommendation_filter(items[1], series_mode="series_starter")
