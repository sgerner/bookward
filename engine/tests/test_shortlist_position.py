from pathlib import Path

from fastapi.testclient import TestClient

from afterword_engine import database as db_module
from afterword_engine import main as main_module
from afterword_engine.config import settings
from afterword_engine.database import (
    FEEDBACK_PREVIOUS_SHORTLIST_POSITION_MIGRATION_VERSION,
    MIGRATIONS,
    SHORTLIST_POSITION_MIGRATION_VERSION,
    connect,
    initialize,
)
from afterword_engine.main import app
from tests.auth_helpers import authenticated_headers


def _seed_shortlist_candidates(
    con,
    specs: list[tuple[str, str, float, str, int | None]],
) -> list[int]:
    source_id = int(con.execute("SELECT id FROM sources LIMIT 1").fetchone()["id"])
    ids: list[int] = []
    for title, author, score, status, pos in specs:
        key = f"{title.lower()}::{author.lower()}"
        cursor = con.execute(
            "INSERT INTO candidates("
            "title,author,description,source_url,source_id,score,status,shortlist_position,normalized_key"
            ") VALUES(?,?,?,?,?,?,?,?,?)",
            (
                title,
                author,
                f"Synopsis for {title}",
                f"https://example.test/{title.lower().replace(' ', '-')}",
                source_id,
                score,
                status,
                pos,
                key,
            ),
        )
        cid = int(cursor.lastrowid)
        con.execute(
            "INSERT OR REPLACE INTO candidate_quality(candidate_id, quality_status, metadata_confidence) "
            "VALUES(?, 'accepted', 0.9)",
            (cid,),
        )
        if status in {"saved", "imported"}:
            con.execute(
                "INSERT INTO feedback(candidate_id, action, previous_status, created_at) "
                "VALUES(?, 'save', 'recommended', '2026-01-15 10:00:00')",
                (cid,),
            )
        ids.append(cid)
    con.commit()
    return ids


