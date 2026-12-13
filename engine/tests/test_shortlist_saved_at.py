from __future__ import annotations

from datetime import datetime
import httpx
import respx
from fastapi.testclient import TestClient

from afterword_engine import database, main
from afterword_engine.secrets import seal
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


def test_saved_at_projection_uses_earliest_completed_librarr_import_and_ignores_incomplete():
    with TestClient(main.app) as client:
        headers = authenticated_headers()
        with database.connect() as con:
            # 1. Imported book with earlier pending/failed attempts and two completed formats ->
            #    uses the earliest COMPLETED librarr_imports timestamp.
            cand_multi_format = _insert_candidate(
                con,
                title="Multi Format Librarr",
                author="Becky Chambers",
                status="imported",
                created_at="2025-01-01 00:00:00",
                updated_at="2025-12-01 00:00:00",
            )
            con.execute(
                "INSERT INTO librarr_imports (candidate_id, idempotency_key, status, created_at, updated_at) "
                "VALUES (?, 'mf-failed', 'failed', '2025-02-01 08:00:00', '2025-02-01 08:00:00')",
                (cand_multi_format,),
            )
            con.execute(
                "INSERT INTO librarr_imports (candidate_id, idempotency_key, status, created_at, updated_at) "
                "VALUES (?, 'mf-pending', 'pending', '2025-02-02 08:00:00', '2025-02-02 08:00:00')",
                (cand_multi_format,),
            )
            con.execute(
                "INSERT INTO librarr_imports (candidate_id, idempotency_key, status, created_at, updated_at) "
                "VALUES (?, 'mf-ebook', 'complete', '2025-04-10 11:00:00', '2025-04-10 11:30:00')",
                (cand_multi_format,),
            )
            con.execute(
                "INSERT INTO librarr_imports (candidate_id, idempotency_key, status, created_at, updated_at) "
                "VALUES (?, 'mf-audio', 'complete', '2025-06-15 14:00:00', '2025-06-15 14:00:00')",
                (cand_multi_format,),
            )

            # 2. Imported book with prior active save feedback AND a newer completed librarr_imports row ->
            #    retains the active save feedback timestamp.
            cand_prior_save = _insert_candidate(
                con,
                title="Prior Save Librarr",
                author="Martha Wells",
                status="imported",
                created_at="2025-01-05 00:00:00",
                updated_at="2025-08-01 00:00:00",
            )
            con.execute(
                "INSERT INTO feedback (candidate_id, action, created_at) VALUES (?, 'save', ?)",
                (cand_prior_save, "2025-03-05 09:00:00"),
            )
            con.execute(
                "INSERT INTO librarr_imports (candidate_id, idempotency_key, status, created_at, updated_at) "
                "VALUES (?, 'ps-ebook', 'complete', '2025-07-01 10:00:00', '2025-07-01 10:00:00')",
                (cand_prior_save,),
            )

            # 3. Imported book with only incomplete librarr_imports rows -> falls back to candidates.created_at.
            cand_incomplete_only = _insert_candidate(
                con,
                title="Incomplete Only Librarr",
                author="N. K. Jemisin",
                status="imported",
                created_at="2025-01-20 06:30:00",
                updated_at="2025-09-01 00:00:00",
            )
            con.execute(
                "INSERT INTO librarr_imports (candidate_id, idempotency_key, status, created_at, updated_at) "
                "VALUES (?, 'io-failed', 'failed', '2025-05-01 08:00:00', '2025-05-01 08:00:00')",
                (cand_incomplete_only,),
            )
            con.commit()

        saved_resp = client.get("/api/recommendations?status=saved", headers=headers)
        assert saved_resp.status_code == 200
        saved_by_id = {item["id"]: item for item in saved_resp.json()}

        assert saved_by_id[cand_multi_format]["saved_at"] == "2025-04-10T11:30:00Z"
        assert saved_by_id[cand_prior_save]["saved_at"] == "2025-03-05T09:00:00Z"
        assert saved_by_id[cand_incomplete_only]["saved_at"] == "2025-01-20T06:30:00Z"


