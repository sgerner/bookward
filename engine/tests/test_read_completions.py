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
from afterword_engine.ranking import (
    format_negative_read_explanation,
    format_positive_read_explanation,
)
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


def _seed_read_with_completions(
    con,
    *,
    title: str,
    author: str,
    completions: list[tuple[str, float | None, str]],
) -> tuple[int, list[int]]:
    """Insert a read row synced to the newest completion and return (read_id, completion_ids)."""
    latest_read_at, latest_rating, latest_review = max(
        completions, key=lambda item: item[0]
    )
    cur = con.execute(
        "INSERT INTO reads(title, author, rating, read_at, source, review) "
        "VALUES(?, ?, ?, ?, ?, ?)",
        (title, author, latest_rating, latest_read_at, "manual", latest_review),
    )
    read_id = int(cur.lastrowid or 0)
    completion_ids: list[int] = []
    for read_at, rating, review in completions:
        comp_cur = con.execute(
            "INSERT INTO read_completions(read_id, read_at, rating, review, source) "
            "VALUES(?, ?, ?, ?, ?)",
            (read_id, read_at, rating, review, "manual"),
        )
        completion_ids.append(int(comp_cur.lastrowid or 0))
    return read_id, completion_ids


def _seed_candidate(
    con,
    *,
    source_id: int,
    title: str,
    author: str,
    explanation: list[str],
    normalized_key: str,
    status: str = "recommended",
) -> int:
    cur = con.execute(
        "INSERT INTO candidates("
        "title, author, description, source_id, score, explanation, status, normalized_key"
        ") VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
        (
            title,
            author,
            f"Description for {title}",
            source_id,
            82.0,
            json.dumps(explanation),
            status,
            normalized_key,
        ),
    )
    return int(cur.lastrowid or 0)


def _candidate_explanation(con, candidate_id: int) -> list[str]:
    row = con.execute(
        "SELECT explanation FROM candidates WHERE id=?",
        (candidate_id,),
    ).fetchone()
    assert row is not None
    return json.loads(row["explanation"])