def test_migration_55_adds_shortlist_position_column_and_index_without_modifying_reads(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "upgrade55.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    full_migrations = list(MIGRATIONS)
    monkeypatch.setattr(
        db_module,
        "MIGRATIONS",
        [entry for entry in full_migrations if entry[0] < SHORTLIST_POSITION_MIGRATION_VERSION],
    )
    initialize(seed_demo=False)

    with connect() as con:
        cand_cols_before = {
            str(col[1])
            for col in con.execute("PRAGMA table_info(candidates)").fetchall()
        }
        read_cols_before = [
            tuple(col) for col in con.execute("PRAGMA table_info(reads)").fetchall()
        ]
        assert "shortlist_position" not in cand_cols_before
        con.execute(
            "INSERT INTO candidates(title,author,description,source_url,status,normalized_key) "
            "VALUES('Piranesi','Susanna Clarke','Labyrinth house','https://example.test/piranesi','saved','piranesi::susanna clarke')"
        )
        con.commit()

    monkeypatch.setattr(
        db_module,
        "MIGRATIONS",
        [entry for entry in full_migrations if entry[0] <= SHORTLIST_POSITION_MIGRATION_VERSION],
    )
    initialize(seed_demo=False)
    initialize(seed_demo=False)

    with connect() as con:
        cand_cols_after = {
            str(col[1])
            for col in con.execute("PRAGMA table_info(candidates)").fetchall()
        }
        read_cols_after = [
            tuple(col) for col in con.execute("PRAGMA table_info(reads)").fetchall()
        ]
        index_names = {
            str(row[1])
            for row in con.execute("PRAGMA index_list(candidates)").fetchall()
        }
        cand_row = con.execute(
            "SELECT shortlist_position FROM candidates WHERE title='Piranesi'"
        ).fetchone()
    assert "shortlist_position" in cand_cols_after
    assert "idx_candidates_shortlist_position" in index_names
    assert read_cols_after == read_cols_before
    assert cand_row is not None and cand_row["shortlist_position"] is None


def test_put_shortlist_position_shifts_clamps_clears_and_skips_rescore(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "shortlist_pos.db"))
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
            con.execute("DELETE FROM candidates")
            ids = _seed_shortlist_candidates(
                con,
                [
                    ("Book A", "Author A", 95.0, "saved", 1),
                    ("Book B", "Author B", 90.0, "imported", 2),
                    ("Book C", "Author C", 85.0, "saved", 3),
                    ("Book D", "Author D", 80.0, "saved", None),
                    ("Not Shortlisted", "Author E", 99.0, "recommended", None),
                ],
            )
            a_id, b_id, c_id, d_id, rec_id = ids

        # Validation errors
        assert client.put(
            f"/api/recommendations/{a_id}/shortlist-position",
            json={},
            headers=headers,
        ).status_code == 400
        for bad_val in (0, -3, True, False, "2", 1.5):
            resp = client.put(
                f"/api/recommendations/{a_id}/shortlist-position",
                json={"shortlist_position": bad_val},
                headers=headers,
            )
            assert resp.status_code == 400, f"expected 400 for {bad_val!r}"
        assert client.put(
            "/api/recommendations/999999/shortlist-position",
            json={"shortlist_position": 1},
            headers=headers,
        ).status_code == 404
        assert client.put(
            f"/api/recommendations/{rec_id}/shortlist-position",
            json={"shortlist_position": 1},
            headers=headers,
        ).status_code == 400

        # Move Book C (#3) to #1 -> [C(#1), A(#2), B(#3)], D stays None
        r1 = client.put(
            f"/api/recommendations/{c_id}/shortlist-position",
            json={"shortlist_position": 1},
            headers=headers,
        )
        assert r1.status_code == 200
        body1 = r1.json()
        assert body1["shortlist_position"] == 1
        assert body1["job_id"] is None
        assert body1["positions"] == [
            {"id": c_id, "shortlist_position": 1},
            {"id": a_id, "shortlist_position": 2},
            {"id": b_id, "shortlist_position": 3},
        ]

        # Move unranked Book D to #2 -> [C(#1), D(#2), A(#3), B(#4)]
        r2 = client.put(
            f"/api/recommendations/{d_id}/shortlist-position",
            json={"shortlist_position": 2},
            headers=headers,
        )
        assert r2.status_code == 200
        assert r2.json()["positions"] == [
            {"id": c_id, "shortlist_position": 1},
            {"id": d_id, "shortlist_position": 2},
            {"id": a_id, "shortlist_position": 3},
            {"id": b_id, "shortlist_position": 4},
        ]

        # Bounds clamping: move Book C to position 99 -> clamped to 4
        r3 = client.put(
            f"/api/recommendations/{c_id}/shortlist-position",
            json={"shortlist_position": 99},
            headers=headers,
        )
        assert r3.status_code == 200
        assert r3.json()["shortlist_position"] == 4
        assert r3.json()["positions"] == [
            {"id": d_id, "shortlist_position": 1},
            {"id": a_id, "shortlist_position": 2},
            {"id": b_id, "shortlist_position": 3},
            {"id": c_id, "shortlist_position": 4},
        ]

        # Clear rank with null -> compacts remaining [D(#1), B(#2), C(#3)]
        r4 = client.put(
            f"/api/recommendations/{a_id}/shortlist-position",
            json={"shortlist_position": None},
            headers=headers,
        )
        assert r4.status_code == 200
        assert r4.json()["shortlist_position"] is None
        assert r4.json()["positions"] == [
            {"id": d_id, "shortlist_position": 1},
            {"id": b_id, "shortlist_position": 2},
            {"id": c_id, "shortlist_position": 3},
        ]

        # GET /api/recommendations?status=saved projects shortlist_position and preserves saved_at
        listed = client.get("/api/recommendations?status=saved", headers=headers)
        assert listed.status_code == 200
        by_id = {item["id"]: item for item in listed.json()}
        assert by_id[d_id]["shortlist_position"] == 1
        assert by_id[b_id]["shortlist_position"] == 2
        assert by_id[c_id]["shortlist_position"] == 3
        assert by_id[a_id]["shortlist_position"] is None
        assert by_id[d_id]["saved_at"] == "2026-01-15T10:00:00Z"

        # No rescore jobs queued and no rerank cache cleared
        with connect() as con:
            job_count = int(con.execute("SELECT COUNT(*) FROM jobs").fetchone()[0])
        assert job_count == 0
        assert cache_clear_calls == []


