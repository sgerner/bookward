from __future__ import annotations

from pathlib import Path
import sys

from fastapi.testclient import TestClient
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from auth_helpers import authenticated_headers
from afterword_engine import profiles
from afterword_engine.database import connect, initialize, normalize_key
from afterword_engine.interaction_personalization import _event_label
from afterword_engine.main import app
from afterword_engine.scoring import annotate_catalog_matches_with_library_status


def _seed_candidate(
    *,
    title: str,
    author: str,
    status: str = "recommended",
    score: float = 88.0,
    source_name: str = "Test Feed",
) -> int:
    with connect() as con:
        src = con.execute(
            "SELECT id FROM sources WHERE name = ?", (source_name,)
        ).fetchone()
        if src is None:
            source_id = int(
                con.execute(
                    "INSERT INTO sources(name, url, kind, enabled) VALUES(?, ?, 'rss', 1)",
                    (
                        source_name,
                        f"https://example.test/{source_name.lower().replace(' ', '-')}.xml",
                    ),
                ).lastrowid
                or 0
            )
        else:
            source_id = int(src["id"])
        cid = int(
            con.execute(
                "INSERT INTO candidates(title, author, normalized_key, source_id, source_url, genres, status, score) "
                "VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    title,
                    author,
                    normalize_key(title, author),
                    source_id,
                    f"https://example.test/books/{title.lower().replace(' ', '-')}",
                    '["Speculative Fiction"]',
                    status,
                    score,
                ),
            ).lastrowid
            or 0
        )
        con.execute(
            "INSERT OR REPLACE INTO candidate_quality(candidate_id, quality_status, quality_score, flags_json) "
            "VALUES(?, 'accepted', 0.95, '[]')",
            (cid,),
        )
        con.commit()
        return cid


@pytest.mark.parametrize(
    "initial_status",
    ["saved", "imported", "recommended", "maybe_later", "rejected"],
)
def test_dnf_feedback_and_undo_restores_prior_status(initial_status: str) -> None:
    initialize(seed_demo=False)
    cid = _seed_candidate(
        title=f"Book From {initial_status}",
        author="Kaliane Bradley",
        status=initial_status,
    )
    with TestClient(app) as client:
        headers = authenticated_headers()

        res = client.post(
            f"/api/recommendations/{cid}/feedback",
            json={"action": "dnf"},
            headers=headers,
        )
        assert res.status_code == 200, res.text
        payload = res.json()
        assert payload["status"] == "dnf"
        assert isinstance(payload.get("decision_id"), int)

        # Must never insert a row into reads or alter /api/reading-history
        hist_res = client.get("/api/reading-history", headers=headers)
        assert hist_res.status_code == 200
        assert hist_res.json() == []

        # Appears under status=dnf and status=decisions, excluded from status=recommended
        dnf_res = client.get("/api/recommendations?status=dnf", headers=headers)
        assert dnf_res.status_code == 200
        assert [item["id"] for item in dnf_res.json()] == [cid]

        dec_res = client.get("/api/recommendations?status=decisions", headers=headers)
        assert dec_res.status_code == 200
        assert cid in [item["id"] for item in dec_res.json()]

        disc_res = client.get("/api/recommendations?status=recommended", headers=headers)
        assert disc_res.status_code == 200
        assert cid not in [item["id"] for item in disc_res.json()]

        # Undo restores prior status
        undo_res = client.post(
            f"/api/recommendations/{cid}/undo",
            json={"decision_id": payload["decision_id"]},
            headers=headers,
        )
        assert undo_res.status_code == 200, undo_res.text
        assert undo_res.json()["status"] == initial_status


def test_dnf_excluded_from_discover_and_weekly_digest_and_neutral_in_scoring() -> None:
    assert _event_label({"event_type": "dnf"}) == (None, 0.0)

    initialize(seed_demo=False)
    dnf_cid = _seed_candidate(
        title="The Ministry of Time",
        author="Kaliane Bradley",
        status="recommended",
        score=95.0,
    )
    keep_cid = _seed_candidate(
        title="Piranesi",
        author="Susanna Clarke",
        status="recommended",
        score=85.0,
    )
    with TestClient(app) as client:
        headers = authenticated_headers()

        res = client.post(
            f"/api/recommendations/{dnf_cid}/feedback",
            json={"action": "dnf"},
            headers=headers,
        )
        assert res.status_code == 200
        assert res.json()["status"] == "dnf"

        digest_res = client.get("/api/digest/preview", headers=headers)
        assert digest_res.status_code == 200, digest_res.text
        digest_payload = digest_res.json()
        digest_books = (
            digest_payload.get("items") or digest_payload.get("books") or []
            if isinstance(digest_payload, dict)
            else digest_payload
        )
        digest_ids = [item["id"] for item in digest_books]
        assert dnf_cid not in digest_ids
        assert keep_cid in digest_ids

        with connect() as con:
            reads_count = con.execute("SELECT COUNT(*) FROM reads").fetchone()[0]
            assert reads_count == 0


def test_api_v1_dnf_feedback_and_filter() -> None:
    initialize(seed_demo=False)
    cid = _seed_candidate(
        title="DNF API Book",
        author="Susanna Clarke",
        status="saved",
    )
    with TestClient(app) as client:
        authenticated_headers()
        issued = profiles.create_profile_api_token(
            "legacy", "dnf-test", scope="read_write"
        )
        v1_headers = {"Authorization": f"Bearer {issued['token']}"}

        fb = client.post(
            f"/api/v1/recommendations/{cid}/feedback",
            json={"action": "dnf"},
            headers=v1_headers,
        )
        assert fb.status_code == 200, fb.text
        assert fb.json()["status"] == "dnf"
        decision_id = fb.json()["decision_id"]

        dnf_list = client.get("/api/v1/recommendations?status=dnf", headers=v1_headers)
        assert dnf_list.status_code == 200
        assert [item["id"] for item in dnf_list.json()] == [cid]

        saved_list = client.get("/api/v1/recommendations?status=saved", headers=v1_headers)
        assert saved_list.status_code == 200
        assert saved_list.json() == []

        undo = client.post(
            f"/api/v1/recommendations/{cid}/undo",
            json={"decision_id": decision_id},
            headers=v1_headers,
        )
        assert undo.status_code == 200
        assert undo.json()["status"] == "saved"


