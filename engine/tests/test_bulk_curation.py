from pathlib import Path

from fastapi.testclient import TestClient

from afterword_engine import main as main_module
from afterword_engine.config import settings
from afterword_engine.database import connect
from afterword_engine.main import MAX_BULK_CURATION_IDS, MAX_PERSONAL_TAGS, app
from tests.auth_helpers import authenticated_headers


def _insert_candidate(
    con,
    *,
    source_id: int,
    title: str,
    author: str,
    status: str = "saved",
    tags: str = "[]",
    shortlist_position: int | None = None,
) -> int:
    key = f"{title.lower()}::{author.lower()}"
    cursor = con.execute(
        "INSERT INTO candidates("
        "title, author, description, source_url, source_id, status, tags, shortlist_position, normalized_key"
        ") VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            title,
            author,
            f"Description for {title}",
            f"https://example.test/{title.lower().replace(' ', '-')}",
            source_id,
            status,
            tags,
            shortlist_position,
            key,
        ),
    )
    assert cursor.lastrowid is not None
    return int(cursor.lastrowid)


def _insert_read(
    con,
    *,
    title: str,
    author: str,
    source: str = "manual",
    tags: str = "[]",
    exclude_from_recommendations: int = 0,
) -> int:
    cursor = con.execute(
        "INSERT INTO reads(title, author, source, tags, exclude_from_recommendations) "
        "VALUES(?, ?, ?, ?, ?)",
        (title, author, source, tags, exclude_from_recommendations),
    )
    assert cursor.lastrowid is not None
    return int(cursor.lastrowid)


def test_recommendations_bulk_edit_tags_delta_cap_and_no_rescore(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "bulk_rec_tags.db"))
    monkeypatch.setattr(settings, "backup_dir", "")

    cache_clear_calls: list[str] = []
    score_jobs: list[str] = []
    monkeypatch.setattr(
        main_module,
        "clear_llm_rerank_cache",
        lambda profile_id: cache_clear_calls.append(profile_id),
    )
    monkeypatch.setattr(
        main_module,
        "enqueue_followup_job",
        lambda job_type: (score_jobs.append(job_type), f"job-{len(score_jobs)}")[1],
    )

    with TestClient(app) as client:
        headers = authenticated_headers()
        with connect() as con:
            con.execute("DELETE FROM jobs")
            source_id = int(con.execute("SELECT id FROM sources LIMIT 1").fetchone()["id"])
            c1 = _insert_candidate(
                con,
                source_id=source_id,
                title="Piranesi",
                author="Susanna Clarke",
                tags='["existing", "old-tag"]',
            )
            nineteen_tags = [f"t{i}" for i in range(1, MAX_PERSONAL_TAGS)]
            c2 = _insert_candidate(
                con,
                source_id=source_id,
                title="Hyperion",
                author="Dan Simmons",
                tags=main_module.json.dumps(nineteen_tags),
            )
            con.commit()

        res = client.post(
            "/api/recommendations/bulk-edit",
            json={
                "ids": [c1, c2, 999999],
                "add_tags": ["  Summer   Reads ", "summer reads", "2026"],
                "remove_tags": ["OLD-TAG"],
            },
            headers=headers,
        )
        assert res.status_code == 200, res.text
        data = res.json()
        assert data["updated"] == 2
        assert data["skipped"] == 1
        assert data["capped_count"] == 1
        assert data["job_id"] is None
        assert data["decisions"] == []
        assert cache_clear_calls == []
        assert score_jobs == []

        by_id = {item["id"]: item for item in data["items"]}
        assert by_id[c1]["tags"] == ["existing", "Summer Reads", "2026"]
        assert by_id[c1]["previous_tags"] == ["existing", "old-tag"]
        assert by_id[c1]["capped_tags"] == []

        # c2 started with 19 tags -> "Summer Reads" fits (20th), "2026" is capped
        assert len(by_id[c2]["tags"]) == MAX_PERSONAL_TAGS
        assert "Summer Reads" in by_id[c2]["tags"]
        assert "2026" not in by_id[c2]["tags"]
        assert by_id[c2]["capped_tags"] == ["2026"]
        assert by_id[c2]["previous_tags"] == nineteen_tags

        # Undo via restore_items restores exact prior tags in one call
        undo_res = client.post(
            "/api/recommendations/bulk-edit",
            json={
                "restore_items": [
                    {"id": c1, "tags": by_id[c1]["previous_tags"]},
                    {"id": c2, "tags": by_id[c2]["previous_tags"]},
                ]
            },
            headers=headers,
        )
        assert undo_res.status_code == 200, undo_res.text
        undo_data = undo_res.json()
        assert undo_data["job_id"] is None
        with connect() as con:
            r1 = con.execute("SELECT tags FROM candidates WHERE id=?", (c1,)).fetchone()
            r2 = con.execute("SELECT tags FROM candidates WHERE id=?", (c2,)).fetchone()
        assert main_module.json.loads(r1["tags"]) == ["existing", "old-tag"]
        assert main_module.json.loads(r2["tags"]) == nineteen_tags


