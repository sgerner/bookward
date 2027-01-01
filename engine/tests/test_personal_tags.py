from pathlib import Path

from fastapi.testclient import TestClient

from afterword_engine import database as db_module
from afterword_engine import main as main_module
from afterword_engine.config import settings
from afterword_engine.database import (
    MIGRATIONS,
    PERSONAL_TAGS_MIGRATION_VERSION,
    connect,
    initialize,
)
from afterword_engine.main import MAX_PERSONAL_TAG_LENGTH, MAX_PERSONAL_TAGS, app
from tests.auth_helpers import authenticated_headers


def test_migration_53_adds_tags_column_to_candidates_and_reads(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "upgrade53.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    full_migrations = list(MIGRATIONS)
    monkeypatch.setattr(
        db_module,
        "MIGRATIONS",
        [entry for entry in full_migrations if entry[0] < PERSONAL_TAGS_MIGRATION_VERSION],
    )
    initialize(seed_demo=False)

    with connect() as con:
        cand_cols_before = {
            str(col[1])
            for col in con.execute("PRAGMA table_info(candidates)").fetchall()
        }
        read_cols_before = {
            str(col[1])
            for col in con.execute("PRAGMA table_info(reads)").fetchall()
        }
        assert "tags" not in cand_cols_before
        assert "tags" not in read_cols_before
        con.execute(
            "INSERT INTO candidates(title,author,description,source_url,status,normalized_key) "
            "VALUES('Piranesi','Susanna Clarke','Labyrinth house','https://example.test/piranesi','saved','piranesi::susanna clarke')"
        )
        con.execute(
            "INSERT INTO reads(title,author,source) VALUES('Dune','Frank Herbert','manual')"
        )
        con.commit()

    monkeypatch.setattr(db_module, "MIGRATIONS", full_migrations)
    initialize(seed_demo=False)
    initialize(seed_demo=False)

    with connect() as con:
        cand_cols_after = {
            str(col[1])
            for col in con.execute("PRAGMA table_info(candidates)").fetchall()
        }
        read_cols_after = {
            str(col[1])
            for col in con.execute("PRAGMA table_info(reads)").fetchall()
        }
        cand_row = con.execute(
            "SELECT tags FROM candidates WHERE title='Piranesi'"
        ).fetchone()
        read_row = con.execute(
            "SELECT tags FROM reads WHERE title='Dune'"
        ).fetchone()
    assert "tags" in cand_cols_after
    assert "tags" in read_cols_after
    assert cand_row is not None and cand_row["tags"] == "[]"
    assert read_row is not None and read_row["tags"] == "[]"


def test_put_candidate_tags_validation_persistence_and_no_rescore(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "candidate_tags.db"))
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
            con.execute("DELETE FROM jobs")
            con.execute("DELETE FROM reads")
            source_id = int(con.execute("SELECT id FROM sources LIMIT 1").fetchone()["id"])
            cursor = con.execute(
                "INSERT INTO candidates(title,author,description,source_url,source_id,status,normalized_key) "
                "VALUES('Piranesi','Susanna Clarke','Labyrinth house','https://example.test/1',?,'saved','piranesi::susanna clarke')",
                (source_id,),
            )
            candidate_id = int(cursor.lastrowid)
            con.commit()

        assert (
            client.put(
                "/api/recommendations/999999/tags",
                json={"tags": ["book-club"]},
                headers=headers,
            ).status_code
            == 404
        )
        assert (
            client.put(
                "/api/recommendations/0/tags",
                json={"tags": ["book-club"]},
                headers=headers,
            ).status_code
            == 404
        )
        assert (
            client.put(
                f"/api/recommendations/{candidate_id}/tags",
                json={},
                headers=headers,
            ).status_code
            == 400
        )
        for bad_value in (None, "book-club", 123, {"tags": "a"}, [123], [True]):
            resp = client.put(
                f"/api/recommendations/{candidate_id}/tags",
                json={"tags": bad_value},
                headers=headers,
            )
            assert resp.status_code == 400

        # Exceeds max tag length
        too_long = "a" * (MAX_PERSONAL_TAG_LENGTH + 1)
        assert (
            client.put(
                f"/api/recommendations/{candidate_id}/tags",
                json={"tags": [too_long]},
                headers=headers,
            ).status_code
            == 400
        )

        # Exceeds max tag count
        too_many = [f"tag-{i}" for i in range(MAX_PERSONAL_TAGS + 1)]
        assert (
            client.put(
                f"/api/recommendations/{candidate_id}/tags",
                json={"tags": too_many},
                headers=headers,
            ).status_code
            == 400
        )

        # Normalizes whitespace, removes blanks, dedupes case-insensitively
        resp = client.put(
            f"/api/recommendations/{candidate_id}/tags",
            json={
                "tags": [
                    "  book-club  ",
                    "library   hold",
                    "BOOK-CLUB",
                    "   ",
                    "owned",
                ]
            },
            headers=headers,
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body == {
            "id": candidate_id,
            "tags": ["book-club", "library hold", "owned"],
            "status": "saved",
            "job_id": None,
        }

        # Verify GET /api/recommendations exposes tags
        list_resp = client.get(
            "/api/recommendations?status=saved",
            headers=headers,
        )
        assert list_resp.status_code == 200
        saved_items = list_resp.json()
        matching = [item for item in saved_items if item["id"] == candidate_id]
        assert len(matching) == 1
        assert matching[0]["tags"] == ["book-club", "library hold", "owned"]

        # Verify clearing tags
        clear_resp = client.put(
            f"/api/recommendations/{candidate_id}/tags",
            json={"tags": []},
            headers=headers,
        )
        assert clear_resp.status_code == 200
        assert clear_resp.json()["tags"] == []
        assert clear_resp.json()["job_id"] is None

        with connect() as con:
            job_count = con.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
        assert job_count == 0
        assert cache_clear_calls == []


def test_put_reading_history_tags_without_rescore_and_mark_read_copies_tags(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "read_tags.db"))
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
            con.execute("DELETE FROM jobs")
            c1 = int(
                con.execute(
                    "INSERT INTO candidates(title,author,description,source_url,status,normalized_key,tags) "
                    "VALUES('The Shadow of the Wind','Carlos Ruiz Zafon','Barcelona books','https://example.test/shadow','saved','the shadow of the wind::carlos ruiz zafon','[\"book-club\",\"owned\"]')"
                ).lastrowid
            )
            c2 = int(
                con.execute(
                    "INSERT INTO candidates(title,author,description,source_url,status,normalized_key,tags) "
                    "VALUES('Pachinko','Min Jin Lee','Family saga','https://example.test/pachinko','saved','pachinko::min jin lee','[\"book-club\",\"library-hold\"]')"
                ).lastrowid
            )
            r_existing = int(
                con.execute(
                    "INSERT INTO reads(title,author,source,tags) "
                    "VALUES('Pachinko','Min Jin Lee','manual','[\"favorites\",\"BOOK-CLUB\"]')"
                ).lastrowid
            )
            con.commit()

        # Marking a new candidate as read copies candidate tags to the new read row
        mark_resp = client.post(
            f"/api/recommendations/{c1}/read",
            json={"rating": 5},
            headers=headers,
        )
        assert mark_resp.status_code == 200
        mark_body = mark_resp.json()
        assert mark_body["tags"] == ["book-club", "owned"]
        new_read_id = mark_body["read_id"]

        # Marking a candidate matching an existing read merges tags case-insensitively
        mark_existing_resp = client.post(
            f"/api/recommendations/{c2}/read",
            json={},
            headers=headers,
        )
        assert mark_existing_resp.status_code == 200
        assert mark_existing_resp.json()["read_id"] == r_existing
        assert mark_existing_resp.json()["tags"] == [
            "favorites",
            "BOOK-CLUB",
            "library-hold",
        ]

        # Clear jobs & cache calls from mark-read before testing tag-only PUT
        with connect() as con:
            con.execute("DELETE FROM jobs")
            con.commit()
        cache_clear_calls.clear()

        # PUT /api/reading-history/{read_id} with only tags does not trigger scoring
        put_resp = client.put(
            f"/api/reading-history/{new_read_id}",
            json={"tags": ["  Summer   Reads ", "book-club", "SUMMER READS"]},
            headers=headers,
        )
        assert put_resp.status_code == 200
        put_body = put_resp.json()
        assert put_body["tags"] == ["Summer Reads", "book-club"]
        assert put_body["job_id"] is None

        # Updating only review preserves tags
        review_resp = client.put(
            f"/api/reading-history/{new_read_id}",
            json={"review": "Unforgettable atmosphere."},
            headers=headers,
        )
        assert review_resp.status_code == 200
        assert review_resp.json()["tags"] == ["Summer Reads", "book-club"]
        assert review_resp.json()["job_id"] is None

        with connect() as con:
            job_count = con.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
        assert job_count == 0
        assert cache_clear_calls == []

        # GET /api/reading-history includes tags
        history_resp = client.get("/api/reading-history", headers=headers)
        assert history_resp.status_code == 200
        by_id = {item["id"]: item for item in history_resp.json()}
        assert by_id[new_read_id]["tags"] == ["Summer Reads", "book-club"]
        assert by_id[r_existing]["tags"] == ["favorites", "BOOK-CLUB", "library-hold"]


