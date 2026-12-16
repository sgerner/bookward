import json

import numpy as np
from fastapi.testclient import TestClient

from afterword_engine import backups, database as db_module, ingestion, read_profile
from afterword_engine.config import settings
from afterword_engine.database import (
    MIGRATIONS,
    READ_COMPLETIONS_MIGRATION_VERSION,
    connect,
    initialize,
)
from afterword_engine.main import app
from auth_helpers import authenticated_headers


def test_migration_54_backfills_existing_reads_and_cascades_delete(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "upgrade_v53.db"))
    full_migrations = list(MIGRATIONS)
    monkeypatch.setattr(
        db_module,
        "MIGRATIONS",
        [entry for entry in full_migrations if entry[0] < READ_COMPLETIONS_MIGRATION_VERSION],
    )
    initialize(seed_demo=False)
    with connect() as con:
        con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source, review) "
            "VALUES(?, ?, ?, ?, ?, ?)",
            ("The Left Hand of Darkness", "Ursula K. Le Guin", 4.5, "2022-01-19", "storygraph_csv", "First read."),
        )
        con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source, review) "
            "VALUES(?, ?, ?, ?, ?, ?)",
            ("Piranesi", "Susanna Clarke", 5, None, "manual_history", ""),
        )
        con.commit()

    monkeypatch.setattr(db_module, "MIGRATIONS", full_migrations)
    initialize(seed_demo=False)

    with connect() as con:
        rows = con.execute(
            "SELECT rc.read_id, rc.read_at, rc.rating, rc.review, rc.source, r.title "
            "FROM read_completions rc JOIN reads r ON r.id = rc.read_id "
            "ORDER BY r.title ASC"
        ).fetchall()
        assert len(rows) == 2
        by_title = {row["title"]: dict(row) for row in rows}
        assert by_title["The Left Hand of Darkness"]["read_at"] == "2022-01-19"
        assert by_title["The Left Hand of Darkness"]["rating"] == 4.5
        assert by_title["The Left Hand of Darkness"]["review"] == "First read."
        assert by_title["The Left Hand of Darkness"]["source"] == "storygraph_csv"
        assert by_title["Piranesi"]["read_at"] is None
        assert by_title["Piranesi"]["rating"] == 5.0

        # Deleting parent read cascades to read_completions.
        con.execute("DELETE FROM reads WHERE title=?", ("Piranesi",))
        con.commit()
        remaining = con.execute("SELECT COUNT(*) FROM read_completions").fetchone()[0]
        assert remaining == 1