def test_recommendations_bulk_remove_from_shortlist_compacts_positions_and_undo(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "bulk_rec_remove.db"))
    monkeypatch.setattr(settings, "backup_dir", "")

    with TestClient(app) as client:
        headers = authenticated_headers()
        with connect() as con:
            source_id = int(con.execute("SELECT id FROM sources LIMIT 1").fetchone()["id"])
            c1 = _insert_candidate(
                con,
                source_id=source_id,
                title="Book One",
                author="Author A",
                status="saved",
                shortlist_position=1,
            )
            c2 = _insert_candidate(
                con,
                source_id=source_id,
                title="Book Two",
                author="Author B",
                status="imported",
                shortlist_position=2,
            )
            c3 = _insert_candidate(
                con,
                source_id=source_id,
                title="Book Three",
                author="Author C",
                status="saved",
                shortlist_position=3,
            )
            c4 = _insert_candidate(
                con,
                source_id=source_id,
                title="Book Four",
                author="Author D",
                status="saved",
                shortlist_position=4,
            )
            con.commit()

        res = client.post(
            "/api/recommendations/bulk-edit",
            json={"ids": [c1, c3], "remove_from_shortlist": True},
            headers=headers,
        )
        assert res.status_code == 200, res.text
        data = res.json()
        assert data["updated"] == 2
        assert data["job_id"] is None
        assert len(data["decisions"]) == 2
        assert data["positions"] == [
            {"id": c2, "shortlist_position": 1},
            {"id": c4, "shortlist_position": 2},
        ]

        with connect() as con:
            rows = {
                int(r["id"]): (r["status"], r["shortlist_position"])
                for r in con.execute(
                    "SELECT id, status, shortlist_position FROM candidates WHERE id IN (?,?,?,?)",
                    (c1, c2, c3, c4),
                ).fetchall()
            }
            fb_rows = con.execute(
                "SELECT candidate_id, action, previous_status, previous_shortlist_position FROM feedback WHERE candidate_id IN (?,?)",
                (c1, c3),
            ).fetchall()

        assert rows[c1][0] in {"recommended", "new"}
        assert rows[c1][1] is None
        assert rows[c3][0] in {"recommended", "new"}
        assert rows[c3][1] is None
        assert rows[c2] == ("imported", 1)
        assert rows[c4] == ("saved", 2)
        assert {
            (
                int(r["candidate_id"]),
                r["action"],
                r["previous_status"],
                r["previous_shortlist_position"],
            )
            for r in fb_rows
        } == {
            (c1, "restore", "saved", 1),
            (c3, "restore", "saved", 3),
        }

        # Undo via existing /api/recommendations/bulk-undo restores shortlist status and original custom ranks
        undo_res = client.post(
            "/api/recommendations/bulk-undo",
            json={"decisions": data["decisions"]},
            headers=headers,
        )
        assert undo_res.status_code == 200, undo_res.text
        undo_body = undo_res.json()
        assert undo_body["positions"] == [
            {"id": c1, "shortlist_position": 1},
            {"id": c2, "shortlist_position": 2},
            {"id": c3, "shortlist_position": 3},
            {"id": c4, "shortlist_position": 4},
        ]
        with connect() as con:
            restored = {
                int(r["id"]): (r["status"], r["shortlist_position"])
                for r in con.execute(
                    "SELECT id, status, shortlist_position FROM candidates WHERE id IN (?,?,?,?)",
                    (c1, c2, c3, c4),
                ).fetchall()
            }
        assert restored == {
            c1: ("saved", 1),
            c2: ("imported", 2),
            c3: ("saved", 3),
            c4: ("saved", 4),
        }


