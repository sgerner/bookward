import json
from pathlib import Path

from fastapi.testclient import TestClient

from afterword_engine.book_quotes import MAX_ENTITY_NOTE_LENGTH
from afterword_engine.config import settings
from afterword_engine.database import (
    MUTED_SERIES_SETTING_KEY,
    connect,
    fetch_entity_notes_map,
    held_series_list,
    hold_series,
    mute_series,
    muted_series_list,
    save_saved_filter_presets,
    saved_filter_presets_list,
    upsert_entity_note,
    upsert_setting,
)
from afterword_engine.main import app
from afterword_engine.taxonomy import TAXONOMY_MAX_LENGTHS
from auth_helpers import authenticated_headers


def _seed_taxonomy_library(con) -> dict[str, int]:
    con.execute("DELETE FROM jobs")
    con.execute("DELETE FROM book_copies")
    con.execute("DELETE FROM read_completions")
    con.execute("DELETE FROM entity_notes")
    con.execute("DELETE FROM held_series")
    con.execute("DELETE FROM reads")
    con.execute("DELETE FROM candidates")

    source_id = int(con.execute("SELECT id FROM sources LIMIT 1").fetchone()["id"])

    r1 = int(
        con.execute(
            "INSERT INTO reads("
            "title, author, source, publisher, imprint, narrator, translator, acquisition_source"
            ") VALUES(?, ?, 'manual', ?, ?, ?, ?, ?)",
            (
                "The Way of Kings",
                "Brandon Sanderson",
                "Tor",
                "Tor Fantasy",
                "Michael Krammer",
                "Anne Postic",
                "Powell's",
            ),
        ).lastrowid
    )
    r2 = int(
        con.execute(
            "INSERT INTO reads("
            "title, author, source, publisher, imprint, narrator, translator, acquisition_source"
            ") VALUES(?, ?, 'manual', ?, ?, ?, ?, ?)",
            (
                "Words of Radiance",
                "Brandon Sanderson",
                "Tor Books",
                "Tor Sci-Fi",
                "Michael Kramer",
                "Ann Postic",
                "Powells Books",
            ),
        ).lastrowid
    )
    r3 = int(
        con.execute(
            "INSERT INTO reads("
            "title, author, source, publisher, imprint, narrator, translator, acquisition_source"
            ") VALUES(?, ?, 'manual', ?, ?, ?, ?, ?)",
            (
                "Mistborn",
                "Brandon Sanderson",
                "tor",
                "tor fantasy",
                "michael krammer",
                "anne postic",
                "powell's",
            ),
        ).lastrowid
    )

    c1 = int(
        con.execute(
            "INSERT INTO candidates("
            "title, author, description, source_url, source_id, status, normalized_key, "
            "genres, publisher, imprint, narrator, translator, acquisition_source"
            ") VALUES(?, ?, 'Desc', 'https://example.test/c1', ?, 'saved', 'c1::author', ?, ?, ?, ?, ?, ?)",
            (
                "Oathbringer",
                "Brandon Sanderson",
                source_id,
                json.dumps(["Fantasy", "series:Stormlight #3"]),
                "Tor",
                "Tor Fantasy",
                "Michael Krammer",
                "Anne Postic",
                "Powell's",
            ),
        ).lastrowid
    )
    c2 = int(
        con.execute(
            "INSERT INTO candidates("
            "title, author, description, source_url, source_id, status, normalized_key, "
            "genres, publisher, imprint, narrator, translator, acquisition_source"
            ") VALUES(?, ?, 'Desc', 'https://example.test/c2', ?, 'recommended', 'c2::author', ?, ?, ?, ?, ?, ?)",
            (
                "Rhythm of War",
                "Brandon Sanderson",
                source_id,
                json.dumps(["Fantasy", "series:The Stormlight Archive #4"]),
                "Tor Books",
                "Tor Sci-Fi",
                "Michael Kramer",
                "Ann Postic",
                "Powells Books",
            ),
        ).lastrowid
    )

    # Extra read_completions row with misspelled narrator
    con.execute(
        "INSERT INTO read_completions(read_id, read_at, rating, source, narrator) "
        "VALUES(?, '2025-01-10', 5, 'manual', ?)",
        (r1, "Michael Krammer"),
    )

    # Extra book_copies rows with acquisition_source
    con.execute(
        "INSERT INTO book_copies(read_id, is_primary, book_format, acquisition_source) "
        "VALUES(?, 1, 'print', ?)",
        (r1, "Powell's"),
    )
    con.execute(
        "INSERT INTO book_copies(candidate_id, is_primary, book_format, acquisition_source) "
        "VALUES(?, 1, 'ebook', ?)",
        (c1, "Powells Books"),
    )

    # Saved filter preset referencing acquisition_source
    save_saved_filter_presets(
        [
            {
                "id": "powells-shelf",
                "name": "Powell's Purchases",
                "view": "history",
                "filters": {
                    "acquisition_source": "Powell's",
                },
            }
        ],
        connection=con,
    )

    # Held series for both spelling variants
    hold_series(
        "Stormlight",
        author="Brandon Sanderson",
        connection=con,
    )
    hold_series(
        "The Stormlight Archive",
        author="B. Sanderson",
        connection=con,
    )

    # Entity notes for series, narrator, and translator (both source and target)
    upsert_entity_note(
        con,
        entity_type="series",
        entity_key="stormlight",
        display_name="Stormlight",
        note="Source series note.",
    )
    upsert_entity_note(
        con,
        entity_type="series",
        entity_key="the stormlight archive",
        display_name="The Stormlight Archive",
        note="Target series note.",
    )
    upsert_entity_note(
        con,
        entity_type="narrator",
        entity_key="michael krammer",
        display_name="Michael Krammer",
        note="Typo narrator note.",
    )
    upsert_entity_note(
        con,
        entity_type="narrator",
        entity_key="michael kramer",
        display_name="Michael Kramer",
        note="Primary narrator note.",
    )
    upsert_entity_note(
        con,
        entity_type="translator",
        entity_key="anne postic",
        display_name="Anne Postic",
        note="Source translator note.",
    )
    upsert_entity_note(
        con,
        entity_type="translator",
        entity_key="ann postic",
        display_name="Ann Postic",
        note="Target translator note.",
    )

    con.commit()
    return {"r1": r1, "r2": r2, "r3": r3, "c1": c1, "c2": c2}