def test_read_completions_crud_sync_and_conditional_scoring(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "completions_api.db"))
    with TestClient(app) as client:
        client.headers.update(authenticated_headers())
        # Insert a clean read via DB + migration backfill equivalent
        with connect() as con:
            cur = con.execute(
                "INSERT INTO reads(title, author, rating, read_at, source, review) "
                "VALUES(?, ?, ?, ?, ?, ?)",
                ("The Left Hand of Darkness", "Ursula K. Le Guin", 4.0, "2024-06-08", "manual", "Great second read"),
            )
            read_id = int(cur.lastrowid or 0)
            con.execute(
                "INSERT INTO read_completions(read_id, read_at, rating, review, source) "
                "VALUES(?, ?, ?, ?, ?)",
                (read_id, "2024-06-08", 4.0, "Great second read", "manual"),
            )
            con.commit()

        # Cannot delete the only completion
        history_before = client.get("/api/reading-history").json()
        book = next(item for item in history_before if item["id"] == read_id)
        assert len(book["completions"]) == 1
        only_comp_id = book["completions"][0]["id"]
        delete_only = client.delete(
            f"/api/reading-history/{read_id}/completions/{only_comp_id}"
        )
        assert delete_only.status_code == 400

        # Adding an OLDER completion does NOT change synced read_at/rating and does NOT enqueue a score job
        older_resp = client.post(
            f"/api/reading-history/{read_id}/completions",
            json={
                "read_at": "2022-01-19",
                "rating": 3.5,
                "review": "First read",
                "timezone": "UTC",
            },
        )
        assert older_resp.status_code == 201
        older_body = older_resp.json()
        assert older_body["job_id"] is None
        assert older_body["item"]["read_at"] == "2024-06-08"
        assert older_body["item"]["rating"] == 4
        assert [c["read_at"] for c in older_body["item"]["completions"]] == [
            "2024-06-08",
            "2022-01-19",
        ]

        # Adding a NEWER completion updates reads.read_at & reads.rating and triggers a score job
        newer_resp = client.post(
            f"/api/reading-history/{read_id}/completions",
            json={
                "read_at": "2026-03-14",
                "rating": 5,
                "review": "Even richer on a third read.",
                "timezone": "UTC",
            },
        )
        assert newer_resp.status_code == 201
        newer_body = newer_resp.json()
        assert newer_body["job_id"] is not None
        assert newer_body["item"]["read_at"] == "2026-03-14"
        assert newer_body["item"]["rating"] == 5
        assert newer_body["item"]["review"] == "Even richer on a third read."
        newest_comp_id = newer_body["completion"]["id"]
        assert [c["read_at"] for c in newer_body["item"]["completions"]] == [
            "2026-03-14",
            "2024-06-08",
            "2022-01-19",
        ]

        # Editing the newest completion's rating syncs reads.rating and triggers score job
        edit_resp = client.put(
            f"/api/reading-history/{read_id}/completions/{newest_comp_id}",
            json={"rating": 4.5, "review": "Updated third read note"},
        )
        assert edit_resp.status_code == 200
        edit_body = edit_resp.json()
        assert edit_body["job_id"] is not None
        assert edit_body["item"]["rating"] == 4.5
        assert edit_body["item"]["review"] == "Updated third read note"

        # Editing only the note of an older completion does NOT enqueue a score job
        older_comp_id = older_body["completion"]["id"]
        edit_note_only = client.put(
            f"/api/reading-history/{read_id}/completions/{older_comp_id}",
            json={"review": "Edited first read note"},
        )
        assert edit_note_only.status_code == 200
        assert edit_note_only.json()["job_id"] is None

        # Deleting the newest completion recalculates reads.read_at and reads.rating from 2024-06-08
        delete_newest = client.delete(
            f"/api/reading-history/{read_id}/completions/{newest_comp_id}"
        )
        assert delete_newest.status_code == 200
        delete_body = delete_newest.json()
        assert delete_body["deleted_id"] == newest_comp_id
        assert delete_body["job_id"] is not None
        assert delete_body["item"]["read_at"] == "2024-06-08"
        assert delete_body["item"]["rating"] == 4
        assert len(delete_body["item"]["completions"]) == 2

        # Backward compatibility: PUT /api/reading-history/{read_id} syncs the newest completion
        legacy_put = client.put(
            f"/api/reading-history/{read_id}",
            json={"rating": 5, "read_at": "2024-07-01", "timezone": "UTC"},
        )
        assert legacy_put.status_code == 200
        legacy_body = legacy_put.json()
        assert legacy_body["rating"] == 5
        assert legacy_body["read_at"] == "2024-07-01"
        assert legacy_body["completions"][0]["read_at"] == "2024-07-01"
        assert legacy_body["completions"][0]["rating"] == 5