def test_shortlist_position_compacts_on_mark_read_dnf_and_remove(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "shortlist_compact.db"))
    monkeypatch.setattr(settings, "backup_dir", "")

    with TestClient(app) as client:
        headers = authenticated_headers()
        with connect() as con:
            con.execute("DELETE FROM candidates")
            ids = _seed_shortlist_candidates(
                con,
                [
                    ("First Pick", "Author 1", 95.0, "saved", 1),
                    ("Second Pick", "Author 2", 90.0, "saved", 2),
                    ("Third Pick", "Author 3", 85.0, "imported", 3),
                    ("Fourth Pick", "Author 4", 80.0, "saved", 4),
                ],
            )
            first_id, second_id, third_id, fourth_id = ids

        # 1. Mark Read on #1 -> clears position and compacts #2,#3,#4 to #1,#2,#3
        res_read = client.post(
            f"/api/recommendations/{first_id}/read",
            json={"rating": 5},
            headers=headers,
        )
        assert res_read.status_code == 200
        assert res_read.json()["positions"] == [
            {"id": second_id, "shortlist_position": 1},
            {"id": third_id, "shortlist_position": 2},
            {"id": fourth_id, "shortlist_position": 3},
        ]
        with connect() as con:
            rows = {
                int(r["id"]): (r["status"], r["shortlist_position"])
                for r in con.execute(
                    "SELECT id, status, shortlist_position FROM candidates"
                ).fetchall()
            }
        assert rows[first_id] == ("read", None)
        assert rows[second_id] == ("saved", 1)
        assert rows[third_id] == ("imported", 2)
        assert rows[fourth_id] == ("saved", 3)

        # 2. Did not finish (dnf) on #2 (third_id) -> clears position and compacts #3 to #2
        res_dnf = client.post(
            f"/api/recommendations/{third_id}/feedback",
            json={"action": "dnf"},
            headers=headers,
        )
        assert res_dnf.status_code == 200
        with connect() as con:
            rows = {
                int(r["id"]): (r["status"], r["shortlist_position"])
                for r in con.execute(
                    "SELECT id, status, shortlist_position FROM candidates"
                ).fetchall()
            }
        assert rows[third_id] == ("dnf", None)
        assert rows[second_id] == ("saved", 1)
        assert rows[fourth_id] == ("saved", 2)

        # 3. Remove (restore) on #1 (second_id) -> clears position and compacts #2 to #1
        res_remove = client.post(
            f"/api/recommendations/{second_id}/feedback",
            json={"action": "restore"},
            headers=headers,
        )
        assert res_remove.status_code == 200
        with connect() as con:
            rows = {
                int(r["id"]): (r["status"], r["shortlist_position"])
                for r in con.execute(
                    "SELECT id, status, shortlist_position FROM candidates"
                ).fetchall()
            }
        assert rows[second_id][1] is None
        assert rows[fourth_id] == ("saved", 1)


def test_promoting_unranked_books_preserves_deterministic_fallback_order(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "shortlist_unranked.db"))
    monkeypatch.setattr(settings, "backup_dir", "")

    with TestClient(app) as client:
        headers = authenticated_headers()
        with connect() as con:
            con.execute("DELETE FROM candidates")
            ids = _seed_shortlist_candidates(
                con,
                [
                    ("Alpha", "Author 1", 95.0, "saved", None),
                    ("Beta", "Author 2", 90.0, "saved", None),
                    ("Gamma", "Author 3", 85.0, "saved", None),
                ],
            )
            alpha_id, beta_id, gamma_id = ids

        # Moving Alpha (currently 1st in fallback order) down to #2 promotes Beta to #1
        res = client.put(
            f"/api/recommendations/{alpha_id}/shortlist-position",
            json={"shortlist_position": 2},
            headers=headers,
        )
        assert res.status_code == 200
        assert res.json()["positions"] == [
            {"id": beta_id, "shortlist_position": 1},
            {"id": alpha_id, "shortlist_position": 2},
        ]
        with connect() as con:
            gamma_pos = con.execute(
                "SELECT shortlist_position FROM candidates WHERE id=?",
                (gamma_id,),
            ).fetchone()["shortlist_position"]
        assert gamma_pos is None