def test_get_api_shelves_returns_imported_dnf_items_with_tracker_labels() -> None:
    initialize(seed_demo=False)
    with connect() as con:
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf, source, title, author, added_at) "
            "VALUES('did-not-finish', 'storygraph_csv', 'A Little Life', 'Hanya Yanagihara', '2026-03-10')"
        )
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf, source, title, author, added_at) "
            "VALUES('did-not-finish', 'bookwyrm_csv', 'Infinite Jest', 'David Foster Wallace', '2026-03-08')"
        )
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf, source, title, author, added_at) "
            "VALUES('to-read', 'goodreads_csv', 'Dune', 'Frank Herbert', '2026-03-12')"
        )
        con.commit()

    with TestClient(app) as client:
        headers = authenticated_headers()
        res = client.get("/api/shelves?shelf=did-not-finish", headers=headers)
        assert res.status_code == 200, res.text
        items = res.json()
        assert len(items) == 2
        assert items[0]["title"] == "A Little Life"
        assert items[0]["source_label"] == "The StoryGraph"
        assert items[1]["title"] == "Infinite Jest"
        assert items[1]["source_label"] == "BookWyrm"


def test_check_a_book_shows_did_not_finish_for_imported_and_local_dnf() -> None:
    initialize(seed_demo=False)
    local_cid = _seed_candidate(
        title="The Ministry of Time",
        author="Kaliane Bradley",
        status="dnf",
    )
    with connect() as con:
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf, source, title, author) "
            "VALUES('did-not-finish', 'storygraph_csv', 'A Little Life', 'Hanya Yanagihara')"
        )
        con.commit()

    annotated = annotate_catalog_matches_with_library_status(
        [
            {"title": "The Ministry of Time", "author": "Kaliane Bradley"},
            {"title": "A Little Life", "author": "Hanya Yanagihara"},
        ]
    )
    assert annotated[0]["library_status"] == "did-not-finish"
    assert annotated[0]["candidate_id"] == local_cid
    assert annotated[1]["library_status"] == "did-not-finish"


def test_repeat_same_status_feedback_is_idempotent_and_preserves_undo() -> None:
    initialize(seed_demo=False)
    cid = _seed_candidate(
        title="The Ministry of Time",
        author="Kaliane Bradley",
        status="recommended",
    )

    with TestClient(app) as client:
        headers = authenticated_headers()

        first_save = client.post(
            f"/api/recommendations/{cid}/feedback",
            json={"action": "save"},
            headers=headers,
        )
        assert first_save.status_code == 200, first_save.text
        first_payload = first_save.json()
        assert first_payload["status"] == "saved"
        first_decision_id = first_payload["decision_id"]
        assert isinstance(first_decision_id, int)

        with connect() as con:
            fb_count_before = con.execute(
                "SELECT COUNT(*) FROM feedback WHERE candidate_id = ?", (cid,)
            ).fetchone()[0]
            ev_count_before = con.execute(
                "SELECT COUNT(*) FROM recommendation_events WHERE candidate_id = ?",
                (cid,),
            ).fetchone()[0]

        repeat_save = client.post(
            f"/api/recommendations/{cid}/feedback",
            json={"action": "save"},
            headers=headers,
        )
        assert repeat_save.status_code == 200, repeat_save.text
        assert repeat_save.json() == {"id": cid, "status": "saved"}

        with connect() as con:
            fb_count_after = con.execute(
                "SELECT COUNT(*) FROM feedback WHERE candidate_id = ?", (cid,)
            ).fetchone()[0]
            ev_count_after = con.execute(
                "SELECT COUNT(*) FROM recommendation_events WHERE candidate_id = ?",
                (cid,),
            ).fetchone()[0]
        assert fb_count_after == fb_count_before
        assert ev_count_after == ev_count_before

        # Undo of the original save still restores the prior status.
        undo_save = client.post(
            f"/api/recommendations/{cid}/undo",
            json={"decision_id": first_decision_id},
            headers=headers,
        )
        assert undo_save.status_code == 200, undo_save.text
        assert undo_save.json()["status"] == "recommended"

        # Repeat DNF is also a no-op and preserves undo of the prior DNF transition.
        first_dnf = client.post(
            f"/api/recommendations/{cid}/feedback",
            json={"action": "dnf"},
            headers=headers,
        )
        assert first_dnf.status_code == 200, first_dnf.text
        dnf_decision_id = first_dnf.json()["decision_id"]
        assert isinstance(dnf_decision_id, int)

        repeat_dnf = client.post(
            f"/api/recommendations/{cid}/feedback",
            json={"action": "dnf"},
            headers=headers,
        )
        assert repeat_dnf.status_code == 200, repeat_dnf.text
        assert repeat_dnf.json() == {"id": cid, "status": "dnf"}

        undo_dnf = client.post(
            f"/api/recommendations/{cid}/undo",
            json={"decision_id": dnf_decision_id},
            headers=headers,
        )
        assert undo_dnf.status_code == 200, undo_dnf.text
        assert undo_dnf.json()["status"] == "recommended"