def test_taxonomy_summary_counts_for_all_six_categories(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "taxonomy_summary.db"))
    monkeypatch.setattr(settings, "backup_dir", "")

    with TestClient(app) as client:
        headers = authenticated_headers()
        with connect() as con:
            _seed_taxonomy_library(con)

        # 1. publisher
        pub = client.get("/api/taxonomy?field=publisher", headers=headers)
        assert pub.status_code == 200
        pub_data = pub.json()
        assert pub_data["field"] == "publisher"
        assert pub_data["max_length"] == TAXONOMY_MAX_LENGTHS["publisher"]
        pub_by_val = {item["value"].casefold(): item for item in pub_data["values"]}
        assert pub_by_val["tor"]["read_count"] == 2
        assert pub_by_val["tor"]["candidate_count"] == 1
        assert pub_by_val["tor"]["shortlist_count"] == 1
        assert pub_by_val["tor"]["total_count"] == 3
        assert pub_by_val["tor books"]["read_count"] == 1
        assert pub_by_val["tor books"]["candidate_count"] == 1
        assert pub_by_val["tor books"]["total_count"] == 2

        # 2. imprint
        imp = client.get("/api/taxonomy?field=imprint", headers=headers)
        assert imp.status_code == 200
        imp_by_val = {item["value"].casefold(): item for item in imp.json()["values"]}
        assert imp_by_val["tor fantasy"]["read_count"] == 2
        assert imp_by_val["tor fantasy"]["candidate_count"] == 1
        assert imp_by_val["tor sci-fi"]["total_count"] == 2

        # 3. series
        ser = client.get("/api/taxonomy?field=series", headers=headers)
        assert ser.status_code == 200
        ser_by_val = {item["value"].casefold(): item for item in ser.json()["values"]}
        assert ser_by_val["stormlight"]["candidate_count"] == 1
        assert ser_by_val["stormlight"]["shortlist_count"] == 1
        assert ser_by_val["stormlight"]["held_series_count"] == 1
        assert ser_by_val["stormlight"]["entity_note_count"] == 1
        assert ser_by_val["stormlight"]["total_count"] == 3
        assert ser_by_val["the stormlight archive"]["total_count"] == 3

        # 4. narrator
        nar = client.get("/api/taxonomy?field=narrator", headers=headers)
        assert nar.status_code == 200
        nar_by_val = {item["value"].casefold(): item for item in nar.json()["values"]}
        assert nar_by_val["michael krammer"]["read_count"] == 2
        assert nar_by_val["michael krammer"]["candidate_count"] == 1
        assert nar_by_val["michael krammer"]["completion_count"] == 1
        assert nar_by_val["michael krammer"]["entity_note_count"] == 1
        assert nar_by_val["michael krammer"]["total_count"] == 5

        # 5. translator
        trn = client.get("/api/taxonomy?field=translator", headers=headers)
        assert trn.status_code == 200
        trn_by_val = {item["value"].casefold(): item for item in trn.json()["values"]}
        assert trn_by_val["anne postic"]["read_count"] == 2
        assert trn_by_val["anne postic"]["candidate_count"] == 1
        assert trn_by_val["anne postic"]["entity_note_count"] == 1
        assert trn_by_val["anne postic"]["total_count"] == 4

        # 6. acquisition_source
        acq = client.get("/api/taxonomy?field=acquisition_source", headers=headers)
        assert acq.status_code == 200
        acq_by_val = {item["value"].casefold(): item for item in acq.json()["values"]}
        assert acq_by_val["powell's"]["read_count"] == 2
        assert acq_by_val["powell's"]["candidate_count"] == 1
        assert acq_by_val["powell's"]["copy_count"] == 1
        assert acq_by_val["powell's"]["preset_count"] == 1
        assert acq_by_val["powell's"]["total_count"] == 5