def test_delete_reading_history_restores_tags_to_shortlist_and_discover(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "read_reversal_tags.db"))
    monkeypatch.setattr(settings, "backup_dir", "")

    with TestClient(app) as client:
        headers = authenticated_headers()
        with connect() as con:
            con.execute("DELETE FROM reads")
            con.execute("DELETE FROM candidates")
            source_id = int(con.execute("SELECT id FROM sources LIMIT 1").fetchone()["id"])

            # 1. Saved candidate -> mark read -> edit tags (add & remove) -> restore to shortlist (saved)
            c_saved = int(
                con.execute(
                    "INSERT INTO candidates(title,author,description,source_url,source_id,status,normalized_key,tags) "
                    "VALUES('Piranesi','Susanna Clarke','Labyrinth house','https://example.test/piranesi',?,'saved','piranesi::susanna clarke','[\"old-tag\",\"keep\"]')",
                    (source_id,),
                ).lastrowid
            )
            con.execute(
                "INSERT OR REPLACE INTO candidate_quality(candidate_id,quality_status,quality_score,flags_json) "
                "VALUES(?,'accepted',0.9,'[]')",
                (c_saved,),
            )

            # 2. Imported candidate -> mark read -> remove all tags -> restore to shortlist (imported)
            c_imported = int(
                con.execute(
                    "INSERT INTO candidates(title,author,description,source_url,source_id,status,normalized_key,tags) "
                    "VALUES('The Dispossessed','Ursula K. Le Guin','Anarchist moon','https://example.test/dispossessed',?,'imported','the dispossessed::ursula k. le guin','[\"to-remove\"]')",
                    (source_id,),
                ).lastrowid
            )
            con.execute(
                "INSERT OR REPLACE INTO candidate_quality(candidate_id,quality_status,quality_score,flags_json) "
                "VALUES(?,'accepted',0.92,'[]')",
                (c_imported,),
            )
            con.execute(
                "INSERT INTO librarr_imports(candidate_id,idempotency_key,status) VALUES(?,'test-import-key','complete')",
                (c_imported,),
            )

            # 3. Recommended candidate -> mark read -> edit tags -> restore to discover (recommended)
            c_recommended = int(
                con.execute(
                    "INSERT INTO candidates(title,author,description,source_url,source_id,status,score,normalized_key,tags) "
                    "VALUES('Solaris','Stanislaw Lem','Ocean planet','https://example.test/solaris',?,'recommended',85,'solaris::stanislaw lem','[\"initial\"]')",
                    (source_id,),
                ).lastrowid
            )
            con.execute(
                "INSERT OR REPLACE INTO candidate_quality(candidate_id,quality_status,quality_score,flags_json) "
                "VALUES(?,'accepted',0.88,'[]')",
                (c_recommended,),
            )

            # 4. Unscored candidate -> mark read -> edit tags -> restore to discover (new)
            c_new = int(
                con.execute(
                    "INSERT INTO candidates(title,author,description,source_url,source_id,status,score,normalized_key,tags) "
                    "VALUES('Invisible Cities','Italo Calvino','Imagined cities','https://example.test/cities',?,'new',0,'invisible cities::italo calvino','[\"stale\"]')",
                    (source_id,),
                ).lastrowid
            )
            con.execute(
                "INSERT OR REPLACE INTO candidate_quality(candidate_id,quality_status,quality_score,flags_json) "
                "VALUES(?,'accepted',0.84,'[]')",
                (c_new,),
            )

            # 5. Already-shortlisted candidate (status='saved', no 'read' candidate) + read row with tags
            c_already_shortlisted = int(
                con.execute(
                    "INSERT INTO candidates(title,author,description,source_url,source_id,status,normalized_key,tags) "
                    "VALUES('A Wizard of Earthsea','Ursula K. Le Guin','Archipelago magic','https://example.test/earthsea',?,'saved','a wizard of earthsea::ursula k. le guin','[\"owned\",\"Shortlist-Keep\"]')",
                    (source_id,),
                ).lastrowid
            )
            con.execute(
                "INSERT OR REPLACE INTO candidate_quality(candidate_id,quality_status,quality_score,flags_json) "
                "VALUES(?,'accepted',0.91,'[]')",
                (c_already_shortlisted,),
            )
            r_already_shortlisted = int(
                con.execute(
                    "INSERT INTO reads(title,author,source,tags) "
                    "VALUES('A Wizard of Earthsea','Ursula K. Le Guin','manual','[\"OWNED\",\"favorites\",\"  reread  \"]')"
                ).lastrowid
            )
            con.commit()

        # Mark 1-4 as read
        r_saved = client.post(
            f"/api/recommendations/{c_saved}/read", json={"rating": 5}, headers=headers
        ).json()["read_id"]
        r_imported = client.post(
            f"/api/recommendations/{c_imported}/read", json={"rating": 4}, headers=headers
        ).json()["read_id"]
        r_recommended = client.post(
            f"/api/recommendations/{c_recommended}/read", json={"rating": 5}, headers=headers
        ).json()["read_id"]
        r_new = client.post(
            f"/api/recommendations/{c_new}/read", json={"rating": 4}, headers=headers
        ).json()["read_id"]

        # Edit tags while marked Read (additions, removals, normalization)
        assert (
            client.put(
                f"/api/reading-history/{r_saved}",
                json={"tags": ["keep", "  re-read  ", "favorites"]},
                headers=headers,
            ).status_code
            == 200
        )
        assert (
            client.put(
                f"/api/reading-history/{r_imported}",
                json={"tags": []},
                headers=headers,
            ).status_code
            == 200
        )
        assert (
            client.put(
                f"/api/reading-history/{r_recommended}",
                json={"tags": ["sci-fi-classics", "book-club"]},
                headers=headers,
            ).status_code
            == 200
        )
        assert (
            client.put(
                f"/api/reading-history/{r_new}",
                json={"tags": ["literary", "short"]},
                headers=headers,
            ).status_code
            == 200
        )

        # Delete reads and restore to target statuses
        del_saved = client.delete(
            f"/api/reading-history/{r_saved}?target_status=shortlist", headers=headers
        )
        assert del_saved.status_code == 200
        assert {"id": c_saved, "status": "saved"} in del_saved.json()["restored_candidates"]

        del_imported = client.delete(
            f"/api/reading-history/{r_imported}?target_status=shortlist", headers=headers
        )
        assert del_imported.status_code == 200
        assert {"id": c_imported, "status": "imported"} in del_imported.json()["restored_candidates"]

        del_recommended = client.delete(
            f"/api/reading-history/{r_recommended}?target_status=discover", headers=headers
        )
        assert del_recommended.status_code == 200
        assert {"id": c_recommended, "status": "recommended"} in del_recommended.json()["restored_candidates"]

        del_new = client.delete(
            f"/api/reading-history/{r_new}?target_status=discover", headers=headers
        )
        assert del_new.status_code == 200
        assert {"id": c_new, "status": "new"} in del_new.json()["restored_candidates"]

        del_already = client.delete(
            f"/api/reading-history/{r_already_shortlisted}?target_status=shortlist",
            headers=headers,
        )
        assert del_already.status_code == 200
        assert {"id": c_already_shortlisted, "status": "saved"} in del_already.json()["restored_candidates"]

        with connect() as con:
            rows = {
                int(row["id"]): (str(row["status"]), str(row["tags"]))
                for row in con.execute(
                    "SELECT id, status, tags FROM candidates WHERE id IN (?,?,?,?,?)",
                    (c_saved, c_imported, c_recommended, c_new, c_already_shortlisted),
                ).fetchall()
            }

        assert rows[c_saved] == ("saved", '["keep", "re-read", "favorites"]')
        assert rows[c_imported] == ("imported", "[]")
        assert rows[c_recommended] == ("recommended", '["sci-fi-classics", "book-club"]')
        assert rows[c_new] == ("new", '["literary", "short"]')
        assert rows[c_already_shortlisted] == (
            "saved",
            '["owned", "Shortlist-Keep", "favorites", "reread"]',
        )


