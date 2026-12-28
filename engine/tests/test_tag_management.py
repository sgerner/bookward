import json
from pathlib import Path

from fastapi.testclient import TestClient

from afterword_engine import database as db_module
from afterword_engine import main as main_module
from afterword_engine import profiles as profiles_module
from afterword_engine.config import settings
from afterword_engine.custom_lists import (
    create_custom_list_in_connection,
    get_custom_list_detail_in_connection,
)
from afterword_engine.database import (
    connect,
    delete_personal_tag,
    rename_personal_tag,
    save_saved_filter_presets,
    saved_filter_presets_list,
    summarize_personal_tags,
)
from afterword_engine.main import MAX_PERSONAL_TAG_LENGTH, MAX_PERSONAL_TAGS, app
from auth_helpers import authenticated_headers


def _seed_library_with_tags(con) -> dict[str, int]:
    con.execute("DELETE FROM jobs")
    con.execute("DELETE FROM reads")
    con.execute("DELETE FROM candidates")
    source_id = int(con.execute("SELECT id FROM sources LIMIT 1").fetchone()["id"])

    r1 = int(
        con.execute(
            "INSERT INTO reads(title,author,source,tags) VALUES('Dune','Frank Herbert','manual',?)",
            (json.dumps(["sci-fi", "book-club"]),),
        ).lastrowid
    )
    r2 = int(
        con.execute(
            "INSERT INTO reads(title,author,source,tags) VALUES('Hyperion','Dan Simmons','manual',?)",
            (json.dumps(["sci-fi-favorites", "sci-fi"]),),
        ).lastrowid
    )
    r3 = int(
        con.execute(
            "INSERT INTO reads(title,author,source,tags) VALUES('Ancillary Justice','Ann Leckie','manual',?)",
            (json.dumps(["sci-fi-favorites"]),),
        ).lastrowid
    )

    c1 = int(
        con.execute(
            "INSERT INTO candidates(title,author,description,source_url,source_id,status,normalized_key,tags) "
            "VALUES('Piranesi','Susanna Clarke','House','https://example.test/piranesi',?,'saved','piranesi::susanna clarke',?)",
            (source_id, json.dumps(["book-club", "sci-fi-favorites"])),
        ).lastrowid
    )
    c2 = int(
        con.execute(
            "INSERT INTO candidates(title,author,description,source_url,source_id,status,normalized_key,tags) "
            "VALUES('Leviathan Wakes','James S. A. Corey','Space','https://example.test/lw',?,'imported','leviathan wakes::james s a corey',?)",
            (source_id, json.dumps(["SCI-FI"])),
        ).lastrowid
    )
    c3 = int(
        con.execute(
            "INSERT INTO candidates(title,author,description,source_url,source_id,status,normalized_key,tags) "
            "VALUES('Old Pass','Some Author','Desc','https://example.test/pass',?,'passed','old pass::some author',?)",
            (source_id, json.dumps(["sci-fi-favorites"])),
        ).lastrowid
    )

    save_saved_filter_presets(
        [
            {
                "id": "sci-fi-favs-view",
                "name": "Sci-Fi Favorites",
                "view": "saved",
                "filters": {
                    "q": "space",
                    "genre": "Science Fiction",
                    "tag": "sci-fi-favorites",
                    "sort": "score",
                },
            },
            {
                "id": "book-club-view",
                "name": "Book Club Picks",
                "view": "saved",
                "filters": {
                    "tag": "book-club",
                    "sort": "title",
                },
            },
        ],
        connection=con,
    )
    con.commit()
    return {"r1": r1, "r2": r2, "r3": r3, "c1": c1, "c2": c2, "c3": c3}