def test_recommendations_bulk_remove_and_undo_nonadjacent_ranked_books_in_reverse_order(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "bulk_rec_reverse_rank_undo.db"))
    monkeypatch.setattr(settings, "backup_dir", "")

    with TestClient(app) as client:
        headers = authenticated_headers()
        with connect() as con:
            source_id = int(con.execute("SELECT id FROM sources LIMIT 1").fetchone()["id"])
            c1 = _insert_candidate(
                con,
                source_id=source_id,
                title="Rank One",
                author="Author One",
                status="saved",
                shortlist_position=1,
            )
            c2 = _insert_candidate(
                con,
                source_id=source_id,
                title="Rank Two",
                author="Author Two",
                status="imported",
                shortlist_position=2,
            )
            c3 = _insert_candidate(
                con,
                source_id=source_id,
                title="Rank Three",
                author="Author Three",
                status="saved",
                shortlist_position=3,
            )
            c4 = _insert_candidate(
                con,
                source_id=source_id,
                title="Rank Four",
                author="Author Four",
                status="saved",
                shortlist_position=4,
            )
            c5 = _insert_candidate(
                con,
                source_id=source_id,
                title="Rank Five",
                author="Author Five",
                status="saved",
                shortlist_position=5,
            )
            con.commit()

        # Remove nonadjacent ranked books (#4 and #2) in reverse selection order
        res = client.post(
            "/api/recommendations/bulk-edit",
            json={"ids": [c4, c2], "remove_from_shortlist": True},
            headers=headers,
        )
        assert res.status_code == 200, res.text
        data = res.json()
        assert data["updated"] == 2
        assert [d["id"] for d in data["decisions"]] == [c4, c2]
        assert data["positions"] == [
            {"id": c1, "shortlist_position": 1},
            {"id": c3, "shortlist_position": 2},
            {"id": c5, "shortlist_position": 3},
        ]
        items_by_id = {item["id"]: item for item in data["items"]}
        assert items_by_id[c4]["shortlist_position"] is None
        assert items_by_id[c4]["previous_shortlist_position"] == 4
        assert items_by_id[c2]["shortlist_position"] is None
        assert items_by_id[c2]["previous_shortlist_position"] == 2

        with connect() as con:
            fb_rows = {
                int(r["candidate_id"]): (
                    r["action"],
                    r["previous_status"],
                    r["previous_shortlist_position"],
                )
                for r in con.execute(
                    "SELECT candidate_id, action, previous_status, previous_shortlist_position "
                    "FROM feedback WHERE candidate_id IN (?,?)",
                    (c4, c2),
                ).fetchall()
            }
            compacted = {
                int(r["id"]): (r["status"], r["shortlist_position"])
                for r in con.execute(
                    "SELECT id, status, shortlist_position FROM candidates WHERE id IN (?,?,?,?,?)",
                    (c1, c2, c3, c4, c5),
                ).fetchall()
            }
        assert fb_rows == {
            c4: ("restore", "saved", 4),
            c2: ("restore", "imported", 2),
        }
        assert compacted[c1] == ("saved", 1)
        assert compacted[c2][1] is None
        assert compacted[c3] == ("saved", 2)
        assert compacted[c4][1] is None
        assert compacted[c5] == ("saved", 3)

        # Undo in reverse selection order (#4 decision before #2 decision)
        undo_res = client.post(
            "/api/recommendations/bulk-undo",
            json={"decisions": data["decisions"]},
            headers=headers,
        )
        assert undo_res.status_code == 200, undo_res.text
        undo_body = undo_res.json()
        assert undo_body["undone"] == 2
        assert undo_body["positions"] == [
            {"id": c1, "shortlist_position": 1},
            {"id": c2, "shortlist_position": 2},
            {"id": c3, "shortlist_position": 3},
            {"id": c4, "shortlist_position": 4},
            {"id": c5, "shortlist_position": 5},
        ]
        undo_items_by_id = {item["id"]: item for item in undo_body["items"]}
        assert undo_items_by_id[c2] == {
            "id": c2,
            "status": "imported",
            "shortlist_position": 2,
        }
        assert undo_items_by_id[c4] == {
            "id": c4,
            "status": "saved",
            "shortlist_position": 4,
        }

        with connect() as con:
            restored = {
                int(r["id"]): (r["status"], r["shortlist_position"])
                for r in con.execute(
                    "SELECT id, status, shortlist_position FROM candidates WHERE id IN (?,?,?,?,?)",
                    (c1, c2, c3, c4, c5),
                ).fetchall()
            }
        assert restored == {
            c1: ("saved", 1),
            c2: ("imported", 2),
            c3: ("saved", 3),
            c4: ("saved", 4),
            c5: ("saved", 5),
        }