def test_storygraph_bookwyrm_and_hardcover_multidate_and_duplicate_csv_imports(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "csv_rereads.db"))
    initialize(seed_demo=False)

    # 1. StoryGraph CSV with two completion dates in a single row + idempotent re-import
    storygraph_csv = (
        "Title,Authors,Contributors,ISBN/UID,Read Status,Dates Read,Last Date Read,Star Rating,Review,Tags\n"
        '"The Left Hand of Darkness","Ursula K. Le Guin","","9780441478125","read","2022/01/19, 2024/06/08","2024/06/08","5","Sublime reread.","winter, classics"\n'
    ).encode("utf-8")
    ingestion.import_csv(storygraph_csv)
    ingestion.import_csv(storygraph_csv)  # Re-import must not duplicate completions

    with connect() as con:
        reads = con.execute(
            "SELECT id, title, read_at, rating, review, tags FROM reads WHERE title=?",
            ("The Left Hand of Darkness",),
        ).fetchall()
        assert len(reads) == 1
        assert reads[0]["read_at"] == "2024/06/08"
        assert reads[0]["rating"] == 5.0
        assert json.loads(reads[0]["tags"]) == ["winter", "classics"]
        comps = con.execute(
            "SELECT read_at, rating, review, source FROM read_completions WHERE read_id=? ORDER BY read_at DESC",
            (reads[0]["id"],),
        ).fetchall()
        assert [row["read_at"] for row in comps] == ["2024/06/08", "2022/01/19"]
        assert comps[0]["rating"] == 5.0
        assert comps[0]["review"] == "Sublime reread."

    # 2. BookWyrm CSV with multiple finish_dates
    bookwyrm_csv = (
        "title,author_text,isbn_13,shelf,finish_dates,rating,review_text\n"
        '"Parable of the Sower","Octavia E. Butler","9781538732182","read","2021-05-01; 2025-02-14","5","Essential."\n'
    ).encode("utf-8")
    ingestion.import_csv(bookwyrm_csv)
    ingestion.import_csv(bookwyrm_csv)

    with connect() as con:
        row = con.execute(
            "SELECT id, read_at FROM reads WHERE title=?",
            ("Parable of the Sower",),
        ).fetchone()
        assert row is not None
        assert row["read_at"] == "2025-02-14"
        comps = con.execute(
            "SELECT read_at FROM read_completions WHERE read_id=? ORDER BY read_at DESC",
            (row["id"],),
        ).fetchall()
        assert [c["read_at"] for c in comps] == ["2025-02-14", "2021-05-01"]

    # 3. Hardcover CSV with duplicate rows preserving row-specific ratings and reviews
    hardcover_csv = (
        "Title,Authors,ISBN 13,Status,Date Finished,Rating,Review\n"
        '"Exhalation","Ted Chiang","9781101947883","Read","2021-03-10","4","Thoughtful first read."\n'
        '"Exhalation","Ted Chiang","9781101947883","Read","2025-08-20","5","Even better the second time."\n'
    ).encode("utf-8")
    ingestion.import_csv(hardcover_csv)
    ingestion.import_csv(hardcover_csv)

    with connect() as con:
        row = con.execute(
            "SELECT id, read_at, rating, review FROM reads WHERE title=?",
            ("Exhalation",),
        ).fetchone()
        assert row is not None
        assert row["read_at"] == "2025-08-20"
        assert row["rating"] == 5.0
        comps = con.execute(
            "SELECT read_at, rating, review FROM read_completions WHERE read_id=? ORDER BY read_at DESC",
            (row["id"],),
        ).fetchall()
        assert len(comps) == 2
        assert dict(comps[0]) == {
            "read_at": "2025-08-20",
            "rating": 5.0,
            "review": "Even better the second time.",
        }
        assert dict(comps[1]) == {
            "read_at": "2021-03-10",
            "rating": 4.0,
            "review": "Thoughtful first read.",
        }


def test_taste_profile_vector_count_unchanged_with_multiple_completions(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "profile_weight.db"))
    initialize(seed_demo=False)
    with connect() as con:
        cur = con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source) VALUES(?, ?, ?, ?, ?)",
            ("Piranesi", "Susanna Clarke", 5.0, "2026-01-10", "manual"),
        )
        read_id = int(cur.lastrowid or 0)
        for dt in ("2026-01-10", "2024-05-01", "2022-02-02"):
            con.execute(
                "INSERT INTO read_completions(read_id, read_at, rating, review, source) "
                "VALUES(?, ?, ?, ?, ?)",
                (read_id, dt, 5.0, "", "manual"),
            )
        con.commit()
        reads = [dict(r) for r in con.execute("SELECT * FROM reads").fetchall()]

    vectors = [np.ones(64, dtype=np.float32) for _ in reads]
    profile = read_profile.prepare_read_profile(reads, vectors)
    assert profile.size == 1
    assert profile.all_matrix.shape == (1, 64)
    assert profile.rating_values.tolist() == [5.0]