def test_taxonomy_rename_and_merge_across_all_categories(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "taxonomy_merge.db"))
    monkeypatch.setattr(settings, "backup_dir", "")

    with TestClient(app) as client:
        headers = authenticated_headers()
        with connect() as con:
            _seed_taxonomy_library(con)

        # 1. Merge publisher "Tor" -> "Tor Books" (case-insensitive collision)
        pub_res = client.post(
            "/api/taxonomy/rename",
            json={"field": "publisher", "from_value": "Tor", "to_value": "Tor Books"},
            headers=headers,
        )
        assert pub_res.status_code == 200
        pub_body = pub_res.json()
        assert pub_body["merged"] is True
        assert pub_body["updated_reads"] == 2
        assert pub_body["updated_candidates"] == 1
        assert pub_body["updated_shortlist"] == 1
        assert pub_body["total_updated"] == 3
        assert len(pub_body["values"]) == 1
        assert pub_body["values"][0]["value"] == "Tor Books"
        assert pub_body["values"][0]["total_count"] == 5

        # 2. Rename imprint "Tor Fantasy" -> "Tor Epic Fantasy" (non-merge rename)
        imp_res = client.post(
            "/api/taxonomy/rename",
            json={
                "field": "imprint",
                "from_value": "Tor Fantasy",
                "to_value": "Tor Epic Fantasy",
            },
            headers=headers,
        )
        assert imp_res.status_code == 200
        imp_body = imp_res.json()
        assert imp_body["merged"] is False
        assert imp_body["updated_reads"] == 2
        assert imp_body["updated_candidates"] == 1
        assert imp_body["total_updated"] == 3

        # 3. Merge series "Stormlight" -> "The Stormlight Archive"
        ser_res = client.post(
            "/api/taxonomy/rename",
            json={
                "field": "series",
                "from_value": "Stormlight",
                "to_value": "The Stormlight Archive",
            },
            headers=headers,
        )
        assert ser_res.status_code == 200
        ser_body = ser_res.json()
        assert ser_body["merged"] is True
        assert ser_body["updated_candidates"] == 1
        assert ser_body["updated_held_series"] == 1
        assert ser_body["updated_entity_notes"] == 1
        assert ser_body["total_updated"] == 3
        with connect() as con:
            c1_genres = json.loads(
                con.execute(
                    "SELECT genres FROM candidates WHERE title = 'Oathbringer'"
                ).fetchone()["genres"]
            )
            assert "series:The Stormlight Archive #3" in c1_genres
            assert "Fantasy" in c1_genres

            held = held_series_list(connection=con)
            assert len(held) == 1
            assert held[0]["key"] == "the stormlight archive"
            assert set(held[0]["author_keys"]) >= {"brandon sanderson", "b sanderson"}

            series_notes = fetch_entity_notes_map(con, "series")
            assert list(series_notes.keys()) == ["the stormlight archive"]
            assert series_notes["the stormlight archive"]["note"] == (
                "Target series note.\n\nSource series note."
            )

        # 4. Merge narrator "Michael Krammer" -> "Michael Kramer"
        nar_res = client.post(
            "/api/taxonomy/rename",
            json={
                "field": "narrator",
                "from_value": "Michael Krammer",
                "to_value": "Michael Kramer",
            },
            headers=headers,
        )
        assert nar_res.status_code == 200
        nar_body = nar_res.json()
        assert nar_body["merged"] is True
        assert nar_body["updated_reads"] == 2
        assert nar_body["updated_candidates"] == 1
        assert nar_body["updated_completions"] == 1
        assert nar_body["updated_entity_notes"] == 1
        assert nar_body["total_updated"] == 5
        with connect() as con:
            comp_narrator = con.execute(
                "SELECT narrator FROM read_completions LIMIT 1"
            ).fetchone()["narrator"]
            assert comp_narrator == "Michael Kramer"
            narrator_notes = fetch_entity_notes_map(con, "narrator")
            assert list(narrator_notes.keys()) == ["michael kramer"]
            assert narrator_notes["michael kramer"]["note"] == (
                "Primary narrator note.\n\nTypo narrator note."
            )

        # 5. Merge translator "Anne Postic" -> "Ann Postic"
        trn_res = client.post(
            "/api/taxonomy/rename",
            json={
                "field": "translator",
                "from_value": "Anne Postic",
                "to_value": "Ann Postic",
            },
            headers=headers,
        )
        assert trn_res.status_code == 200
        trn_body = trn_res.json()
        assert trn_body["merged"] is True
        assert trn_body["updated_reads"] == 2
        assert trn_body["updated_candidates"] == 1
        assert trn_body["updated_entity_notes"] == 1
        assert trn_body["total_updated"] == 4
        with connect() as con:
            translator_notes = fetch_entity_notes_map(con, "translator")
            assert list(translator_notes.keys()) == ["ann postic"]
            assert translator_notes["ann postic"]["note"] == (
                "Target translator note.\n\nSource translator note."
            )

        # 6. Merge acquisition_source "Powell's" -> "Powells Books"
        acq_res = client.post(
            "/api/taxonomy/rename",
            json={
                "field": "acquisition_source",
                "from_value": "Powell's",
                "to_value": "Powells Books",
            },
            headers=headers,
        )
        assert acq_res.status_code == 200
        acq_body = acq_res.json()
        assert acq_body["merged"] is True
        assert acq_body["updated_reads"] == 2
        assert acq_body["updated_candidates"] == 1
        assert acq_body["updated_copies"] == 1
        assert acq_body["updated_presets"] == 1
        assert acq_body["total_updated"] == 5
        with connect() as con:
            copy_sources = [
                row["acquisition_source"]
                for row in con.execute("SELECT acquisition_source FROM book_copies").fetchall()
            ]
            assert copy_sources == ["Powells Books", "Powells Books"]
            presets = saved_filter_presets_list(connection=con)
            assert presets[0]["filters"]["acquisition_source"] == "Powells Books"