def test_get_tags_summary_counts_casing_and_profile_isolation(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "tags_summary.db"))
    monkeypatch.setattr(settings, "backup_dir", "")

    with TestClient(app) as client:
        headers = authenticated_headers()
        with connect() as con:
            con.execute("DELETE FROM reads")
            con.execute("DELETE FROM candidates")
            con.commit()

        empty = client.get("/api/tags", headers=headers)
        assert empty.status_code == 200
        assert empty.json() == {"tags": []}

        with connect() as con:
            _seed_library_with_tags(con)

        res = client.get("/api/tags", headers=headers)
        assert res.status_code == 200
        tags = res.json()["tags"]
        by_key = {entry["tag"].casefold(): entry for entry in tags}

        # "sci-fi" appeared twice as lowercase and once as "SCI-FI", so canonical is "sci-fi"
        assert by_key["sci-fi"] == {
            "tag": "sci-fi",
            "read_count": 2,
            "shortlist_count": 1,
            "total_count": 3,
            "preset_count": 0,
            "smart_list_count": 0,
        }
        # c3 is status='passed' so not counted in shortlist_count
        assert by_key["sci-fi-favorites"] == {
            "tag": "sci-fi-favorites",
            "read_count": 2,
            "shortlist_count": 1,
            "total_count": 3,
            "preset_count": 1,
            "smart_list_count": 0,
        }
        assert by_key["book-club"] == {
            "tag": "book-club",
            "read_count": 1,
            "shortlist_count": 1,
            "total_count": 2,
            "preset_count": 1,
            "smart_list_count": 0,
        }
        # Sort order: total_count desc, then preset_count desc, then alphabetical
        assert [entry["tag"] for entry in tags] == [
            "sci-fi-favorites",
            "sci-fi",
            "book-club",
        ]

        # Profile isolation: secondary account sees an empty tag summary
        other = profiles_module.create_account("other-reader", "TempCred-123456!")
        profiles_module.update_password(other["id"], "SecondReader-123456!")
        main_module._ensure_profile_database(other["profile_id"])
        other_session, _ = profiles_module.create_session(other["id"])
        other_res = client.get(
            "/api/tags",
            headers={"x-bookward-session": other_session},
        )
        assert other_res.status_code == 200
        assert other_res.json() == {"tags": []}


def test_rename_and_merge_tag_atomically_without_rescoring(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "tags_rename.db"))
    monkeypatch.setattr(settings, "backup_dir", "")

    cache_clear_calls: list[str] = []
    monkeypatch.setattr(
        main_module,
        "clear_llm_rerank_cache",
        lambda profile_id: cache_clear_calls.append(profile_id),
    )

    with TestClient(app) as client:
        headers = authenticated_headers()
        with connect() as con:
            ids = _seed_library_with_tags(con)

        # Validation failures
        assert (
            client.post(
                "/api/tags/rename",
                json={"from_tag": "   ", "to_tag": "sci-fi"},
                headers=headers,
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/api/tags/rename",
                json={"from_tag": "sci-fi", "to_tag": ""},
                headers=headers,
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/api/tags/rename",
                json={
                    "from_tag": "sci-fi",
                    "to_tag": "x" * (MAX_PERSONAL_TAG_LENGTH + 1),
                },
                headers=headers,
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/api/tags/rename",
                json={"from_tag": "sci-fi", "to_tag": "sci-fi"},
                headers=headers,
            ).status_code
            == 400
        )

        # Merge sci-fi-favorites into sci-fi (case-insensitive merge + dedupe on r2)
        merge_res = client.post(
            "/api/tags/rename",
            json={"from_tag": "  sci-fi-favorites ", "to_tag": "sci-fi"},
            headers=headers,
        )
        assert merge_res.status_code == 200
        payload = merge_res.json()
        assert payload["merged"] is True
        assert payload["from_tag"] == "sci-fi-favorites"
        assert payload["to_tag"] == "sci-fi"
        assert payload["updated_reads"] == 2  # r2 deduped, r3 replaced
        assert payload["updated_candidates"] == 3  # c1, c2 (SCI-FI->sci-fi), c3
        assert payload["updated_shortlist"] == 2  # c1, c2
        assert payload["updated_presets"] == 1

        with connect() as con:
            r2_tags = json.loads(
                con.execute("SELECT tags FROM reads WHERE id=?", (ids["r2"],)).fetchone()["tags"]
            )
            r3_tags = json.loads(
                con.execute("SELECT tags FROM reads WHERE id=?", (ids["r3"],)).fetchone()["tags"]
            )
            c1_tags = json.loads(
                con.execute("SELECT tags FROM candidates WHERE id=?", (ids["c1"],)).fetchone()["tags"]
            )
            c3_tags = json.loads(
                con.execute("SELECT tags FROM candidates WHERE id=?", (ids["c3"],)).fetchone()["tags"]
            )
            presets = saved_filter_presets_list(connection=con)
            job_count = int(con.execute("SELECT COUNT(*) FROM jobs").fetchone()[0])

        assert r2_tags == ["sci-fi"]
        assert r3_tags == ["sci-fi"]
        assert c1_tags == ["book-club", "sci-fi"]
        assert c3_tags == ["sci-fi"]
        preset_by_id = {p["id"]: p for p in presets}
        assert preset_by_id["sci-fi-favs-view"]["filters"]["tag"] == "sci-fi"
        assert preset_by_id["sci-fi-favs-view"]["filters"]["q"] == "space"
        assert job_count == 0
        assert cache_clear_calls == []

        # Plain rename (non-merge) of book-club -> reading-group
        rename_res = client.post(
            "/api/tags/rename",
            json={"from_tag": "book-club", "to_tag": "reading-group"},
            headers=headers,
        )
        assert rename_res.status_code == 200
        rename_payload = rename_res.json()
        assert rename_payload["merged"] is False
        assert rename_payload["updated_reads"] == 1
        assert rename_payload["updated_shortlist"] == 1
        assert rename_payload["updated_presets"] == 1