def test_completion_mutations_scrub_stale_explanations_when_rating_changes(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "completions_scrub.db"))
    with TestClient(app) as client:
        client.headers.update(authenticated_headers())
        with connect() as con:
            enabled_source_id = int(
                con.execute(
                    "INSERT INTO sources(name, url, kind, enabled) VALUES(?, ?, 'web', 1)",
                    ("Enabled Feed", "https://example.test/enabled"),
                ).lastrowid
                or 0
            )
            disabled_source_id = int(
                con.execute(
                    "INSERT INTO sources(name, url, kind, enabled) VALUES(?, ?, 'web', 0)",
                    ("Disabled Feed", "https://example.test/disabled"),
                ).lastrowid
                or 0
            )

            r_create, _ = _seed_read_with_completions(
                con,
                title="Create Drop",
                author="Author Create",
                completions=[("2025-01-10", 5.0, "Loved first read")],
            )
            r_update, update_comp_ids = _seed_read_with_completions(
                con,
                title="Update Drop",
                author="Author Update",
                completions=[("2025-02-10", 5.0, "Loved first read")],
            )
            r_delete, delete_comp_ids = _seed_read_with_completions(
                con,
                title="Delete Drop",
                author="Author Delete",
                completions=[
                    ("2024-01-10", 1.0, "Disliked first read"),
                    ("2025-03-10", 5.0, "Loved reread"),
                ],
            )

            create_rec_id = _seed_candidate(
                con,
                source_id=enabled_source_id,
                title="Rec Create",
                author="Author Create",
                explanation=[
                    format_positive_read_explanation("Create Drop"),
                    "You rated a book by this author highly",
                    "From Test Feed",
                ],
                normalized_key="rec-create|author-create",
                status="recommended",
            )
            create_dormant_id = _seed_candidate(
                con,
                source_id=enabled_source_id,
                title="Dormant Create",
                author="Author Create",
                explanation=[
                    format_positive_read_explanation("Create Drop"),
                    "You rated a book by this author highly",
                    "From Test Feed",
                ],
                normalized_key="dormant-create|author-create",
                status="dormant_check",
            )
            create_disabled_id = _seed_candidate(
                con,
                source_id=disabled_source_id,
                title="Disabled Create",
                author="Author Create",
                explanation=[
                    format_positive_read_explanation("Create Drop"),
                    "You rated a book by this author highly",
                    "From Test Feed",
                ],
                normalized_key="disabled-create|author-create",
                status="recommended",
            )

            update_rec_id = _seed_candidate(
                con,
                source_id=enabled_source_id,
                title="Rec Update",
                author="Author Update",
                explanation=[
                    format_positive_read_explanation("Update Drop"),
                    "You rated a book by this author highly",
                    "From Test Feed",
                ],
                normalized_key="rec-update|author-update",
                status="recommended",
            )
            update_hidden_id = _seed_candidate(
                con,
                source_id=enabled_source_id,
                title="Hidden Update",
                author="Author Update",
                explanation=[
                    format_positive_read_explanation("Update Drop"),
                    "You rated a book by this author highly",
                    "From Test Feed",
                ],
                normalized_key="hidden-update|author-update",
                status="hidden",
            )

            delete_rec_id = _seed_candidate(
                con,
                source_id=enabled_source_id,
                title="Rec Delete",
                author="Author Delete",
                explanation=[
                    format_positive_read_explanation("Delete Drop"),
                    "You rated a book by this author highly",
                    "From Test Feed",
                ],
                normalized_key="rec-delete|author-delete",
                status="recommended",
            )
            delete_dormant_id = _seed_candidate(
                con,
                source_id=enabled_source_id,
                title="Dormant Delete",
                author="Author Delete",
                explanation=[
                    format_positive_read_explanation("Delete Drop"),
                    "You rated a book by this author highly",
                    "From Test Feed",
                ],
                normalized_key="dormant-delete|author-delete",
                status="dormant_check",
            )
            con.commit()

        # 1. POST newer 1-star completion downgrades reads.rating from 5 -> 1
        post_resp = client.post(
            f"/api/reading-history/{r_create}/completions",
            json={"read_at": "2026-01-15", "rating": 1, "timezone": "UTC"},
        )
        assert post_resp.status_code == 201
        assert post_resp.json()["item"]["rating"] == 1

        # 2. PUT newest completion downgrades reads.rating from 5 -> 1
        put_resp = client.put(
            f"/api/reading-history/{r_update}/completions/{update_comp_ids[0]}",
            json={"rating": 1},
        )
        assert put_resp.status_code == 200
        assert put_resp.json()["item"]["rating"] == 1

        # 3. DELETE newest 5-star completion falls back to older 1-star completion
        delete_resp = client.delete(
            f"/api/reading-history/{r_delete}/completions/{delete_comp_ids[1]}"
        )
        assert delete_resp.status_code == 200
        assert delete_resp.json()["item"]["rating"] == 1

        with connect() as con:
            for cid in (
                create_rec_id,
                create_dormant_id,
                create_disabled_id,
                update_rec_id,
                update_hidden_id,
                delete_rec_id,
                delete_dormant_id,
            ):
                assert _candidate_explanation(con, cid) == ["From Test Feed"]

            # Seed negative citations on r_update candidates and verify upgrading 1 -> 5 scrubs them too
            negative_reasons = [
                format_negative_read_explanation(1.0, "Update Drop"),
                "Reduced: you rated a book by this author poorly",
                "From Test Feed",
            ]
            con.execute(
                "UPDATE candidates SET explanation=? WHERE id IN (?, ?)",
                (json.dumps(negative_reasons), update_rec_id, update_hidden_id),
            )
            con.commit()

        upgrade_resp = client.put(
            f"/api/reading-history/{r_update}/completions/{update_comp_ids[0]}",
            json={"rating": 5},
        )
        assert upgrade_resp.status_code == 200
        assert upgrade_resp.json()["item"]["rating"] == 5

        with connect() as con:
            assert _candidate_explanation(con, update_rec_id) == ["From Test Feed"]
            assert _candidate_explanation(con, update_hidden_id) == ["From Test Feed"]