def test_taxonomy_validation_errors_return_400_without_modifying_data(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "taxonomy_validation.db"))
    monkeypatch.setattr(settings, "backup_dir", "")

    with TestClient(app) as client:
        headers = authenticated_headers()
        with connect() as con:
            _seed_taxonomy_library(con)

        # Unsupported field (including author, explicitly excluded from v1)
        assert client.get("/api/taxonomy?field=author", headers=headers).status_code == 400
        assert client.get("/api/taxonomy?field=unknown", headers=headers).status_code == 400
        assert (
            client.post(
                "/api/taxonomy/rename",
                json={"field": "author", "from_value": "A", "to_value": "B"},
                headers=headers,
            ).status_code
            == 400
        )

        # Blank source or target
        for field in (
            "publisher",
            "imprint",
            "series",
            "narrator",
            "translator",
            "acquisition_source",
        ):
            r_blank_to = client.post(
                "/api/taxonomy/rename",
                json={"field": field, "from_value": "Tor", "to_value": "   "},
                headers=headers,
            )
            assert r_blank_to.status_code == 400

            r_blank_from = client.post(
                "/api/taxonomy/rename",
                json={"field": field, "from_value": " ", "to_value": "Tor"},
                headers=headers,
            )
            assert r_blank_from.status_code == 400

            # Identical no-op rename
            r_same = client.post(
                "/api/taxonomy/rename",
                json={"field": field, "from_value": "Tor", "to_value": "Tor"},
                headers=headers,
            )
            assert r_same.status_code == 400

            # Over-length target
            too_long = "A" * (TAXONOMY_MAX_LENGTHS[field] + 1)
            r_long = client.post(
                "/api/taxonomy/rename",
                json={"field": field, "from_value": "Tor", "to_value": too_long},
                headers=headers,
            )
            assert r_long.status_code == 400

        # Verify stored data is completely unchanged
        pub = client.get("/api/taxonomy?field=publisher", headers=headers)
        assert pub.status_code == 200
        pub_by_val = {item["value"].casefold(): item for item in pub.json()["values"]}
        assert pub_by_val["tor"]["total_count"] == 3
        assert pub_by_val["tor books"]["total_count"] == 2


