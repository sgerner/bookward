import json
from pathlib import Path

from fastapi.testclient import TestClient

from afterword_engine.config import settings
from afterword_engine.database import (
    connect,
    fetch_entity_notes_map,
    held_series_list,
    hold_series,
    save_saved_filter_presets,
    saved_filter_presets_list,
    upsert_entity_note,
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