def test_rename_enforces_max_personal_tags_and_rolls_back_on_error(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "tags_rollback.db"))
    monkeypatch.setattr(settings, "backup_dir", "")

    with TestClient(app, raise_server_exceptions=False) as client:
        headers = authenticated_headers()
        with connect() as con:
            ids = _seed_library_with_tags(con)
            # Store 25 raw tags on r1 to verify MAX_PERSONAL_TAGS cap is enforced on rename
            overfull = [f"tag-{i}" for i in range(MAX_PERSONAL_TAGS + 5)]
            overfull[0] = "old-tag"
            con.execute(
                "UPDATE reads SET tags=? WHERE id=?",
                (json.dumps(overfull), ids["r1"]),
            )
            con.commit()

        res = client.post(
            "/api/tags/rename",
            json={"from_tag": "old-tag", "to_tag": "renamed-tag"},
            headers=headers,
        )
        assert res.status_code == 200
        with connect() as con:
            r1_tags = json.loads(
                con.execute("SELECT tags FROM reads WHERE id=?", (ids["r1"],)).fetchone()["tags"]
            )
        assert len(r1_tags) == MAX_PERSONAL_TAGS
        assert r1_tags[0] == "renamed-tag"

        # Simulate mid-transaction failure during preset save -> reads & candidates must roll back
        def _boom(*args, **kwargs):
            raise RuntimeError("Simulated preset write failure")

        monkeypatch.setattr(db_module, "save_saved_filter_presets", _boom)

        fail_res = client.post(
            "/api/tags/rename",
            json={"from_tag": "sci-fi-favorites", "to_tag": "space-opera"},
            headers=headers,
        )
        assert fail_res.status_code == 500

        with connect() as con:
            r3_tags = json.loads(
                con.execute("SELECT tags FROM reads WHERE id=?", (ids["r3"],)).fetchone()["tags"]
            )
            c1_tags = json.loads(
                con.execute("SELECT tags FROM candidates WHERE id=?", (ids["c1"],)).fetchone()["tags"]
            )
        assert "sci-fi-favorites" in r3_tags
        assert "sci-fi-favorites" in c1_tags