def test_reading_history_bulk_edit_tags_exclusion_single_score_job_and_undo(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "bulk_history.db"))
    monkeypatch.setattr(settings, "backup_dir", "")

    cache_clear_calls: list[str] = []
    score_jobs: list[str] = []
    monkeypatch.setattr(
        main_module,
        "clear_llm_rerank_cache",
        lambda profile_id: cache_clear_calls.append(profile_id),
    )
    monkeypatch.setattr(
        main_module,
        "enqueue_followup_job",
        lambda job_type: (score_jobs.append(job_type), f"score-job-{len(score_jobs)}")[1],
    )

    with TestClient(app) as client:
        headers = authenticated_headers()
        with connect() as con:
            r1 = _insert_read(
                con,
                title="Designing Data-Intensive Applications",
                author="Martin Kleppmann",
                tags='["systems"]',
                exclude_from_recommendations=0,
            )
            r2 = _insert_read(
                con,
                title="Operating Systems",
                author="Remzi Arpaci-Dusseau",
                tags='["systems", "old"]',
                exclude_from_recommendations=1,
            )
            r3 = _insert_read(
                con,
                title="Compilers",
                author="Alfred Aho",
                tags="[]",
                exclude_from_recommendations=0,
            )
            con.commit()

        # 1. Tag-only bulk edit: no scoring job, no cache clear
        tag_res = client.post(
            "/api/reading-history/bulk-edit",
            json={
                "ids": [r1, r2, r3],
                "add_tags": ["  technical  ", "TECHNICAL"],
                "remove_tags": ["OLD"],
            },
            headers=headers,
        )
        assert tag_res.status_code == 200, tag_res.text
        tag_data = tag_res.json()
        assert tag_data["updated"] == 3
        assert tag_data["job_id"] is None
        assert tag_data["exclusion_changed_count"] == 0
        assert cache_clear_calls == []
        assert score_jobs == []

        by_id = {item["id"]: item for item in tag_data["items"]}
        assert by_id[r1]["tags"] == ["systems", "technical"]
        assert by_id[r2]["tags"] == ["systems", "technical"]
        assert by_id[r3]["tags"] == ["technical"]

        # 2. Exclusion bulk edit across 3 reads (2 actually change, r2 already excluded):
        #    exactly ONE cache clear and ONE score job
        excl_res = client.post(
            "/api/reading-history/bulk-edit",
            json={
                "ids": [r1, r2, r3],
                "exclude_from_recommendations": True,
            },
            headers=headers,
        )
        assert excl_res.status_code == 200, excl_res.text
        excl_data = excl_res.json()
        assert excl_data["updated"] == 2
        assert excl_data["exclusion_changed_count"] == 2
        assert excl_data["job_id"] == "score-job-1"
        assert len(cache_clear_calls) == 1
        assert score_jobs == ["score"]

        # 3. No-op exclusion (all already excluded): 0 score jobs, job_id is None
        noop_res = client.post(
            "/api/reading-history/bulk-edit",
            json={
                "ids": [r1, r2, r3],
                "exclude_from_recommendations": True,
            },
            headers=headers,
        )
        assert noop_res.status_code == 200, noop_res.text
        noop_data = noop_res.json()
        assert noop_data["updated"] == 0
        assert noop_data["exclusion_changed_count"] == 0
        assert noop_data["job_id"] is None
        assert len(cache_clear_calls) == 1
        assert score_jobs == ["score"]

        # 4. Undo exclusion via restore_items restores exact prior flags (r2 stays excluded!)
        undo_res = client.post(
            "/api/reading-history/bulk-edit",
            json={
                "restore_items": [
                    {
                        "id": item["id"],
                        "tags": item["previous_tags"],
                        "exclude_from_recommendations": item["previous_excluded"],
                    }
                    for item in excl_data["items"]
                ]
            },
            headers=headers,
        )
        assert undo_res.status_code == 200, undo_res.text
        undo_data = undo_res.json()
        assert undo_data["exclusion_changed_count"] == 2
        assert undo_data["job_id"] == "score-job-2"
        assert len(score_jobs) == 2

        with connect() as con:
            excl_rows = {
                int(r["id"]): bool(r["exclude_from_recommendations"])
                for r in con.execute(
                    "SELECT id, exclude_from_recommendations FROM reads WHERE id IN (?,?,?)",
                    (r1, r2, r3),
                ).fetchall()
            }
        assert excl_rows == {r1: False, r2: True, r3: False}


