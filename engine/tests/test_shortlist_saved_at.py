from __future__ import annotations

from datetime import datetime
from fastapi.testclient import TestClient

from afterword_engine import database, main
from auth_helpers import authenticated_headers


def _insert_candidate(
    con,
    *,
    title: str,
    author: str,
    status: str,
    score: float = 88.0,
    created_at: str = "2025-01-10 08:00:00",
    updated_at: str = "2025-02-10 09:30:00",
) -> int:
    normalized_key = f"{title.lower()}::{author.lower()}"
    cur = con.execute(
        """
        INSERT INTO candidates (
            title, author, description, cover_url, source_url, source_id,
            release_date, date_kind, genres, score, explanation, status,
            normalized_key, created_at, updated_at
        ) VALUES (?, ?, '', '', '', 1, '2024-01-01', 'published', '["Science Fiction"]', ?, '[]', ?, ?, ?, ?)
        """,
        (title, author, score, status, normalized_key, created_at, updated_at),
    )
    return int(cur.lastrowid)


def test_saved_at_projection_and_undone_feedback_exclusion():
    with TestClient(main.app) as client:
        headers = authenticated_headers()
        with database.connect() as con:
            # 1. Saved book with an older active save and a newer UNDONE save -> should use the active save
            cand_undone = _insert_candidate(
                con,
                title="Left Hand Test",
                author="Ursula K. Le Guin",
                status="saved",
                created_at="2025-01-01 00:00:00",
                updated_at="2025-01-05 00:00:00",
            )
            con.execute(
                "INSERT INTO feedback (candidate_id, action, created_at) VALUES (?, 'save', ?)",
                (cand_undone, "2025-03-01 10:15:00"),
            )
            con.execute(
                "INSERT INTO feedback (candidate_id, action, created_at, undone_at) VALUES (?, 'save', ?, ?)",
                (cand_undone, "2025-09-01 12:00:00", "2025-09-01T12:05:00Z"),
            )

            # 2. Saved book whose only save row was undone -> falls back to c.created_at,
            #    not c.updated_at (later edits such as note saves must not move it)
            cand_fallback_updated = _insert_candidate(
                con,
                title="Piranesi Test",
                author="Susanna Clarke",
                status="saved",
                created_at="2025-01-02 00:00:00",
                updated_at="2025-04-12 14:20:00",
            )
            con.execute(
                "INSERT INTO feedback (candidate_id, action, created_at, undone_at) VALUES (?, 'save', ?, ?)",
                (cand_fallback_updated, "2025-10-01 00:00:00", "2025-10-01T00:05:00Z"),
            )

            # 3. Imported book with no save feedback -> falls back to c.created_at
            cand_imported = _insert_candidate(
                con,
                title="Station Eleven Test",
                author="Emily St. John Mandel",
                status="imported",
                created_at="2025-05-20 16:45:00",
                updated_at="",
            )

            # 4. Recommended book -> saved_at should be None
            cand_recommended = _insert_candidate(
                con,
                title="Recommended Only Test",
                author="Ada Palmer",
                status="recommended",
                created_at="2025-06-01 00:00:00",
                updated_at="2025-06-02 00:00:00",
            )
            con.commit()

        saved_resp = client.get("/api/recommendations?status=saved", headers=headers)
        assert saved_resp.status_code == 200
        saved_by_id = {item["id"]: item for item in saved_resp.json()}

        assert saved_by_id[cand_undone]["saved_at"] == "2025-03-01T10:15:00Z"
        assert saved_by_id[cand_fallback_updated]["saved_at"] == "2025-01-02T00:00:00Z"
        assert saved_by_id[cand_imported]["saved_at"] == "2025-05-20T16:45:00Z"

        for cid in (cand_undone, cand_fallback_updated, cand_imported):
            parsed = datetime.fromisoformat(saved_by_id[cid]["saved_at"])
            assert parsed.tzinfo is not None

        overview_resp = client.get("/api/overview", headers=headers)
        assert overview_resp.status_code == 200
        overview_recs = {item["id"]: item for item in overview_resp.json()["recommendations"]}
        assert overview_recs[cand_undone]["saved_at"] == "2025-03-01T10:15:00Z"
        assert overview_recs[cand_fallback_updated]["saved_at"] == "2025-01-02T00:00:00Z"
        assert overview_recs[cand_imported]["saved_at"] == "2025-05-20T16:45:00Z"
        if cand_recommended in overview_recs:
            assert overview_recs[cand_recommended].get("saved_at") is None