def test_delete_tag_removes_from_books_and_clears_presets_without_deleting_preset(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "tags_delete.db"))
    monkeypatch.setattr(settings, "backup_dir", "")

    cache_clear_calls: list[str] = []
    monkeypatch.setattr(
        main_module,
        "clear_llm_rerank_cache",
        lambda profile_id: cache_clear_calls.append(profile_id),
    )

    with TestClient(app) as client:
        headers = authenticated_headers()
        with connect() as con:
            ids = _seed_library_with_tags(con)

        # Validation failures
        assert (
            client.post("/api/tags/delete", json={"tag": "   "}, headers=headers).status_code
            == 400
        )
        assert (
            client.post(
                "/api/tags/delete",
                json={"tag": "x" * (MAX_PERSONAL_TAG_LENGTH + 1)},
                headers=headers,
            ).status_code
            == 400
        )

        del_res = client.post(
            "/api/tags/delete",
            json={"tag": "SCI-FI-FAVORITES"},
            headers=headers,
        )
        assert del_res.status_code == 200
        payload = del_res.json()
        assert payload["updated_reads"] == 2
        assert payload["updated_candidates"] == 2  # c1, c3
        assert payload["updated_shortlist"] == 1  # c1
        assert payload["updated_presets"] == 1
        remaining_keys = {entry["tag"].casefold() for entry in payload["tags"]}
        assert "sci-fi-favorites" not in remaining_keys

        with connect() as con:
            r2_tags = json.loads(
                con.execute("SELECT tags FROM reads WHERE id=?", (ids["r2"],)).fetchone()["tags"]
            )
            r3_tags = json.loads(
                con.execute("SELECT tags FROM reads WHERE id=?", (ids["r3"],)).fetchone()["tags"]
            )
            c1_tags = json.loads(
                con.execute("SELECT tags FROM candidates WHERE id=?", (ids["c1"],)).fetchone()["tags"]
            )
            presets = saved_filter_presets_list(connection=con)
            job_count = int(con.execute("SELECT COUNT(*) FROM jobs").fetchone()[0])

        assert r2_tags == ["sci-fi"]
        assert r3_tags == []
        assert c1_tags == ["book-club"]
        preset_by_id = {p["id"]: p for p in presets}
        # Preset still exists, with tag cleared and other filters preserved
        assert "sci-fi-favs-view" in preset_by_id
        assert preset_by_id["sci-fi-favs-view"]["filters"]["tag"] == ""
        assert preset_by_id["sci-fi-favs-view"]["filters"]["q"] == "space"
        assert preset_by_id["book-club-view"]["filters"]["tag"] == "book-club"
        assert job_count == 0
        assert cache_clear_calls == []


def test_multi_tag_and_exclude_tag_presets_summary_rename_and_delete(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "tags_multi_presets.db"))
    monkeypatch.setattr(settings, "backup_dir", "")

    with TestClient(app) as client:
        headers = authenticated_headers()
        with connect() as con:
            con.execute("DELETE FROM reads")
            con.execute("DELETE FROM candidates")
            save_saved_filter_presets(
                [
                    {
                        "id": "wwii-france",
                        "name": "WWII France",
                        "view": "saved",
                        "filters": {
                            "tags": ["france", "wwii"],
                            "exclude_tags": ["fiction", "memoir"],
                            "sort": "score",
                        },
                    },
                    {
                        "id": "no-fiction",
                        "name": "No Fiction",
                        "view": "saved",
                        "filters": {
                            "tags": ["history"],
                            "exclude_tags": ["fiction"],
                            "sort": "score",
                        },
                    },
                ],
                connection=con,
            )
            con.commit()

        summary = client.get("/api/tags", headers=headers)
        assert summary.status_code == 200
        by_key = {entry["tag"].casefold(): entry for entry in summary.json()["tags"]}
        assert by_key["france"]["preset_count"] == 1
        assert by_key["wwii"]["preset_count"] == 1
        assert by_key["fiction"]["preset_count"] == 2
        assert by_key["memoir"]["preset_count"] == 1
        assert by_key["history"]["preset_count"] == 1

        # Rename an excluded tag ("fiction" -> "novels") updates both presets
        rename_excl = client.post(
            "/api/tags/rename",
            json={"from_tag": "fiction", "to_tag": "novels"},
            headers=headers,
        )
        assert rename_excl.status_code == 200
        assert rename_excl.json()["updated_presets"] == 2
        by_id = {p["id"]: p for p in rename_excl.json()["saved_filter_presets"]}
        assert by_id["wwii-france"]["filters"]["exclude_tags"] == ["novels", "memoir"]
        assert by_id["no-fiction"]["filters"]["exclude_tags"] == ["novels"]

        # Merging an excluded tag ("memoir") into an included tag ("france") drops the conflict from exclude_tags
        merge_conflict = client.post(
            "/api/tags/rename",
            json={"from_tag": "memoir", "to_tag": "france"},
            headers=headers,
        )
        assert merge_conflict.status_code == 200
        assert merge_conflict.json()["updated_presets"] == 1
        by_id = {p["id"]: p for p in merge_conflict.json()["saved_filter_presets"]}
        assert by_id["wwii-france"]["filters"]["tags"] == ["france", "wwii"]
        assert by_id["wwii-france"]["filters"]["exclude_tags"] == ["novels"]

        # Delete an included tag ("france") updates tags and shifts legacy tag mirror to "wwii"
        del_inc = client.post(
            "/api/tags/delete",
            json={"tag": "france"},
            headers=headers,
        )
        assert del_inc.status_code == 200
        assert del_inc.json()["updated_presets"] == 1
        by_id = {p["id"]: p for p in del_inc.json()["saved_filter_presets"]}
        assert by_id["wwii-france"]["filters"]["tags"] == ["wwii"]
        assert by_id["wwii-france"]["filters"]["tag"] == "wwii"
        assert by_id["wwii-france"]["filters"]["exclude_tags"] == ["novels"]

        # Delete an excluded tag ("novels") removes it from exclude_tags in both presets
        del_excl = client.post(
            "/api/tags/delete",
            json={"tag": "novels"},
            headers=headers,
        )
        assert del_excl.status_code == 200
        assert del_excl.json()["updated_presets"] == 2
        by_id = {p["id"]: p for p in del_excl.json()["saved_filter_presets"]}
        assert by_id["wwii-france"]["filters"]["exclude_tags"] == []
        assert by_id["no-fiction"]["filters"]["exclude_tags"] == []
        remaining_by_key = {
            entry["tag"].casefold(): entry for entry in del_excl.json()["tags"]
        }
        assert "novels" not in remaining_by_key
        assert remaining_by_key["wwii"]["preset_count"] == 1
        assert remaining_by_key["history"]["preset_count"] == 1