def test_taxonomy_merge_rejects_oversized_entity_notes_and_rolls_back(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "taxonomy_note_rollback.db"))
    monkeypatch.setattr(settings, "backup_dir", "")

    long_source_note = "S" * (MAX_ENTITY_NOTE_LENGTH - 50)
    long_target_note = "T" * (MAX_ENTITY_NOTE_LENGTH - 50)

    with TestClient(app) as client:
        headers = authenticated_headers()
        with connect() as con:
            _seed_taxonomy_library(con)
            mute_series("Stormlight", author="Brandon Sanderson", connection=con)
            save_saved_filter_presets(
                [
                    {
                        "id": "stormlight-view",
                        "name": "Stormlight Reads",
                        "view": "history",
                        "filters": {
                            "series_key": "stormlight",
                            "author": "Brandon Sanderson",
                        },
                    }
                ],
                connection=con,
            )
            upsert_entity_note(
                con,
                entity_type="series",
                entity_key="stormlight",
                display_name="Stormlight",
                note=long_source_note,
            )
            upsert_entity_note(
                con,
                entity_type="series",
                entity_key="the stormlight archive",
                display_name="The Stormlight Archive",
                note=long_target_note,
            )
            upsert_entity_note(
                con,
                entity_type="narrator",
                entity_key="michael krammer",
                display_name="Michael Krammer",
                note=long_source_note,
            )
            upsert_entity_note(
                con,
                entity_type="narrator",
                entity_key="michael kramer",
                display_name="Michael Kramer",
                note=long_target_note,
            )
            con.commit()

        # 1. Series merge with two long notes fails with 400 and rolls back everything
        ser_res = client.post(
            "/api/taxonomy/rename",
            json={
                "field": "series",
                "from_value": "Stormlight",
                "to_value": "The Stormlight Archive",
            },
            headers=headers,
        )
        assert ser_res.status_code == 400
        assert str(MAX_ENTITY_NOTE_LENGTH) in ser_res.json()["detail"]

        with connect() as con:
            c1_genres = json.loads(
                con.execute(
                    "SELECT genres FROM candidates WHERE title = 'Oathbringer'"
                ).fetchone()["genres"]
            )
            assert "series:Stormlight #3" in c1_genres
            assert "series:The Stormlight Archive #3" not in c1_genres

            held_keys = {entry["key"] for entry in held_series_list(connection=con)}
            assert held_keys == {"stormlight", "the stormlight archive"}

            muted = muted_series_list(connection=con)
            assert len(muted) == 1
            assert muted[0]["key"] == "stormlight"

            presets = saved_filter_presets_list(connection=con)
            assert presets[0]["filters"]["series_key"] == "stormlight"

            series_notes = fetch_entity_notes_map(con, "series")
            assert set(series_notes.keys()) == {"stormlight", "the stormlight archive"}
            assert series_notes["stormlight"]["note"] == long_source_note
            assert series_notes["the stormlight archive"]["note"] == long_target_note

        # 2. Narrator merge with two long notes also fails with 400 and rolls back reads/completions/notes
        nar_res = client.post(
            "/api/taxonomy/rename",
            json={
                "field": "narrator",
                "from_value": "Michael Krammer",
                "to_value": "Michael Kramer",
            },
            headers=headers,
        )
        assert nar_res.status_code == 400
        assert str(MAX_ENTITY_NOTE_LENGTH) in nar_res.json()["detail"]

        with connect() as con:
            read_narrators = {
                row["narrator"]
                for row in con.execute("SELECT narrator FROM reads").fetchall()
            }
            assert "Michael Krammer" in read_narrators
            comp_narrator = con.execute(
                "SELECT narrator FROM read_completions LIMIT 1"
            ).fetchone()["narrator"]
            assert comp_narrator == "Michael Krammer"
            narrator_notes = fetch_entity_notes_map(con, "narrator")
            assert set(narrator_notes.keys()) == {"michael krammer", "michael kramer"}
            assert narrator_notes["michael krammer"]["note"] == long_source_note
            assert narrator_notes["michael kramer"]["note"] == long_target_note


