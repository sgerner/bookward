from pathlib import Path

from fastapi.testclient import TestClient

from afterword_engine import main as main_module
from afterword_engine.config import settings
from afterword_engine.database import connect
from afterword_engine.main import MAX_BULK_CURATION_IDS, app
from tests.auth_helpers import authenticated_headers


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
        lambda job_type, connection=None: (score_jobs.append(job_type), f"score-job-{len(score_jobs)}")[1],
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


def test_bulk_edit_rejects_over_100_ids_and_empty_edits(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "bulk_cap_atomic.db"))
    monkeypatch.setattr(settings, "backup_dir", "")

    with TestClient(app) as client:
        headers = authenticated_headers()
        over_cap = list(range(1, MAX_BULK_CURATION_IDS + 2))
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
                "/api/reading-history/bulk-edit",
                json={"ids": [1]},
                headers=headers,
            ).status_code
            == 400
        )