def test_smart_list_tags_summary_rename_merge_delete_and_evaluation(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "tags_smart_lists.db"))
    monkeypatch.setattr(settings, "backup_dir", "")

    with TestClient(app) as client:
        headers = authenticated_headers()
        with connect() as con:
            con.execute("DELETE FROM reads")
            con.execute("DELETE FROM candidates")
            con.execute("DELETE FROM custom_lists")
            source_id = int(con.execute("SELECT id FROM sources LIMIT 1").fetchone()["id"])

            con.execute(
                "INSERT INTO reads(title,author,source,rating,tags) VALUES('Dune','Frank Herbert','manual',5.0,?)",
                (json.dumps(["book club"]),),
            )
            con.execute(
                "INSERT INTO candidates(title,author,description,source_url,source_id,status,normalized_key,tags) "
                "VALUES('Piranesi','Susanna Clarke','House','https://example.test/piranesi',?,'saved','piranesi::susanna clarke',?)",
                (source_id, json.dumps(["fantasy"])),
            )

            include_list = create_custom_list_in_connection(
                con,
                "Book Club Reads",
                list_kind="smart",
                rules={
                    "scope": "all",
                    "include_tags": ["book club"],
                    "exclude_tags": [],
                    "sort": "title",
                },
            )
            exclude_list = create_custom_list_in_connection(
                con,
                "Non-Club Picks",
                list_kind="smart",
                rules={
                    "scope": "all",
                    "include_tags": [],
                    "exclude_tags": ["book club"],
                    "sort": "title",
                },
            )
            conflict_list = create_custom_list_in_connection(
                con,
                "WWII France Smart",
                list_kind="smart",
                rules={
                    "scope": "history",
                    "include_tags": ["france", "wwii"],
                    "exclude_tags": ["fiction", "memoir"],
                    "min_rating": 4.0,
                    "sort": "rating_high",
                },
            )
            dup_tag_list = create_custom_list_in_connection(
                con,
                "Duplicate Tag Smart",
                list_kind="smart",
                rules={
                    "scope": "all",
                    "include_tags": ["solo-smart"],
                    "exclude_tags": ["SOLO-SMART"],
                    "sort": "recent",
                },
            )
            untouched_smart = create_custom_list_in_connection(
                con,
                "Owned Only",
                list_kind="smart",
                rules={
                    "scope": "all",
                    "owned": True,
                    "sort": "recent",
                },
            )
            manual_list = create_custom_list_in_connection(
                con,
                "Manual Shelf",
                list_kind="manual",
            )
            con.execute("UPDATE custom_lists SET updated_at='2020-01-01 00:00:00'")
            con.commit()

        # Verify initial smart list evaluation
        with connect() as con:
            assert get_custom_list_detail_in_connection(con, include_list["id"])["item_count"] == 1
            assert get_custom_list_detail_in_connection(con, exclude_list["id"])["item_count"] == 1

        # Verify summary counts include smart_list_count (each smart list counted at most once per tag)
        summary_res = client.get("/api/tags", headers=headers)
        assert summary_res.status_code == 200
        by_key = {entry["tag"].casefold(): entry for entry in summary_res.json()["tags"]}
        assert by_key["book club"] == {
            "tag": "book club",
            "read_count": 1,
            "shortlist_count": 0,
            "total_count": 1,
            "preset_count": 0,
            "smart_list_count": 2,
        }
        assert by_key["solo-smart"] == {
            "tag": "solo-smart",
            "read_count": 0,
            "shortlist_count": 0,
            "total_count": 0,
            "preset_count": 0,
            "smart_list_count": 1,
        }
        assert by_key["france"]["smart_list_count"] == 1
        assert by_key["memoir"]["smart_list_count"] == 1

        # Rename "book club" -> "book-club": updates both smart lists and preserves evaluation
        rename_res = client.post(
            "/api/tags/rename",
            json={"from_tag": "book club", "to_tag": "book-club"},
            headers=headers,
        )
        assert rename_res.status_code == 200
        rename_payload = rename_res.json()
        assert rename_payload["merged"] is False
        assert rename_payload["updated_reads"] == 1
        assert rename_payload["updated_smart_lists"] == 2
        renamed_by_key = {
            entry["tag"].casefold(): entry for entry in rename_payload["tags"]
        }
        assert "book club" not in renamed_by_key
        assert renamed_by_key["book-club"]["smart_list_count"] == 2

        with connect() as con:
            inc_detail = get_custom_list_detail_in_connection(con, include_list["id"])
            exc_detail = get_custom_list_detail_in_connection(con, exclude_list["id"])
            untouched_row = con.execute(
                "SELECT updated_at FROM custom_lists WHERE id=?",
                (untouched_smart["id"],),
            ).fetchone()
            manual_row = con.execute(
                "SELECT updated_at, rules_json FROM custom_lists WHERE id=?",
                (manual_list["id"],),
            ).fetchone()

        assert inc_detail["rules"]["include_tags"] == ["book-club"]
        assert inc_detail["item_count"] == 1
        assert inc_detail["items"][0]["title"] == "Dune"
        assert inc_detail["updated_at"] != "2020-01-01 00:00:00"

        assert exc_detail["rules"]["exclude_tags"] == ["book-club"]
        assert exc_detail["item_count"] == 1
        assert exc_detail["items"][0]["title"] == "Piranesi"
        assert exc_detail["updated_at"] != "2020-01-01 00:00:00"

        assert untouched_row["updated_at"] == "2020-01-01 00:00:00"
        assert manual_row["updated_at"] == "2020-01-01 00:00:00"
        assert manual_row["rules_json"] is None

        # Merge excluded tag "memoir" into included tag "france": drops conflict from exclude_tags
        merge_excl_into_inc = client.post(
            "/api/tags/rename",
            json={"from_tag": "memoir", "to_tag": "france"},
            headers=headers,
        )
        assert merge_excl_into_inc.status_code == 200
        assert merge_excl_into_inc.json()["merged"] is True
        assert merge_excl_into_inc.json()["updated_smart_lists"] == 1
        with connect() as con:
            conflict_detail = get_custom_list_detail_in_connection(con, conflict_list["id"])
        assert conflict_detail["rules"]["include_tags"] == ["france", "wwii"]
        assert conflict_detail["rules"]["exclude_tags"] == ["fiction"]
        assert conflict_detail["rules"]["min_rating"] == 4.0
        assert conflict_detail["rules"]["scope"] == "history"
        assert conflict_detail["rules"]["sort"] == "rating_high"

        # Merge included tag "wwii" into excluded tag "fiction": "fiction" moves to include_tags and drops from exclude_tags
        merge_inc_into_excl = client.post(
            "/api/tags/rename",
            json={"from_tag": "WWII", "to_tag": "fiction"},
            headers=headers,
        )
        assert merge_inc_into_excl.status_code == 200
        assert merge_inc_into_excl.json()["merged"] is True
        assert merge_inc_into_excl.json()["updated_smart_lists"] == 1
        with connect() as con:
            conflict_detail = get_custom_list_detail_in_connection(con, conflict_list["id"])
        assert conflict_detail["rules"]["include_tags"] == ["france", "fiction"]
        assert conflict_detail["rules"]["exclude_tags"] == []

        # Delete "book-club": keeps both smart lists intact with empty tag lists and updates evaluation
        delete_res = client.post(
            "/api/tags/delete",
            json={"tag": "BOOK-CLUB"},
            headers=headers,
        )
        assert delete_res.status_code == 200
        delete_payload = delete_res.json()
        assert delete_payload["updated_reads"] == 1
        assert delete_payload["updated_smart_lists"] == 2
        remaining_keys = {
            entry["tag"].casefold() for entry in delete_payload["tags"]
        }
        assert "book-club" not in remaining_keys

        with connect() as con:
            inc_after_del = get_custom_list_detail_in_connection(con, include_list["id"])
            exc_after_del = get_custom_list_detail_in_connection(con, exclude_list["id"])
            dup_after_del = get_custom_list_detail_in_connection(con, dup_tag_list["id"])

        assert inc_after_del["rules"]["include_tags"] == []
        assert inc_after_del["rules"]["sort"] == "title"
        assert inc_after_del["item_count"] == 2
        assert exc_after_del["rules"]["exclude_tags"] == []
        assert exc_after_del["item_count"] == 2
        assert dup_after_del["rules"]["include_tags"] == ["solo-smart"]