def test_migration_56_adds_previous_shortlist_position_idempotently(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "upgrade56.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    full_migrations = list(MIGRATIONS)
    monkeypatch.setattr(
        db_module,
        "MIGRATIONS",
        [
            entry
            for entry in full_migrations
            if entry[0] < FEEDBACK_PREVIOUS_SHORTLIST_POSITION_MIGRATION_VERSION
        ],
    )
    initialize(seed_demo=False)

    with connect() as con:
        fb_cols_before = {
            str(col[1])
            for col in con.execute("PRAGMA table_info(feedback)").fetchall()
        }
        assert "previous_shortlist_position" not in fb_cols_before
        cid = int(
            con.execute(
                "INSERT INTO candidates(title,author,description,source_url,status,normalized_key) "
                "VALUES('Legacy Book','Author','Desc','https://example.test/legacy','rejected','legacy::author')"
            ).lastrowid
        )
        fb_id = int(
            con.execute(
                "INSERT INTO feedback(candidate_id, action, previous_status) "
                "VALUES(?, 'reject', 'saved')",
                (cid,),
            ).lastrowid
        )
        con.commit()

    monkeypatch.setattr(db_module, "MIGRATIONS", full_migrations)
    initialize(seed_demo=False)
    initialize(seed_demo=False)

    with connect() as con:
        fb_cols_after = {
            str(col[1])
            for col in con.execute("PRAGMA table_info(feedback)").fetchall()
        }
        fb_row = con.execute(
            "SELECT previous_status, previous_shortlist_position FROM feedback WHERE id=?",
            (fb_id,),
        ).fetchone()
    assert "previous_shortlist_position" in fb_cols_after
    assert fb_row is not None
    assert fb_row["previous_status"] == "saved"
    assert fb_row["previous_shortlist_position"] is None


def test_removal_undo_restores_rank_and_clamps_when_shortlist_shrinks(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "shortlist_undo_rank.db"))
    monkeypatch.setattr(settings, "backup_dir", "")

    with TestClient(app) as client:
        headers = authenticated_headers()
        with connect() as con:
            con.execute("DELETE FROM candidates")
            ids = _seed_shortlist_candidates(
                con,
                [
                    ("Book A", "Author A", 95.0, "saved", 1),
                    ("Book B", "Author B", 90.0, "imported", 2),
                    ("Book C", "Author C", 85.0, "saved", 3),
                    ("Book D", "Author D", 80.0, "saved", None),
                ],
            )
            a_id, b_id, c_id, d_id = ids

        # Reject #1 -> clears A's rank, compacts B->#1, C->#2, returns positions
        reject_a = client.post(
            f"/api/recommendations/{a_id}/feedback",
            json={"action": "reject"},
            headers=headers,
        )
        assert reject_a.status_code == 200
        reject_a_body = reject_a.json()
        assert reject_a_body["status"] == "rejected"
        assert reject_a_body["shortlist_position"] is None
        assert reject_a_body["positions"] == [
            {"id": b_id, "shortlist_position": 1},
            {"id": c_id, "shortlist_position": 2},
        ]
        decision_a = reject_a_body["decision_id"]

        with connect() as con:
            fb_a = con.execute(
                "SELECT previous_status, previous_shortlist_position FROM feedback WHERE id=?",
                (decision_a,),
            ).fetchone()
        assert fb_a["previous_status"] == "saved"
        assert fb_a["previous_shortlist_position"] == 1

        # Undo reject on A -> restores A to #1 and shifts B->#2, C->#3
        undo_a = client.post(
            f"/api/recommendations/{a_id}/undo",
            json={"decision_id": decision_a},
            headers=headers,
        )
        assert undo_a.status_code == 200
        undo_a_body = undo_a.json()
        assert undo_a_body["status"] == "saved"
        assert undo_a_body["shortlist_position"] == 1
        assert undo_a_body["positions"] == [
            {"id": a_id, "shortlist_position": 1},
            {"id": b_id, "shortlist_position": 2},
            {"id": c_id, "shortlist_position": 3},
        ]

        # Remove #3 (C), then remove #1 (A), #2 (B), and unranked (D) so shortlist is empty
        remove_c = client.post(
            f"/api/recommendations/{c_id}/feedback",
            json={"action": "restore"},
            headers=headers,
        )
        assert remove_c.status_code == 200
        decision_c = remove_c.json()["decision_id"]
        for other_id in (a_id, b_id, d_id):
            assert (
                client.post(
                    f"/api/recommendations/{other_id}/feedback",
                    json={"action": "reject"},
                    headers=headers,
                ).status_code
                == 200
            )

        # Undo C's removal -> previous rank #3 clamps to current shortlist size 1 -> #1
        undo_c = client.post(
            f"/api/recommendations/{c_id}/undo",
            json={"decision_id": decision_c},
            headers=headers,
        )
        assert undo_c.status_code == 200
        assert undo_c.json()["status"] == "saved"
        assert undo_c.json()["shortlist_position"] == 1
        assert undo_c.json()["positions"] == [{"id": c_id, "shortlist_position": 1}]