def test_taxonomy_series_rename_updates_muted_series_and_saved_views_atomically(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "taxonomy_series_mute_view.db"))
    monkeypatch.setattr(settings, "backup_dir", "")

    with TestClient(app) as client:
        headers = authenticated_headers()
        with connect() as con:
            _seed_taxonomy_library(con)
            mute_series("Stormlight", author="Brandon Sanderson", connection=con)
            mute_series("Wayfarers", author="Becky Chambers", connection=con)
            save_saved_filter_presets(
                [
                    {
                        "id": "stormlight-view",
                        "name": "Stormlight Five-Star",
                        "view": "history",
                        "filters": {
                            "series_key": "stormlight",
                            "author": "Brandon Sanderson",
                            "rating": "5",
                        },
                    },
                    {
                        "id": "wayfarers-view",
                        "name": "Wayfarers Cozy",
                        "view": "history",
                        "filters": {
                            "series_key": "wayfarers",
                            "rating": "4",
                        },
                    },
                ],
                connection=con,
            )
            upsert_setting("unrelated_setting_key", "preserve-me", connection=con)
            con.commit()

        summary_res = client.get("/api/taxonomy?field=series", headers=headers)
        assert summary_res.status_code == 200
        by_val = {
            item["value"].casefold(): item for item in summary_res.json()["values"]
        }
        assert by_val["stormlight"]["muted_series_count"] == 1
        assert by_val["stormlight"]["preset_count"] == 1

        rename_res = client.post(
            "/api/taxonomy/rename",
            json={
                "field": "series",
                "from_value": "Stormlight",
                "to_value": "The Stormlight Archive",
            },
            headers=headers,
        )
        assert rename_res.status_code == 200
        body = rename_res.json()
        assert body["updated_candidates"] == 1
        assert body["updated_held_series"] == 1
        assert body["updated_muted_series"] == 1
        assert body["updated_presets"] == 1
        assert body["updated_entity_notes"] == 1
        assert body["total_updated"] == 5

        with connect() as con:
            muted = {entry["key"]: entry for entry in muted_series_list(connection=con)}
            assert set(muted.keys()) == {"the stormlight archive", "wayfarers"}
            assert muted["the stormlight archive"]["name"] == "The Stormlight Archive"
            assert "brandon sanderson" in set(
                muted["the stormlight archive"].get("author_keys") or []
            )
            assert muted["wayfarers"]["name"] == "Wayfarers"
            assert "becky chambers" in set(
                muted["wayfarers"].get("author_keys") or []
            )

            presets = {
                str(p["id"]): p for p in saved_filter_presets_list(connection=con)
            }
            stormlight_filters = presets["stormlight-view"]["filters"]
            assert stormlight_filters["series_key"] == "the stormlight archive"
            assert stormlight_filters["author"] == "Brandon Sanderson"
            assert stormlight_filters["rating"] == "5"

            wayfarers_filters = presets["wayfarers-view"]["filters"]
            assert wayfarers_filters["series_key"] == "wayfarers"
            assert wayfarers_filters["rating"] == "4"

            unrelated = con.execute(
                "SELECT value FROM settings WHERE key = ?",
                ("unrelated_setting_key",),
            ).fetchone()
            assert unrelated is not None
            assert unrelated["value"] == "preserve-me"

        # Merging a second muted series into an already-muted target unions author constraints
        with connect() as con:
            mute_series("Archive", author="B. Sanderson", connection=con)
            con.commit()

        merge_mute_res = client.post(
            "/api/taxonomy/rename",
            json={
                "field": "series",
                "from_value": "Archive",
                "to_value": "The Stormlight Archive",
            },
            headers=headers,
        )
        assert merge_mute_res.status_code == 200
        assert merge_mute_res.json()["updated_muted_series"] == 1
        with connect() as con:
            muted = {entry["key"]: entry for entry in muted_series_list(connection=con)}
            assert set(muted.keys()) == {"the stormlight archive", "wayfarers"}
            assert {"brandon sanderson", "b sanderson"} <= set(
                muted["the stormlight archive"].get("author_keys") or []
            )