def test_existing_read_reconciler_reconcile_shortlist_merges_exact_and_alias_tags(
    tmp_path: Path, monkeypatch
):
    import json

    from afterword_engine.database import transaction
    from afterword_engine.ingestion import ExistingReadReconciler

    monkeypatch.setattr(settings, "db", str(tmp_path / "reconciler_shortlist_tags.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    initialize(seed_demo=False)

    with transaction() as con:
        existing_read_id = int(
            con.execute(
                "INSERT INTO reads(title, author, rating, read_at, isbn, source, tags) "
                "VALUES(?, ?, ?, ?, ?, ?, ?)",
                (
                    "The Left Hand of Darkness",
                    "Ursula K. Le Guin",
                    5.0,
                    "2024-01-10",
                    "9780441478125",
                    "manual",
                    json.dumps(["favorites", "Book Club"]),
                ),
            ).lastrowid
        )
        # Exact match shortlist candidate for a newly inserted read
        c_exact = int(
            con.execute(
                "INSERT INTO candidates(title, author, description, source_url, status, normalized_key, tags) "
                "VALUES(?, ?, ?, ?, ?, ?, ?)",
                (
                    "Piranesi",
                    "Susanna Clarke",
                    "House of halls",
                    "https://example.test/piranesi",
                    "saved",
                    "piranesi::susanna clarke",
                    json.dumps(["shortlist-gem", "OWNED"]),
                ),
            ).lastrowid
        )
        # Alias-matched shortlist candidate matching via the incoming alias title/ISBN
        c_alias = int(
            con.execute(
                "INSERT INTO candidates(title, author, description, source_url, isbn13, status, normalized_key, tags) "
                "VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    "The Left Hand of Darkness: 50th Anniversary Edition",
                    "Ursula K. Le Guin",
                    "Anniversary edition",
                    "https://example.test/lhod-50",
                    "9780441478125",
                    "imported",
                    "the left hand of darkness 50th anniversary edition::ursula k. le guin",
                    json.dumps(["book club", "winter-read", "signed"]),
                ),
            ).lastrowid
        )

        reconciler = ExistingReadReconciler(con)
        reconciler.upsert_import_batch(
            [
                (
                    "Piranesi",
                    "Susanna Clarke",
                    "",
                    5.0,
                    "2025-02-01",
                    "9781635575637",
                    "goodreads_rss",
                    False,
                    "",
                    "",
                    None,
                    ["owned", "rss-tag"],
                ),
                (
                    "The Left Hand of Darkness: 50th Anniversary Edition",
                    "Ursula K. Le Guin",
                    "",
                    5.0,
                    "2025-02-02",
                    "9780441478125",
                    "goodreads_rss",
                    False,
                    "",
                    "",
                    None,
                    [],
                ),
            ]
        )
        transitioned = reconciler.reconcile_shortlist()
        assert set(transitioned) == {c_exact, c_alias}

        piranesi_read = con.execute(
            "SELECT tags FROM reads WHERE title='Piranesi'"
        ).fetchone()
        lhod_read = con.execute(
            "SELECT tags FROM reads WHERE id=?", (existing_read_id,)
        ).fetchone()
        assert piranesi_read is not None
        assert lhod_read is not None
        assert json.loads(piranesi_read["tags"]) == [
            "owned",
            "rss-tag",
            "shortlist-gem",
        ]
        assert json.loads(lhod_read["tags"]) == [
            "favorites",
            "Book Club",
            "winter-read",
            "signed",
        ]


def test_mark_recommendation_read_merges_sibling_shortlist_tags_without_touching_unrelated_read(
    tmp_path: Path, monkeypatch
):
    import json

    monkeypatch.setattr(settings, "db", str(tmp_path / "mark_read_sibling_tags.db"))
    monkeypatch.setattr(settings, "backup_dir", "")

    with TestClient(app) as client:
        headers = authenticated_headers()
        with connect() as con:
            con.execute("DELETE FROM reads")
            con.execute("DELETE FROM candidates")
            source_id = int(
                con.execute("SELECT id FROM sources LIMIT 1").fetchone()["id"]
            )
            # Insert an unrelated read with explicit id=500 so it collides with primary candidate id=500.
            con.execute(
                "INSERT INTO reads(id, title, author, source, tags) "
                "VALUES(500, 'Unrelated Book', 'Other Author', 'manual', ?)",
                (json.dumps(["untouched"]),),
            )
            # Primary candidate (id=500, matching unrelated reads.id=500!)
            con.execute(
                "INSERT INTO candidates(id, title, author, description, source_url, isbn13, source_id, status, normalized_key, tags) "
                "VALUES(500, 'Piranesi', 'Susanna Clarke', 'Primary edition', 'https://example.test/piranesi-1', '9781635575637', ?, 'recommended', 'piranesi::susanna clarke', ?)",
                (source_id, json.dumps(["primary-tag", "Book Club"])),
            )
            # Sibling Shortlist edition of the same work with its own tags
            sibling_id = int(
                con.execute(
                    "INSERT INTO candidates(title, author, description, source_url, isbn13, source_id, status, normalized_key, tags) "
                    "VALUES('Piranesi', 'Susanna Clarke', 'Paperback edition', 'https://example.test/piranesi-2', '9781635575637', ?, 'saved', 'piranesi::susanna clarke::pb', ?)",
                    (source_id, json.dumps(["book club", "sibling-tag", "owned"])),
                ).lastrowid
            )
            con.commit()

        resp = client.post(
            "/api/recommendations/500/read",
            json={"rating": 5},
            headers=headers,
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["transitioned_shortlist_ids"] == [sibling_id]
        assert body["tags"] == ["primary-tag", "Book Club", "sibling-tag", "owned"]
        new_read_id = body["read_id"]
        assert new_read_id != 500

        with connect() as con:
            new_read = con.execute(
                "SELECT tags FROM reads WHERE id=?", (new_read_id,)
            ).fetchone()
            unrelated_read = con.execute(
                "SELECT tags FROM reads WHERE id=500"
            ).fetchone()
            sibling_status = con.execute(
                "SELECT status FROM candidates WHERE id=?", (sibling_id,)
            ).fetchone()
        assert new_read is not None
        assert json.loads(new_read["tags"]) == [
            "primary-tag",
            "Book Club",
            "sibling-tag",
            "owned",
        ]
        assert unrelated_read is not None
        assert json.loads(unrelated_read["tags"]) == ["untouched"]
        assert sibling_status is not None and sibling_status["status"] == "read"


def test_put_candidate_tags_merge_mode_preserves_existing_and_enforces_limit(
    tmp_path: Path, monkeypatch
):
    import json

    monkeypatch.setattr(settings, "db", str(tmp_path / "candidate_tags_merge.db"))
    monkeypatch.setattr(settings, "backup_dir", "")

    with TestClient(app) as client:
        headers = authenticated_headers()
        with connect() as con:
            source_id = int(con.execute("SELECT id FROM sources LIMIT 1").fetchone()["id"])
            candidate_id = int(
                con.execute(
                    "INSERT INTO candidates(title,author,description,source_url,source_id,status,normalized_key,tags) "
                    "VALUES('Dune','Frank Herbert','Arrakis','https://example.test/dune',?,'saved','dune::frank herbert',?)",
                    (source_id, json.dumps(["Book Club", "owned"])),
                ).lastrowid
            )
            con.commit()

        # Merge mode preserves existing tags, dedupes case-insensitively, and appends new tags
        merge_resp = client.put(
            f"/api/recommendations/{candidate_id}/tags",
            json={"tags": ["book club", "sci-fi", "  signed  "], "merge": True},
            headers=headers,
        )
        assert merge_resp.status_code == 200, merge_resp.text
        assert merge_resp.json()["tags"] == ["Book Club", "owned", "sci-fi", "signed"]

        # Merge mode with empty tags preserves existing tags
        noop_resp = client.put(
            f"/api/recommendations/{candidate_id}/tags",
            json={"tags": [], "merge": True},
            headers=headers,
        )
        assert noop_resp.status_code == 200, noop_resp.text
        assert noop_resp.json()["tags"] == ["Book Club", "owned", "sci-fi", "signed"]

        # Merge mode rejects updates that would exceed MAX_PERSONAL_TAGS without mutating stored tags
        overflow_tags = [f"extra-{i}" for i in range(MAX_PERSONAL_TAGS)]
        overflow_resp = client.put(
            f"/api/recommendations/{candidate_id}/tags",
            json={"tags": overflow_tags, "merge": True},
            headers=headers,
        )
        assert overflow_resp.status_code == 400
        with connect() as con:
            stored = json.loads(
                con.execute(
                    "SELECT tags FROM candidates WHERE id=?", (candidate_id,)
                ).fetchone()["tags"]
            )
        assert stored == ["Book Club", "owned", "sci-fi", "signed"]

        # Default mode (merge omitted) still replaces existing tags
        replace_resp = client.put(
            f"/api/recommendations/{candidate_id}/tags",
            json={"tags": ["replaced-only"]},
            headers=headers,
        )
        assert replace_resp.status_code == 200, replace_resp.text
        assert replace_resp.json()["tags"] == ["replaced-only"]