def test_bulk_edit_rejects_over_100_ids_and_is_atomic(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "bulk_cap_atomic.db"))
    monkeypatch.setattr(settings, "backup_dir", "")

    with TestClient(app) as client:
        headers = authenticated_headers()
        over_cap = list(range(1, MAX_BULK_CURATION_IDS + 2))
        assert (
            client.post(
                "/api/recommendations/bulk-edit",
                json={"ids": over_cap, "add_tags": ["summer"]},
                headers=headers,
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/reading-history/bulk-edit",
                json={"ids": over_cap, "add_tags": ["technical"]},
                headers=headers,
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/recommendations/bulk-edit",
                json={"ids": [1]},
                headers=headers,
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/api/reading-history/bulk-edit",
                json={"ids": [1]},
                headers=headers,
            ).status_code
            == 400
        )

        # Transaction atomicity: if an error happens mid-transaction in remove_from_shortlist,
        # earlier candidate updates in the same batch roll back cleanly.
        with connect() as con:
            source_id = int(con.execute("SELECT id FROM sources LIMIT 1").fetchone()["id"])
            c1 = _insert_candidate(
                con,
                source_id=source_id,
                title="Atomic One",
                author="Author X",
                status="saved",
                tags='["keep"]',
            )
            c2 = _insert_candidate(
                con,
                source_id=source_id,
                title="Atomic Two",
                author="Author Y",
                status="saved",
                tags='["keep"]',
            )
            con.commit()

        call_count = 0
        original_record_event = main_module.record_event_in_connection

        def fail_on_second(*args, **kwargs):
            nonlocal call_count
            call_count += 1
            if call_count == 2:
                raise ValueError("simulated event failure")
            return original_record_event(*args, **kwargs)

        monkeypatch.setattr(main_module, "record_event_in_connection", fail_on_second)
        fail_res = client.post(
            "/api/recommendations/bulk-edit",
            json={"ids": [c1, c2], "add_tags": ["new-tag"], "remove_from_shortlist": True},
            headers=headers,
        )
        assert fail_res.status_code == 400

        with connect() as con:
            rows = {
                int(r["id"]): (r["status"], main_module.json.loads(r["tags"]))
                for r in con.execute(
                    "SELECT id, status, tags FROM candidates WHERE id IN (?,?)",
                    (c1, c2),
                ).fetchall()
            }
        # Both c1 and c2 must still be saved with their original tags
        assert rows == {c1: ("saved", ["keep"]), c2: ("saved", ["keep"])}
