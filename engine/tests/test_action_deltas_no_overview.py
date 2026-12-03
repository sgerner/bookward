"""Regression tests for action state deltas and zero-overview mutation paths."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from auth_helpers import authenticated_headers
from afterword_engine import profiles
from afterword_engine.config import settings
from afterword_engine.database import connect, initialize, normalize_key, transaction
from afterword_engine.main import app


def _seed_candidate(
    con,
    *,
    title: str,
    author: str,
    score: float,
    source_id: int,
    status: str = "recommended",
) -> int:
    cid = con.execute(
        "INSERT INTO candidates(title,author,description,genres,score,status,source_id,normalized_key) "
        "VALUES(?,?,?,?,?,?,?,?)",
        (
            title,
            author,
            f"Synopsis for {title}",
            json.dumps(["Science fiction"]),
            score,
            status,
            source_id,
            normalize_key(title, author),
        ),
    ).lastrowid
    con.execute(
        "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.85,"
        "metadata_confidence=0.8 WHERE candidate_id=?",
        (cid,),
    )
    return int(cid)


def _run_and_evidence_totals() -> tuple[int, int]:
    with connect() as con:
        run_count = int(
            con.execute("SELECT COUNT(*) FROM recommendation_runs").fetchone()[0]
        )
        snapshot_bytes = int(
            con.execute(
                "SELECT COALESCE(SUM(OCTET_LENGTH(payload)), 0) FROM recommendation_run_evidence"
            ).fetchone()[0]
        )
    return run_count, snapshot_bytes


def test_mutations_return_safe_deltas_and_do_not_grow_recommendation_runs(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr(settings, "db", str(tmp_path / "deltas.db"))
    monkeypatch.setattr(settings, "backup_dir", str(tmp_path / "backups"))
    initialize()
    profiles.initialize_auth()

    with transaction() as con:
        default_source_id = int(
            con.execute("SELECT id FROM sources WHERE is_default=1 LIMIT 1").fetchone()[0]
        )
        owning_source_id = int(
            con.execute(
                "INSERT INTO sources(name,url,enabled,kind,is_default,lifecycle,filters) "
                "VALUES(?,?,?,?,?,?,?)",
                (
                    "Owning Feed",
                    "http://127.0.0.1:8123/owning.xml",
                    1,
                    "web",
                    0,
                    "permanent",
                    json.dumps({"include_genres": [], "exclude_genres": []}),
                ),
            ).lastrowid
        )
        empty_source_id = int(
            con.execute(
                "INSERT INTO sources(name,url,enabled,kind,is_default,lifecycle,filters) "
                "VALUES(?,?,?,?,?,?,?)",
                (
                    "Empty Feed",
                    "http://127.0.0.1:8123/empty.xml",
                    1,
                    "web",
                    0,
                    "permanent",
                    json.dumps({"include_genres": [], "exclude_genres": []}),
                ),
            ).lastrowid
        )
        c1 = _seed_candidate(
            con, title="Book Alpha", author="Author One", score=92.0, source_id=default_source_id
        )
        c2 = _seed_candidate(
            con, title="Book Beta", author="Author Two", score=89.0, source_id=default_source_id
        )
        c3 = _seed_candidate(
            con, title="Book Gamma", author="Author Three", score=86.0, source_id=owning_source_id
        )

    headers = authenticated_headers()
    with TestClient(app) as client:
        # 1. Initial load calls /api/overview exactly once and records one recommendation run.
        overview_res = client.get(
            "/api/overview?recommendation_limit=24&decision_limit=24",
            headers=headers,
        )
        assert overview_res.status_code == 200
        overview_body = overview_res.json()
        run_id = overview_body["recommendation_run_id"]
        assert run_id
        assert overview_body["jobs"] == {
            "active": False,
            "source_ids": [],
            "sync": False,
            "score": False,
            "job_ids": [],
            "entries": [],
        }

        baseline_runs, baseline_bytes = _run_and_evidence_totals()
        assert baseline_runs == 1
        assert baseline_bytes > 0

        # 2. Triage, undo, bulk shortlist, and mark read return state deltas without creating runs.
        fb = client.post(
            f"/api/recommendations/{c1}/feedback",
            json={"action": "save", "run_id": run_id},
            headers=headers,
        )
        assert fb.status_code == 200
        fb_body = fb.json()
        assert fb_body["status"] == "saved"
        assert isinstance(fb_body["decision_id"], int)

        undo = client.post(
            f"/api/recommendations/{c1}/undo",
            json={"decision_id": fb_body["decision_id"]},
            headers=headers,
        )
        assert undo.status_code == 200
        assert undo.json() == {"id": c1, "status": "recommended"}

        bulk = client.post(
            "/api/recommendations/bulk-feedback",
            json={"ids": [c1, c2], "action": "save", "run_id": run_id},
            headers=headers,
        )
        assert bulk.status_code == 200
        assert bulk.json()["updated"] == 2

        read_res = client.post(
            f"/api/recommendations/{c2}/read",
            json={"rating": 5, "read_at": "2026-11-20"},
            headers=headers,
        )
        assert read_res.status_code == 200
        read_body = read_res.json()
        assert read_body["id"] == c2
        assert read_body["status"] == "read"
        assert isinstance(read_body["read_id"], int)
        assert read_body["title"] == "Book Beta"
        assert read_body["author"] == "Author Two"
        assert read_body["rating"] == 5
        assert read_body["read_at"] == "2026-11-20"
        assert read_body["already_present"] is False

        # 3. API token create + revoke return non-secret metadata in deltas; raw secret only once on create.
        tok_create = client.post(
            "/api/settings/api-tokens",
            json={"name": "Reader CLI"},
            headers=headers,
        )
        assert tok_create.status_code == 200
        tok_body = tok_create.json()
        raw_secret = tok_body["token"]
        assert raw_secret.startswith("bkw_")
        assert isinstance(tok_body["id"], int)
        assert tok_body["name"] == "Reader CLI"
        assert tok_body["token_prefix"]

        tok_revoke = client.delete(
            f"/api/settings/api-tokens/{tok_body['id']}",
            headers=headers,
        )
        assert tok_revoke.status_code == 200
        revoked_body = tok_revoke.json()
        assert revoked_body["revoked"] is True
        assert revoked_body["id"] == tok_body["id"]
        assert isinstance(revoked_body["tokens"], list)
        assert raw_secret not in json.dumps(revoked_body)

        # 4. Settings save returns boolean *_set flags and never echoes raw API keys.
        monkeypatch.setattr("afterword_engine.main.validate_service_url", lambda u, *_a, **_k: u)
        settings_res = client.put(
            "/api/settings",
            json={
                "embedding_backend": "local",
                "embedding_model": "hashing-768",
                "embedding_url": "",
                "embedding_api_key": "super-secret-embed-key",
            },
            headers=headers,
        )
        assert settings_res.status_code == 200
        settings_body = settings_res.json()
        assert settings_body["settings"]["embedding_api_key_set"] is True
        assert "super-secret-embed-key" not in json.dumps(settings_body)

        # 5. Source toggle distinguishes non-owning vs candidate-owning source disables.
        non_owning_toggle = client.put(
            f"/api/sources/{empty_source_id}/toggle",
            json={},
            headers=headers,
        )
        assert non_owning_toggle.status_code == 200
        non_owning_body = non_owning_toggle.json()
        assert non_owning_body["enabled"] == 0
        assert non_owning_body["demoted_candidates"] == 0
        assert non_owning_body["affected_recommended"] == 0
        assert non_owning_body["source"]["id"] == empty_source_id

        owning_toggle = client.put(
            f"/api/sources/{owning_source_id}/toggle",
            json={},
            headers=headers,
        )
        assert owning_toggle.status_code == 200
        owning_body = owning_toggle.json()
        assert owning_body["enabled"] == 0
        assert owning_body["demoted_candidates"] >= 1
        assert owning_body["affected_recommended"] >= 1
        assert owning_body["source"]["id"] == owning_source_id

        # 6. Storage compact returns updated backup status summary.
        compact_res = client.post("/api/backups/compact", json={}, headers=headers)
        assert compact_res.status_code == 200
        assert "live_size_bytes" in compact_res.json()["status"]

        # 7. Terminal source:<id> jobs enrich GET /api/jobs/{id} with serialized source deltas without overview runs.
        failed_job_id = "99999999-8888-4777-8666-555555555555"
        with transaction() as con:
            con.execute(
                "UPDATE sources SET last_status='error:Feed unavailable', last_attempted_at='2026-12-02T12:00:00Z' WHERE id=?",
                (empty_source_id,),
            )
            con.execute(
                "INSERT INTO jobs(id,kind,status,error,finished_at) VALUES(?,?, 'failed', 'Feed unavailable', '2026-12-02T12:00:00Z')",
                (failed_job_id, f"source:{empty_source_id}"),
            )
        job_res = client.get(f"/api/jobs/{failed_job_id}", headers=headers)
        assert job_res.status_code == 200
        job_result = json.loads(job_res.json()["result"])
        assert job_result["source_id"] == empty_source_id
        assert job_result["source"]["id"] == empty_source_id
        assert job_result["source"]["last_status"] == "error:Feed unavailable"

        # 8. None of these mutations triggered an overview rerank or persisted new run evidence!
        after_runs, after_bytes = _run_and_evidence_totals()
        assert after_runs == baseline_runs
        assert after_bytes == baseline_bytes

        # 9. Active queued/running jobs are surfaced in overview["jobs"] for single-path client hydration.
        active_source_job_id = "11111111-2222-4333-8444-555555555555"
        with transaction() as con:
            con.execute(
                "INSERT INTO jobs(id,kind,status) VALUES(?, ?, 'running')",
                (active_source_job_id, f"source:{empty_source_id}"),
            )
        active_overview = client.get(
            "/api/overview?recommendation_limit=24&decision_limit=24",
            headers=headers,
        )
        assert active_overview.status_code == 200
        active_jobs = active_overview.json()["jobs"]
        queued_score_job_id = read_body["job_id"]
        assert active_jobs == {
            "active": True,
            "source_ids": [empty_source_id],
            "sync": False,
            "score": True,
            "job_ids": [queued_score_job_id, active_source_job_id],
            "entries": [
                {"id": queued_score_job_id, "kind": "score"},
                {"id": active_source_job_id, "kind": f"source:{empty_source_id}"},
            ],
        }