@respx.mock
def test_librarr_import_and_download_return_saved_at_matching_reload_and_preserve_prior_timestamps():
    with TestClient(main.app) as client:
        headers = authenticated_headers()
        with database.transaction() as con:
            con.execute(
                "INSERT OR REPLACE INTO settings(key,value,secret) VALUES('librarr_url','http://librarr:5050',0)"
            )
            con.execute(
                "INSERT OR REPLACE INTO settings(key,value,secret) VALUES('librarr_api_key',?,1)",
                (seal("test-key"),),
            )
            cand_direct_wishlist = _insert_candidate(
                con,
                title="Direct Wishlist Orbit",
                author="Arkady Martine",
                status="recommended",
                created_at="2025-01-01 00:00:00",
                updated_at="2025-01-01 00:00:00",
            )
            cand_direct_download = _insert_candidate(
                con,
                title="Direct Download Orbit",
                author="Ann Leckie",
                status="recommended",
                created_at="2025-01-02 00:00:00",
                updated_at="2025-01-02 00:00:00",
            )
            cand_already_saved = _insert_candidate(
                con,
                title="Already Saved Orbit",
                author="Alastair Reynolds",
                status="saved",
                created_at="2025-01-03 00:00:00",
                updated_at="2025-01-03 00:00:00",
            )
            con.execute(
                "INSERT INTO feedback (candidate_id, action, created_at) VALUES (?, 'save', ?)",
                (cand_already_saved, "2025-03-01 10:15:00"),
            )
            cand_already_read = _insert_candidate(
                con,
                title="Already Read Orbit",
                author="Iain M. Banks",
                status="read",
                created_at="2025-01-04 00:00:00",
                updated_at="2025-01-04 00:00:00",
            )
            for cid in (cand_direct_wishlist, cand_direct_download, cand_already_saved, cand_already_read):
                con.execute(
                    "INSERT INTO candidate_quality(candidate_id,quality_status) VALUES(?,'accepted') "
                    "ON CONFLICT(candidate_id) DO UPDATE SET quality_status='accepted'",
                    (cid,),
                )

        respx.post("http://librarr:5050/api/wishlist").mock(
            return_value=httpx.Response(200, json={"id": "wl-1"})
        )
        respx.post("http://librarr:5050/api/download").mock(
            return_value=httpx.Response(200, json={"id": "dl-1"})
        )
        respx.post("http://librarr:5050/api/download/audiobook").mock(
            return_value=httpx.Response(200, json={"id": "dl-2"})
        )

        # 1. Direct wishlist import returns Librarr timestamp (not 2025-01-01 catalog ingest time)
        #    and leaves feedback untouched.
        wl_resp = client.post(
            f"/api/recommendations/{cand_direct_wishlist}/import",
            headers=headers,
            json={"media_type": "ebook"},
        )
        assert wl_resp.status_code == 200
        wl_saved_at = wl_resp.json()["saved_at"]
        assert isinstance(wl_saved_at, str) and wl_saved_at.endswith("Z")
        assert wl_saved_at != "2025-01-01T00:00:00Z"
        assert (
            database.row(
                "SELECT COUNT(*) count FROM feedback WHERE candidate_id=? AND action='save'",
                (cand_direct_wishlist,),
            )["count"]
            == 0
        )

        # Backdate the first completed handoff slightly so a duplicate/second format would differ if clobbered.
        with database.transaction() as con:
            con.execute(
                "UPDATE librarr_imports SET created_at='2025-06-01 12:00:00', updated_at='2025-06-01 12:00:00' "
                "WHERE candidate_id=?",
                (cand_direct_wishlist,),
            )

        wl_dup = client.post(
            f"/api/recommendations/{cand_direct_wishlist}/import",
            headers=headers,
            json={"media_type": "ebook"},
        )
        assert wl_dup.status_code == 200
        assert wl_dup.json()["duplicate"] is True
        assert wl_dup.json()["saved_at"] == "2025-06-01T12:00:00Z"

        wl_second_format = client.post(
            f"/api/recommendations/{cand_direct_wishlist}/import",
            headers=headers,
            json={"media_type": "audiobook"},
        )
        assert wl_second_format.status_code == 200
        assert wl_second_format.json()["saved_at"] == "2025-06-01T12:00:00Z"

        # 2. Direct search download returns Librarr timestamp and preserves earliest across second format.
        dl_resp = client.post(
            "/api/librarr/download",
            headers=headers,
            json={
                "media_type": "ebook",
                "candidate_id": cand_direct_download,
                "result": {"id": "rel-ebook-1", "title": "Direct Download Orbit"},
            },
        )
        assert dl_resp.status_code == 200
        dl_saved_at = dl_resp.json()["candidate"]["saved_at"]
        assert isinstance(dl_saved_at, str) and dl_saved_at.endswith("Z")
        assert dl_saved_at != "2025-01-02T00:00:00Z"
        assert (
            database.row(
                "SELECT COUNT(*) count FROM feedback WHERE candidate_id=? AND action='save'",
                (cand_direct_download,),
            )["count"]
            == 0
        )

        with database.transaction() as con:
            con.execute(
                "UPDATE librarr_imports SET created_at='2025-06-02 15:30:00', updated_at='2025-06-02 15:30:00' "
                "WHERE candidate_id=?",
                (cand_direct_download,),
            )

        dl_second_format = client.post(
            "/api/librarr/download",
            headers=headers,
            json={
                "media_type": "audiobook",
                "candidate_id": cand_direct_download,
                "result": {"id": "rel-audio-1", "title": "Direct Download Orbit (Audio)"},
            },
        )
        assert dl_second_format.status_code == 200
        assert dl_second_format.json()["candidate"]["saved_at"] == "2025-06-02T15:30:00Z"

        # 3. Already saved book retains its original active save feedback timestamp on Librarr import.
        saved_wl = client.post(
            f"/api/recommendations/{cand_already_saved}/import",
            headers=headers,
            json={"media_type": "ebook"},
        )
        assert saved_wl.status_code == 200
        assert saved_wl.json()["saved_at"] == "2025-03-01T10:15:00Z"

        # 4. Read book downloaded via Librarr omits saved_at.
        read_dl = client.post(
            "/api/librarr/download",
            headers=headers,
            json={
                "media_type": "ebook",
                "candidate_id": cand_already_read,
                "result": {"id": "rel-read-1", "title": "Already Read Orbit"},
            },
        )
        assert read_dl.status_code == 200
        assert read_dl.json()["candidate"] == {"id": cand_already_read, "status": "read"}

        # 5. Reloading Shortlist returns the exact same saved_at timestamps.
        reloaded = client.get("/api/recommendations?status=saved", headers=headers)
        assert reloaded.status_code == 200
        reloaded_by_id = {item["id"]: item for item in reloaded.json()}
        assert reloaded_by_id[cand_direct_wishlist]["saved_at"] == "2025-06-01T12:00:00Z"
        assert reloaded_by_id[cand_direct_download]["saved_at"] == "2025-06-02T15:30:00Z"
        assert reloaded_by_id[cand_already_saved]["saved_at"] == "2025-03-01T10:15:00Z"