def _raw_muted_series_setting(con) -> list[dict]:
    row = con.execute(
        "SELECT value FROM settings WHERE key = ?",
        (MUTED_SERIES_SETTING_KEY,),
    ).fetchone()
    assert row is not None
    return json.loads(row["value"])


def test_taxonomy_series_rename_and_merge_preserves_mute_rule_label_metadata(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(
        settings, "db", str(tmp_path / "taxonomy_series_label_metadata.db")
    )
    monkeypatch.setattr(settings, "backup_dir", "")

    with TestClient(app) as client:
        headers = authenticated_headers()
        with connect() as con:
            _seed_taxonomy_library(con)
            upsert_setting(
                MUTED_SERIES_SETTING_KEY,
                json.dumps(
                    [
                        {
                            "key": "stormlight",
                            "name": "Stormlight",
                            "author_keys": ["brandon sanderson"],
                            "mode": "label",
                            "label_text": "Epic Fantasy",
                        },
                        {
                            "key": "wayfarers",
                            "name": "Wayfarers",
                            "author_keys": ["becky chambers"],
                            "mode": "label",
                            "label_text": "Cozy Sci-Fi",
                        },
                    ],
                    separators=(",", ":"),
                ),
                connection=con,
            )
            con.commit()

        # 1. Renaming to a new series key preserves mode, label_text, and author_keys
        rename_res = client.post(
            "/api/taxonomy/rename",
            json={
                "field": "series",
                "from_value": "Stormlight",
                "to_value": "The Stormlight Archive",
            },
            headers=headers,
        )
        assert rename_res.status_code == 200
        body = rename_res.json()
        assert body["updated_muted_series"] == 1
        resp_muted = {entry["key"]: entry for entry in body["muted_series"]}
        assert resp_muted["the stormlight archive"]["name"] == "The Stormlight Archive"
        assert resp_muted["the stormlight archive"]["mode"] == "label"
        assert resp_muted["the stormlight archive"]["label_text"] == "Epic Fantasy"
        assert resp_muted["the stormlight archive"]["author_keys"] == [
            "brandon sanderson"
        ]

        with connect() as con:
            stored = {entry["key"]: entry for entry in _raw_muted_series_setting(con)}
            assert set(stored.keys()) == {"the stormlight archive", "wayfarers"}
            assert stored["the stormlight archive"]["mode"] == "label"
            assert stored["the stormlight archive"]["label_text"] == "Epic Fantasy"
            assert stored["wayfarers"]["mode"] == "label"
            assert stored["wayfarers"]["label_text"] == "Cozy Sci-Fi"

        # 2. Casing-only rename also preserves mode and label_text
        casing_res = client.post(
            "/api/taxonomy/rename",
            json={
                "field": "series",
                "from_value": "The Stormlight Archive",
                "to_value": "The Stormlight archive",
            },
            headers=headers,
        )
        assert casing_res.status_code == 200
        with connect() as con:
            stored = {entry["key"]: entry for entry in _raw_muted_series_setting(con)}
            assert stored["the stormlight archive"]["name"] == "The Stormlight archive"
            assert stored["the stormlight archive"]["mode"] == "label"
            assert stored["the stormlight archive"]["label_text"] == "Epic Fantasy"

        # 3. Merging two compatible label rules (same mode and identical label_text) unions author_keys
        with connect() as con:
            current = _raw_muted_series_setting(con)
            current.append(
                {
                    "key": "archive",
                    "name": "Archive",
                    "author_keys": ["b sanderson"],
                    "mode": "label",
                    "label_text": "Epic Fantasy",
                }
            )
            upsert_setting(
                MUTED_SERIES_SETTING_KEY,
                json.dumps(current, separators=(",", ":")),
                connection=con,
            )
            con.commit()

        merge_res = client.post(
            "/api/taxonomy/rename",
            json={
                "field": "series",
                "from_value": "Archive",
                "to_value": "The Stormlight Archive",
            },
            headers=headers,
        )
        assert merge_res.status_code == 200
        assert merge_res.json()["updated_muted_series"] == 1
        with connect() as con:
            stored = {entry["key"]: entry for entry in _raw_muted_series_setting(con)}
            assert set(stored.keys()) == {"the stormlight archive", "wayfarers"}
            merged_entry = stored["the stormlight archive"]
            assert merged_entry["name"] == "The Stormlight Archive"
            assert merged_entry["mode"] == "label"
            assert merged_entry["label_text"] == "Epic Fantasy"
            assert set(merged_entry["author_keys"]) == {
                "brandon sanderson",
                "b sanderson",
            }


def test_taxonomy_series_merge_rejects_incompatible_mute_rule_collisions_and_rolls_back(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(
        settings, "db", str(tmp_path / "taxonomy_series_mute_collision.db")
    )
    monkeypatch.setattr(settings, "backup_dir", "")

    collision_cases = [
        (
            "mode_mismatch",
            [
                {
                    "key": "stormlight",
                    "name": "Stormlight",
                    "author_keys": ["brandon sanderson"],
                    "mode": "label",
                    "label_text": "Epic Fantasy",
                },
                {
                    "key": "the stormlight archive",
                    "name": "The Stormlight Archive",
                    "author_keys": ["brandon sanderson"],
                },
            ],
            "incompatible mute rule modes",
        ),
        (
            "different_custom_labels",
            [
                {
                    "key": "stormlight",
                    "name": "Stormlight",
                    "mode": "label",
                    "label_text": "Epic Fantasy",
                },
                {
                    "key": "the stormlight archive",
                    "name": "The Stormlight Archive",
                    "mode": "label",
                    "label_text": "Wait for omnibus",
                },
            ],
            "different custom label text",
        ),
        (
            "custom_vs_default_label",
            [
                {
                    "key": "stormlight",
                    "name": "Stormlight",
                    "mode": "label",
                    "label_text": "Epic Fantasy",
                },
                {
                    "key": "the stormlight archive",
                    "name": "The Stormlight Archive",
                    "mode": "label",
                },
            ],
            "different custom label text",
        ),
    ]

    with TestClient(app) as client:
        headers = authenticated_headers()
        for _case_name, muted_rules, expected_error_snippet in collision_cases:
            with connect() as con:
                _seed_taxonomy_library(con)
                upsert_setting(
                    MUTED_SERIES_SETTING_KEY,
                    json.dumps(muted_rules, separators=(",", ":")),
                    connection=con,
                )
                save_saved_filter_presets(
                    [
                        {
                            "id": "stormlight-view",
                            "name": "Stormlight Reads",
                            "view": "history",
                            "filters": {
                                "series_key": "stormlight",
                                "author": "Brandon Sanderson",
                            },
                        }
                    ],
                    connection=con,
                )
                con.commit()

            res = client.post(
                "/api/taxonomy/rename",
                json={
                    "field": "series",
                    "from_value": "Stormlight",
                    "to_value": "The Stormlight Archive",
                },
                headers=headers,
            )
            assert res.status_code == 400
            assert expected_error_snippet in res.json()["detail"]

            # Verify full transactional rollback across candidates, held_series,
            # muted_series, saved_filter_presets, and entity_notes
            with connect() as con:
                c1_genres = json.loads(
                    con.execute(
                        "SELECT genres FROM candidates WHERE title = 'Oathbringer'"
                    ).fetchone()["genres"]
                )
                assert "series:Stormlight #3" in c1_genres
                assert "series:The Stormlight Archive #3" not in c1_genres

                held_keys = {entry["key"] for entry in held_series_list(connection=con)}
                assert held_keys == {"stormlight", "the stormlight archive"}

                stored_muted = _raw_muted_series_setting(con)
                assert stored_muted == muted_rules

                presets = saved_filter_presets_list(connection=con)
                assert presets[0]["filters"]["series_key"] == "stormlight"

                series_notes = fetch_entity_notes_map(con, "series")
                assert set(series_notes.keys()) == {
                    "stormlight",
                    "the stormlight archive",
                }