def test_completion_mutations_preserve_explanations_when_rating_unchanged_or_backed(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "completions_preserve.db"))
    with TestClient(app) as client:
        client.headers.update(authenticated_headers())
        with connect() as con:
            source_id = int(
                con.execute(
                    "INSERT INTO sources(name, url, kind, enabled) VALUES(?, ?, 'web', 1)",
                    ("Enabled Feed", "https://example.test/enabled"),
                ).lastrowid
                or 0
            )

            r_unchanged, unchanged_comp_ids = _seed_read_with_completions(
                con,
                title="Unchanged Book",
                author="Author Unchanged",
                completions=[("2025-06-01", 5.0, "Great read")],
            )
            r_backed_drop, _ = _seed_read_with_completions(
                con,
                title="Shared Title",
                author="Author Shared One",
                completions=[("2025-05-01", 5.0, "First book")],
            )
            _seed_read_with_completions(
                con,
                title="Shared Title",
                author="Author Shared Two",
                completions=[("2025-05-02", 5.0, "Second book with same title")],
            )
            r_sibling_drop, sibling_comp_ids = _seed_read_with_completions(
                con,
                title="Sibling Drop",
                author="Author Sibling",
                completions=[("2025-05-01", 5.0, "Great")],
            )
            _seed_read_with_completions(
                con,
                title="Sibling Stay",
                author="Author Sibling",
                completions=[("2025-05-02", 5.0, "Still great")],
            )

            unchanged_reasons = [
                format_positive_read_explanation("Unchanged Book"),
                "You rated a book by this author highly",
                "From Test Feed",
            ]
            unchanged_cand_id = _seed_candidate(
                con,
                source_id=source_id,
                title="Rec Unchanged",
                author="Author Unchanged",
                explanation=unchanged_reasons,
                normalized_key="rec-unchanged|author-unchanged",
            )
            backed_cand_id = _seed_candidate(
                con,
                source_id=source_id,
                title="Rec Shared",
                author="Author Shared One",
                explanation=[
                    format_positive_read_explanation("Shared Title"),
                    "You rated a book by this author highly",
                    "From Test Feed",
                ],
                normalized_key="rec-shared|author-shared-one",
            )
            sibling_cand_id = _seed_candidate(
                con,
                source_id=source_id,
                title="Rec Sibling",
                author="Author Sibling",
                explanation=[
                    format_positive_read_explanation("Sibling Drop"),
                    format_positive_read_explanation("Sibling Stay"),
                    "You rated a book by this author highly",
                    "This author has mixed ratings in your reading history",
                    "From Test Feed",
                ],
                normalized_key="rec-sibling|author-sibling",
            )
            con.commit()

        # Adding an older completion with a different rating leaves reads.rating unchanged
        older_resp = client.post(
            f"/api/reading-history/{r_unchanged}/completions",
            json={"read_at": "2022-01-01", "rating": 1, "timezone": "UTC"},
        )
        assert older_resp.status_code == 201
        older_comp_id = older_resp.json()["completion"]["id"]

        # Editing review text only leaves reads.rating unchanged
        review_resp = client.put(
            f"/api/reading-history/{r_unchanged}/completions/{unchanged_comp_ids[0]}",
            json={"review": "Updated note only"},
        )
        assert review_resp.status_code == 200

        # Deleting the older completion leaves reads.rating unchanged
        del_older_resp = client.delete(
            f"/api/reading-history/{r_unchanged}/completions/{older_comp_id}"
        )
        assert del_older_resp.status_code == 200

        # Downgrading r_backed_drop keeps the title citation backed by the second active read
        # while scrubbing the unbacked positive author citation for Author Shared One
        backed_post_resp = client.post(
            f"/api/reading-history/{r_backed_drop}/completions",
            json={"read_at": "2026-01-01", "rating": 1, "timezone": "UTC"},
        )
        assert backed_post_resp.status_code == 201

        # Downgrading r_sibling_drop scrubs Sibling Drop and pure-positive author bullet,
        # while keeping Sibling Stay and the mixed-ratings author bullet backed by Sibling Stay
        sibling_put_resp = client.put(
            f"/api/reading-history/{r_sibling_drop}/completions/{sibling_comp_ids[0]}",
            json={"rating": 1},
        )
        assert sibling_put_resp.status_code == 200

        with connect() as con:
            assert _candidate_explanation(con, unchanged_cand_id) == unchanged_reasons
            assert _candidate_explanation(con, backed_cand_id) == [
                format_positive_read_explanation("Shared Title"),
                "From Test Feed",
            ]
            assert _candidate_explanation(con, sibling_cand_id) == [
                format_positive_read_explanation("Sibling Stay"),
                "This author has mixed ratings in your reading history",
                "From Test Feed",
            ]