def test_backup_and_restore_preserves_read_completions(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "backup_test.db"))
    monkeypatch.setattr(settings, "backup_dir", str(tmp_path / "backups"))
    initialize(seed_demo=False)
    with connect() as con:
        cur = con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source) VALUES(?, ?, ?, ?, ?)",
            ("Dune", "Frank Herbert", 5.0, "2025-01-01", "manual"),
        )
        read_id = int(cur.lastrowid or 0)
        con.execute(
            "INSERT INTO read_completions(read_id, read_at, rating, review, source) VALUES(?, ?, ?, ?, ?)",
            (read_id, "2025-01-01", 5.0, "Second read", "manual"),
        )
        con.execute(
            "INSERT INTO read_completions(read_id, read_at, rating, review, source) VALUES(?, ?, ?, ?, ?)",
            (read_id, "2020-06-15", 4.0, "First read", "manual"),
        )
        con.commit()

    snapshot = backups.create_backup()
    with connect() as con:
        con.execute("DELETE FROM reads WHERE id=?", (read_id,))
        con.commit()
        assert con.execute("SELECT COUNT(*) FROM read_completions").fetchone()[0] == 0

    backups.restore_backup(snapshot["id"])
    with connect() as con:
        restored = con.execute(
            "SELECT read_at, rating, review FROM read_completions ORDER BY read_at DESC"
        ).fetchall()
        assert [dict(r) for r in restored] == [
            {"read_at": "2025-01-01", "rating": 5.0, "review": "Second read"},
            {"read_at": "2020-06-15", "rating": 4.0, "review": "First read"},
        ]


def test_put_reading_history_reconciles_reads_when_newest_completion_moves_earlier(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "reconcile_put.db"))
    with TestClient(app) as client:
        client.headers.update(authenticated_headers())
        with connect() as con:
            cur = con.execute(
                "INSERT INTO reads(title, author, rating, read_at, source, review) "
                "VALUES(?, ?, ?, ?, ?, ?)",
                (
                    "The Dispossessed",
                    "Ursula K. Le Guin",
                    5.0,
                    "2026-02-14",
                    "manual",
                    "Second read review",
                ),
            )
            read_id = int(cur.lastrowid or 0)
            con.execute(
                "INSERT INTO read_completions(read_id, read_at, rating, review, source) "
                "VALUES(?, ?, ?, ?, ?)",
                (read_id, "2026-02-14", 5.0, "Second read review", "manual"),
            )
            con.execute(
                "INSERT INTO read_completions(read_id, read_at, rating, review, source) "
                "VALUES(?, ?, ?, ?, ?)",
                (read_id, "2024-06-08", 4.0, "First read review", "manual"),
            )
            con.commit()

        # Move the newest completion (2026-02-14) to an older date (2022-01-19) via PUT /api/reading-history/{read_id}
        resp = client.put(
            f"/api/reading-history/{read_id}",
            json={"read_at": "2022-01-19", "timezone": "UTC"},
        )
        assert resp.status_code == 200
        body = resp.json()

        # 2024-06-08 is now the newest completion and must be promoted to reads
        assert body["read_at"] == "2024-06-08"
        assert body["rating"] == 4
        assert body["review"] == "First read review"
        assert [c["read_at"] for c in body["completions"]] == [
            "2024-06-08",
            "2022-01-19",
        ]
        assert body["completions"][0]["rating"] == 4
        assert body["completions"][0]["review"] == "First read review"
        assert body["completions"][1]["rating"] == 5
        assert body["completions"][1]["review"] == "Second read review"

        # Confirm SQLite reads row stays aligned with read_completions
        with connect() as con:
            row = con.execute(
                "SELECT read_at, rating, review FROM reads WHERE id=?",
                (read_id,),
            ).fetchone()
            assert row is not None
            assert row["read_at"] == "2024-06-08"
            assert row["rating"] == 4.0
            assert row["review"] == "First read review"