def test_save_undo_clears_shortlist_position_and_compacts_remaining(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "shortlist_save_undo.db"))
    monkeypatch.setattr(settings, "backup_dir", "")

    with TestClient(app) as client:
        headers = authenticated_headers()
        with connect() as con:
            con.execute("DELETE FROM candidates")
            ids = _seed_shortlist_candidates(
                con,
                [
                    ("Book A", "Author A", 95.0, "saved", 1),
                    ("Book B", "Author B", 90.0, "saved", 2),
                    ("Book C", "Author C", 88.0, "recommended", None),
                ],
            )
            a_id, b_id, c_id = ids

        # Save C and immediately rank it #1 -> [C#1, A#2, B#3]
        save_c = client.post(
            f"/api/recommendations/{c_id}/feedback",
            json={"action": "save"},
            headers=headers,
        )
        assert save_c.status_code == 200
        decision_c = save_c.json()["decision_id"]

        rank_c = client.put(
            f"/api/recommendations/{c_id}/shortlist-position",
            json={"shortlist_position": 1},
            headers=headers,
        )
        assert rank_c.status_code == 200
        assert rank_c.json()["positions"] == [
            {"id": c_id, "shortlist_position": 1},
            {"id": a_id, "shortlist_position": 2},
            {"id": b_id, "shortlist_position": 3},
        ]

        # Undo C's save -> clears C's shortlist_position and compacts A->#1, B->#2
        undo_save = client.post(
            f"/api/recommendations/{c_id}/undo",
            json={"decision_id": decision_c},
            headers=headers,
        )
        assert undo_save.status_code == 200
        undo_body = undo_save.json()
        assert undo_body["status"] == "recommended"
        assert undo_body["shortlist_position"] is None
        assert undo_body["positions"] == [
            {"id": a_id, "shortlist_position": 1},
            {"id": b_id, "shortlist_position": 2},
        ]

        with connect() as con:
            rows = {
                int(r["id"]): (r["status"], r["shortlist_position"])
                for r in con.execute(
                    "SELECT id, status, shortlist_position FROM candidates"
                ).fetchall()
            }
        assert rows[c_id] == ("recommended", None)
        assert rows[a_id] == ("saved", 1)
        assert rows[b_id] == ("saved", 2)


