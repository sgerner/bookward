from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from auth_helpers import authenticated_headers

from afterword_engine import profiles
from afterword_engine.config import settings
from afterword_engine.database import initialize, transaction
from afterword_engine.main import app


@pytest.fixture()
def database(tmp_path: Path):
    settings.db = str(tmp_path / "overview-jobs.db")
    initialize(seed_demo=False)
    profiles.initialize_auth()
    return settings.db


def _auth_headers() -> dict[str, str]:
    return authenticated_headers()


def test_overview_payload_exposes_active_source_sync_and_score_jobs_until_settled(
    database,
):
    with transaction() as con:
        con.executemany(
            "INSERT INTO jobs(id, kind, status) VALUES(?, ?, ?)",
            [
                ("job-src-11", "source:11", "running"),
                ("job-src-5", "source:5", "queued"),
                ("job-sync", "sync_due", "queued"),
                ("job-score", "score", "running"),
                ("job-quality", "candidate_quality_recovery", "running"),
                ("job-digest", "digest", "running"),
                ("job-done", "source:99", "complete"),
                ("job-failed", "sync", "failed"),
            ],
        )

    with TestClient(app, headers=_auth_headers()) as client:
        for query in ("", "?view=sources", "?view=discover"):
            active_overview = client.get(f"/api/overview{query}").json()
            assert active_overview["preparation"] == {
                "active": True,
                "scanning": True,
                "scoring": True,
            }
            assert active_overview["jobs"]["active"] is True
            assert active_overview["jobs"]["source_ids"] == [5, 11]
            assert active_overview["jobs"]["sync"] is True
            assert active_overview["jobs"]["score"] is True
            assert set(active_overview["jobs"]["job_ids"]) == {
                "job-src-11",
                "job-src-5",
                "job-sync",
                "job-score",
                "job-quality",
            }
            assert len(active_overview["jobs"]["job_ids"]) == 5

        with transaction() as con:
            con.execute(
                "UPDATE jobs SET status='complete' WHERE status IN ('queued', 'running')"
            )

        settled_overview = client.get("/api/overview?view=sources").json()
        assert settled_overview["jobs"] == {
            "active": False,
            "source_ids": [],
            "sync": False,
            "score": False,
            "job_ids": [],
        }