def test_smart_list_tag_mutation_rolls_back_on_error_and_handles_missing_table(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "tags_smart_rollback.db"))
    monkeypatch.setattr(settings, "backup_dir", "")

    with TestClient(app, raise_server_exceptions=False) as client:
        headers = authenticated_headers()
        with connect() as con:
            ids = _seed_library_with_tags(con)
            create_custom_list_in_connection(
                con,
                "Sci-Fi Smart",
                list_kind="smart",
                rules={"scope": "all", "include_tags": ["sci-fi-favorites"]},
            )
            con.commit()

        def _boom(*args, **kwargs):
            raise RuntimeError("Simulated smart list update failure")

        # Rollback on rename failure
        monkeypatch.setattr(
            db_module,
            "rename_personal_tag_in_smart_lists_in_connection",
            _boom,
        )
        rename_fail = client.post(
            "/api/tags/rename",
            json={"from_tag": "sci-fi-favorites", "to_tag": "space-opera"},
            headers=headers,
        )
        assert rename_fail.status_code == 500
        with connect() as con:
            r3_tags = json.loads(
                con.execute("SELECT tags FROM reads WHERE id=?", (ids["r3"],)).fetchone()["tags"]
            )
            presets = saved_filter_presets_list(connection=con)
        assert r3_tags == ["sci-fi-favorites"]
        preset_by_id = {p["id"]: p for p in presets}
        assert preset_by_id["sci-fi-favs-view"]["filters"]["tag"] == "sci-fi-favorites"

        # Rollback on delete failure
        monkeypatch.setattr(
            db_module,
            "delete_personal_tag_in_smart_lists_in_connection",
            _boom,
        )
        delete_fail = client.post(
            "/api/tags/delete",
            json={"tag": "sci-fi-favorites"},
            headers=headers,
        )
        assert delete_fail.status_code == 500
        with connect() as con:
            r3_tags = json.loads(
                con.execute("SELECT tags FROM reads WHERE id=?", (ids["r3"],)).fetchone()["tags"]
            )
            presets = saved_filter_presets_list(connection=con)
        assert r3_tags == ["sci-fi-favorites"]
        preset_by_id = {p["id"]: p for p in presets}
        assert preset_by_id["sci-fi-favs-view"]["filters"]["tag"] == "sci-fi-favorites"

    # Missing custom_lists table is skipped safely
    monkeypatch.undo()
    monkeypatch.setattr(settings, "db", str(tmp_path / "tags_no_custom_lists.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    db_module.initialize(seed_demo=False)
    with connect() as con:
        con.execute("DROP TABLE IF EXISTS custom_list_items")
        con.execute("DROP TABLE IF EXISTS custom_lists")
        con.execute(
            "INSERT INTO reads(title,author,source,tags) VALUES('Dune','Frank Herbert','manual',?)",
            (json.dumps(["book club"]),),
        )
        con.commit()

        summary = summarize_personal_tags(connection=con)
        assert summary == [
            {
                "tag": "book club",
                "read_count": 1,
                "shortlist_count": 0,
                "total_count": 1,
                "preset_count": 0,
                "smart_list_count": 0,
            }
        ]
        renamed = rename_personal_tag("book club", "book-club", connection=con)
        assert renamed["updated_reads"] == 1
        assert renamed["updated_smart_lists"] == 0
        deleted = delete_personal_tag("book-club", connection=con)
        assert deleted["updated_reads"] == 1
        assert deleted["updated_smart_lists"] == 0