def test_bulk_reject_compacts_and_bulk_undo_preserves_relative_ranks(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "shortlist_bulk_undo.db"))
    monkeypatch.setattr(settings, "backup_dir", "")

    with TestClient(app) as client:
        headers = authenticated_headers()
        with connect() as con:
            con.execute("DELETE FROM candidates")
            ids = _seed_shortlist_candidates(
                con,
                [
                    ("Book A", "Author A", 95.0, "saved", 1),
                    ("Book B", "Author B", 90.0, "saved", 2),
                    ("Book C", "Author C", 85.0, "imported", 3),
                    ("Book D", "Author D", 80.0, "saved", 4),
                ],
            )
            a_id, b_id, c_id, d_id = ids

        # Bulk reject A(#1) and B(#2) -> clears ranks and compacts C->#1, D->#2
        bulk_reject = client.post(
            "/api/recommendations/bulk-feedback",
            json={"ids": [b_id, a_id], "action": "reject"},
            headers=headers,
        )
        assert bulk_reject.status_code == 200
        bulk_reject_body = bulk_reject.json()
        assert bulk_reject_body["positions"] == [
            {"id": c_id, "shortlist_position": 1},
            {"id": d_id, "shortlist_position": 2},
        ]
        decision_by_id = {
            item["id"]: item["decision_id"] for item in bulk_reject_body["decisions"]
        }

        with connect() as con:
            rows = {
                int(r["id"]): (r["status"], r["shortlist_position"])
                for r in con.execute(
                    "SELECT id, status, shortlist_position FROM candidates"
                ).fetchall()
            }
        assert rows[a_id] == ("rejected", None)
        assert rows[b_id] == ("rejected", None)
        assert rows[c_id] == ("imported", 1)
        assert rows[d_id] == ("saved", 2)

        # Bulk undo in reverse rank order (B#2 before A#1) -> restores A#1, B#2, C#3, D#4
        bulk_undo = client.post(
            "/api/recommendations/bulk-undo",
            json={
                "decisions": [
                    {"id": b_id, "decision_id": decision_by_id[b_id]},
                    {"id": a_id, "decision_id": decision_by_id[a_id]},
                ]
            },
            headers=headers,
        )
        assert bulk_undo.status_code == 200
        bulk_undo_body = bulk_undo.json()
        assert bulk_undo_body["undone"] == 2
        assert bulk_undo_body["positions"] == [
            {"id": a_id, "shortlist_position": 1},
            {"id": b_id, "shortlist_position": 2},
            {"id": c_id, "shortlist_position": 3},
            {"id": d_id, "shortlist_position": 4},
        ]
        items_by_id = {item["id"]: item for item in bulk_undo_body["items"]}
        assert items_by_id[a_id] == {
            "id": a_id,
            "status": "saved",
            "shortlist_position": 1,
        }
        assert items_by_id[b_id] == {
            "id": b_id,
            "status": "saved",
            "shortlist_position": 2,
        }


def test_undo_legacy_null_previous_shortlist_position_restores_unranked(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "shortlist_legacy_null.db"))
    monkeypatch.setattr(settings, "backup_dir", "")

    with TestClient(app) as client:
        headers = authenticated_headers()
        with connect() as con:
            con.execute("DELETE FROM candidates")
            ids = _seed_shortlist_candidates(
                con,
                [
                    ("Book A", "Author A", 95.0, "saved", 1),
                    ("Legacy Rejected", "Author B", 90.0, "rejected", None),
                ],
            )
            a_id, legacy_id = ids
            legacy_fb_id = int(
                con.execute(
                    "INSERT INTO feedback(candidate_id, action, previous_status, previous_shortlist_position) "
                    "VALUES(?, 'reject', 'saved', NULL)",
                    (legacy_id,),
                ).lastrowid
            )
            con.commit()

        undo_legacy = client.post(
            f"/api/recommendations/{legacy_id}/undo",
            json={"decision_id": legacy_fb_id},
            headers=headers,
        )
        assert undo_legacy.status_code == 200
        assert undo_legacy.json() == {"id": legacy_id, "status": "saved"}

        with connect() as con:
            rows = {
                int(r["id"]): (r["status"], r["shortlist_position"])
                for r in con.execute(
                    "SELECT id, status, shortlist_position FROM candidates"
                ).fetchall()
            }
        assert rows[a_id] == ("saved", 1)
        assert rows[legacy_id] == ("saved", None)
