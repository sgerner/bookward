from __future__ import annotations

import asyncio
import json
from pathlib import Path
import sys

from fastapi.testclient import TestClient
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from auth_helpers import authenticated_headers
from afterword_engine import evaluation, profiles
from afterword_engine.config import settings
from afterword_engine.database import connect, initialize, normalize_key
from afterword_engine.interaction_personalization import _event_label
from afterword_engine.learning import (
    create_recommendation_run,
    record_event_in_connection,
)
from afterword_engine.main import _record_librarr_import_in_connection, app
from afterword_engine.scoring import (
    annotate_catalog_matches_with_library_status,
    score_all,
)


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
    assert (
        _event_label(
            {
                "event_type": "dnf",
                "metadata": '{"dnf_reason": "loan_expired", "affects_taste": false}',
            }
        )
        == (None, 0.0)
    )
    assert _event_label({"event_type": "dnf"}) == (0.0, 0.7)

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


def _seed_discover_run(candidate_ids: list[int], *, scores: dict[int, float] | None = None) -> str:
    items = [
        {
            "id": cid,
            "score": (scores or {}).get(cid, 88.0),
            "propensity": 1.0,
            "rank": idx + 1,
        }
        for idx, cid in enumerate(candidate_ids)
    ]
    return create_recommendation_run(
        items,
        status="recommended",
        surface="discover",
    )


def _outcomes_for_candidate(candidate_id: int) -> list[dict[str, object]]:
    with connect() as con:
        rows = con.execute(
            "SELECT o.impression_id, i.run_id, o.label, o.label_kind, o.confidence "
            "FROM recommendation_outcomes o "
            "JOIN recommendation_impressions i ON i.id = o.impression_id "
            "WHERE i.candidate_id = ? "
            "ORDER BY o.id ASC",
            (candidate_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def test_save_then_dnf_preserves_shortlist_outcome_and_undo_scopes_to_dnf() -> None:
    initialize(seed_demo=False)
    cid = _seed_candidate(
        title="The Ministry of Time",
        author="Kaliane Bradley",
        status="recommended",
    )
    run_id_1 = _seed_discover_run([cid])
    run_id_2 = _seed_discover_run([cid])

    with TestClient(app) as client:
        headers = authenticated_headers()

        save_res = client.post(
            f"/api/recommendations/{cid}/feedback",
            json={"action": "save", "run_id": run_id_1},
            headers=headers,
        )
        assert save_res.status_code == 200, save_res.text

        # Mark DNF from Shortlist without run_id; prefer_active_save attributes to run_id_1.
        dnf_res = client.post(
            f"/api/recommendations/{cid}/feedback",
            json={"action": "dnf"},
            headers=headers,
        )
        assert dnf_res.status_code == 200, dnf_res.text
        dnf_decision_id = dnf_res.json()["decision_id"]

        outcomes = _outcomes_for_candidate(cid)
        assert len(outcomes) == 2
        by_kind = {item["label_kind"]: item for item in outcomes}
        assert set(by_kind) == {"explicit_feedback", "dnf"}
        assert by_kind["explicit_feedback"]["label"] == 1.0
        assert by_kind["explicit_feedback"]["run_id"] == run_id_1
        assert by_kind["dnf"]["label"] == 0.0
        assert by_kind["dnf"]["confidence"] == 0.5
        assert by_kind["dnf"]["run_id"] == run_id_1
        assert by_kind["dnf"]["run_id"] != run_id_2

        # Undo DNF removes only the dnf outcome and preserves the prior save outcome.
        undo_res = client.post(
            f"/api/recommendations/{cid}/undo",
            json={"decision_id": dnf_decision_id},
            headers=headers,
        )
        assert undo_res.status_code == 200, undo_res.text
        assert undo_res.json()["status"] == "saved"

        after_undo = _outcomes_for_candidate(cid)
        assert len(after_undo) == 1
        assert after_undo[0]["label_kind"] == "explicit_feedback"
        assert after_undo[0]["label"] == 1.0
        assert after_undo[0]["run_id"] == run_id_1


def test_librarr_import_then_dnf_preserves_import_outcome_and_undo_restores_imported() -> None:
    initialize(seed_demo=False)
    cid = _seed_candidate(
        title="Piranesi",
        author="Susanna Clarke",
        status="recommended",
    )
    run_id = _seed_discover_run([cid])
    with connect() as con:
        con.execute("UPDATE candidates SET status='imported' WHERE id=?", (cid,))
        _record_librarr_import_in_connection(con, cid, run_id=run_id)
        con.commit()

    with TestClient(app) as client:
        headers = authenticated_headers()

        dnf_res = client.post(
            f"/api/recommendations/{cid}/feedback",
            json={"action": "dnf", "run_id": run_id},
            headers=headers,
        )
        assert dnf_res.status_code == 200, dnf_res.text
        dnf_decision_id = dnf_res.json()["decision_id"]

        outcomes = _outcomes_for_candidate(cid)
        assert len(outcomes) == 2
        by_kind = {item["label_kind"]: item for item in outcomes}
        assert set(by_kind) == {"librarr_import", "dnf"}
        assert by_kind["librarr_import"]["label"] == 1.0
        assert by_kind["dnf"]["label"] == 0.0
        assert by_kind["dnf"]["confidence"] == 0.8

        undo_res = client.post(
            f"/api/recommendations/{cid}/undo",
            json={"decision_id": dnf_decision_id},
            headers=headers,
        )
        assert undo_res.status_code == 200, undo_res.text
        assert undo_res.json()["status"] == "imported"

        after_undo = _outcomes_for_candidate(cid)
        assert len(after_undo) == 1
        assert after_undo[0]["label_kind"] == "librarr_import"
        assert after_undo[0]["label"] == 1.0


def test_undo_newer_decision_back_to_dnf_restores_dnf_outcome() -> None:
    initialize(seed_demo=False)
    cid = _seed_candidate(
        title="A Memory Called Empire",
        author="Arkady Martine",
        status="recommended",
    )
    run_id = _seed_discover_run([cid])

    with TestClient(app) as client:
        headers = authenticated_headers()

        dnf_res = client.post(
            f"/api/recommendations/{cid}/feedback",
            json={"action": "dnf", "run_id": run_id},
            headers=headers,
        )
        assert dnf_res.status_code == 200, dnf_res.text

        save_res = client.post(
            f"/api/recommendations/{cid}/feedback",
            json={"action": "save", "run_id": run_id},
            headers=headers,
        )
        assert save_res.status_code == 200, save_res.text
        save_decision_id = save_res.json()["decision_id"]

        undo_save = client.post(
            f"/api/recommendations/{cid}/undo",
            json={"decision_id": save_decision_id},
            headers=headers,
        )
        assert undo_save.status_code == 200, undo_save.text
        assert undo_save.json()["status"] == "dnf"

        outcomes = _outcomes_for_candidate(cid)
        assert len(outcomes) == 1
        assert outcomes[0]["label_kind"] == "dnf"
        assert outcomes[0]["label"] == 0.0
        assert outcomes[0]["confidence"] == 0.8
        assert outcomes[0]["run_id"] == run_id


def test_evaluation_replay_and_facets_keep_shortlist_completion_and_enjoyment_distinct() -> None:
    initialize(seed_demo=False)
    c_save_dnf = _seed_candidate(
        title="Saved Then DNF",
        author="Author One",
        status="recommended",
    )
    c_import_dnf = _seed_candidate(
        title="Imported Then DNF",
        author="Author Two",
        status="recommended",
    )
    c_dnf_then_read = _seed_candidate(
        title="DNF Then Completed",
        author="Author Three",
        status="recommended",
    )
    run_id = _seed_discover_run([c_save_dnf, c_import_dnf, c_dnf_then_read])

    with connect() as con:
        con.execute("UPDATE candidates SET status='imported' WHERE id=?", (c_import_dnf,))
        _record_librarr_import_in_connection(con, c_import_dnf, run_id=run_id)
        con.commit()

    with TestClient(app) as client:
        headers = authenticated_headers()
        assert (
            client.post(
                f"/api/recommendations/{c_save_dnf}/feedback",
                json={"action": "save", "run_id": run_id},
                headers=headers,
            ).status_code
            == 200
        )
        assert (
            client.post(
                f"/api/recommendations/{c_save_dnf}/feedback",
                json={"action": "dnf", "run_id": run_id},
                headers=headers,
            ).status_code
            == 200
        )
        assert (
            client.post(
                f"/api/recommendations/{c_import_dnf}/feedback",
                json={"action": "dnf", "run_id": run_id},
                headers=headers,
            ).status_code
            == 200
        )
        assert (
            client.post(
                f"/api/recommendations/{c_dnf_then_read}/feedback",
                json={"action": "dnf", "run_id": run_id},
                headers=headers,
            ).status_code
            == 200
        )

    # Record a later unrated read on c_dnf_then_read to confirm it supersedes dnf in completion.
    with connect() as con:
        read_id = int(
            con.execute(
                "INSERT INTO reads(title, author, rating, read_at, source) "
                "VALUES(?, ?, NULL, '2099-01-01', 'manual')",
                ("DNF Then Completed", "Author Three"),
            ).lastrowid
            or 0
        )
        record_event_in_connection(
            con,
            event_key=f"manual-read:{c_dnf_then_read}:{read_id}",
            candidate_id=c_dnf_then_read,
            event_type="read",
            run_id=run_id,
            source="manual",
            occurred_at="2099-01-01T12:00:00+00:00",
            label=1.0,
            label_kind="completed_unrated",
            confidence=0.9,
            read_id=read_id,
        )
        con.commit()

    loaded = evaluation.load_rows(settings.db)
    by_cid = {int(row["candidate_id"]): row for row in loaded}

    assert {o["label_kind"] for o in by_cid[c_save_dnf]["observed_outcomes"]} == {
        "explicit_feedback",
        "dnf",
    }
    assert {o["label_kind"] for o in by_cid[c_import_dnf]["observed_outcomes"]} == {
        "librarr_import",
        "dnf",
    }

    shortlist_rows = {
        int(r["candidate_id"]): r
        for r in evaluation._facet_rows(loaded, "shortlist_intent")
    }
    assert shortlist_rows[c_save_dnf]["label"] == 1.0
    assert shortlist_rows[c_save_dnf]["label_kind"] == "explicit_feedback"
    assert shortlist_rows[c_import_dnf]["label"] == 1.0
    assert shortlist_rows[c_import_dnf]["label_kind"] == "librarr_import"
    assert c_dnf_then_read not in shortlist_rows

    completion_rows = {
        int(r["candidate_id"]): r
        for r in evaluation._facet_rows(loaded, "completion")
    }
    assert completion_rows[c_save_dnf]["label"] == 0.0
    assert completion_rows[c_save_dnf]["label_kind"] == "dnf"
    assert completion_rows[c_import_dnf]["label"] == 0.0
    assert completion_rows[c_import_dnf]["label_kind"] == "dnf"
    assert completion_rows[c_dnf_then_read]["label"] == 1.0
    assert completion_rows[c_dnf_then_read]["label_kind"] == "completed_unrated"

    enjoyment_rows = evaluation._facet_rows(loaded, "enjoyment")
    assert enjoyment_rows == []


def test_score_all_updates_active_dnf_candidate_without_reexposing_in_discover() -> None:
    initialize(seed_demo=False)
    dnf_cid = _seed_candidate(
        title="The Ministry of Time",
        author="Kaliane Bradley",
        status="recommended",
        score=0.0,
    )
    active_cid = _seed_candidate(
        title="Piranesi",
        author="Susanna Clarke",
        status="recommended",
        score=0.0,
    )
    with connect() as con:
        con.execute(
            "INSERT INTO reads(title, author, rating, source) "
            "VALUES(?, ?, 5.0, 'manual')",
            (
                "Station Eleven",
                "Emily St. John Mandel",
            ),
        )
        con.commit()

    with TestClient(app) as client:
        headers = authenticated_headers()
        res = client.post(
            f"/api/recommendations/{dnf_cid}/feedback",
            json={"action": "dnf"},
            headers=headers,
        )
        assert res.status_code == 200, res.text

    class _SimpleEmbedder:
        name = "local"
        model = "test-model"

        async def embed(self, texts):
            return [[1.0, 0.0, 0.0, 0.0] for _ in texts]

    scored_count = asyncio.run(score_all(embedder=_SimpleEmbedder()))
    assert scored_count == 2

    with connect() as con:
        dnf_row = con.execute(
            "SELECT status, score, explanation FROM candidates WHERE id=?",
            (dnf_cid,),
        ).fetchone()
        active_row = con.execute(
            "SELECT status, score FROM candidates WHERE id=?",
            (active_cid,),
        ).fetchone()
    assert dnf_row["status"] == "dnf"
    assert float(dnf_row["score"]) > 0
    assert json.loads(dnf_row["explanation"]) != []
    assert active_row["status"] == "recommended"
    assert float(active_row["score"]) > 0

    with TestClient(app) as client:
        headers = authenticated_headers()
        disc_ids = [
            item["id"]
            for item in client.get("/api/recommendations?status=recommended", headers=headers).json()
        ]
        assert active_cid in disc_ids
        assert dnf_cid not in disc_ids


def test_delete_read_with_shortlist_target_promotes_matching_dnf_candidate() -> None:
    initialize(seed_demo=False)
    dnf_cid = _seed_candidate(
        title="The Left Hand of Darkness",
        author="Ursula K. Le Guin",
        status="dnf",
    )
    with connect() as con:
        read_id = int(
            con.execute(
                "INSERT INTO reads(title, author, rating, source) "
                "VALUES(?, ?, 4.0, 'manual')",
                (
                    "The Left Hand of Darkness",
                    "Ursula K. Le Guin",
                ),
            ).lastrowid
            or 0
        )
        con.commit()

    with TestClient(app) as client:
        headers = authenticated_headers()
        res = client.delete(
            f"/api/reading-history/{read_id}?target_status=shortlist",
            headers=headers,
        )
        assert res.status_code == 200, res.text

    with connect() as con:
        status = con.execute(
            "SELECT status FROM candidates WHERE id=?", (dnf_cid,)
        ).fetchone()["status"]
    assert status == "saved"


def _active_archived_outcomes_for_candidate(candidate_id: int) -> list[dict[str, object]]:
    with connect() as con:
        rows = con.execute(
            "SELECT o.event_key, o.label, o.label_kind, o.confidence, o.run_id "
            "FROM recommendation_evidence_outcomes o "
            "WHERE o.candidate_id=? AND o.event_revision=MAX("
            "COALESCE((SELECT MAX(o2.event_revision) FROM recommendation_evidence_outcomes o2 "
            "WHERE o2.event_key=o.event_key),0),"
            "COALESCE((SELECT MAX(e.revision) FROM recommendation_evidence_events e "
            "WHERE e.event_key=o.event_key),0)"
            ") ORDER BY o.id ASC",
            (candidate_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def _outcome_pairs(items: list[dict[str, object]]) -> list[tuple[str, float]]:
    return sorted((str(item["label_kind"]), float(item["label"])) for item in items)


@pytest.mark.parametrize("use_bulk", [False, True])
def test_dnf_restore_and_restore_then_save_clear_dnf_across_live_archive_and_replay(
    use_bulk: bool,
) -> None:
    initialize(seed_demo=False)
    cid_restore = _seed_candidate(
        title="Restore After DNF",
        author="Author A",
        status="recommended",
    )
    cid_restore_save = _seed_candidate(
        title="Restore Then Save After DNF",
        author="Author B",
        status="recommended",
    )
    run_id = _seed_discover_run([cid_restore, cid_restore_save])

    with TestClient(app) as client:
        headers = authenticated_headers()
        for cid in (cid_restore, cid_restore_save):
            res = client.post(
                f"/api/recommendations/{cid}/feedback",
                json={"action": "dnf", "run_id": run_id},
                headers=headers,
            )
            assert res.status_code == 200, res.text

        if use_bulk:
            res = client.post(
                "/api/recommendations/bulk-feedback",
                json={
                    "action": "restore",
                    "ids": [cid_restore, cid_restore_save],
                },
                headers=headers,
            )
            assert res.status_code == 200, res.text
            save_res = client.post(
                "/api/recommendations/bulk-feedback",
                json={
                    "action": "save",
                    "ids": [cid_restore_save],
                    "run_ids": {str(cid_restore_save): run_id},
                },
                headers=headers,
            )
            assert save_res.status_code == 200, save_res.text
        else:
            for cid in (cid_restore, cid_restore_save):
                res = client.post(
                    f"/api/recommendations/{cid}/feedback",
                    json={"action": "restore"},
                    headers=headers,
                )
                assert res.status_code == 200, res.text
            save_res = client.post(
                f"/api/recommendations/{cid_restore_save}/feedback",
                json={"action": "save", "run_id": run_id},
                headers=headers,
            )
            assert save_res.status_code == 200, save_res.text

    loaded = evaluation.load_rows(settings.db)
    by_cid = {int(row["candidate_id"]): row for row in loaded}
    completion_cids = {
        int(row["candidate_id"]) for row in evaluation._facet_rows(loaded, "completion")
    }

    assert _outcome_pairs(_outcomes_for_candidate(cid_restore)) == []
    assert _outcome_pairs(_active_archived_outcomes_for_candidate(cid_restore)) == []
    assert _outcome_pairs(by_cid[cid_restore]["observed_outcomes"]) == []
    assert cid_restore not in completion_cids

    assert _outcome_pairs(_outcomes_for_candidate(cid_restore_save)) == [
        ("explicit_feedback", 1.0)
    ]
    assert _outcome_pairs(_active_archived_outcomes_for_candidate(cid_restore_save)) == [
        ("explicit_feedback", 1.0)
    ]
    assert _outcome_pairs(by_cid[cid_restore_save]["observed_outcomes"]) == [
        ("explicit_feedback", 1.0)
    ]
    assert cid_restore_save not in completion_cids
    primary = evaluation._select_primary_outcome(
        by_cid[cid_restore_save]["observed_outcomes"]
    )
    assert primary is not None
    assert primary["label_kind"] == "explicit_feedback"
    assert primary["label"] == 1.0


@pytest.mark.parametrize(
    ("action", "use_bulk", "expected_pairs"),
    [
        ("save", False, [("explicit_feedback", 1.0)]),
        ("save", True, [("explicit_feedback", 1.0)]),
        ("reject", False, [("explicit_feedback", 0.0)]),
        ("reject", True, [("explicit_feedback", 0.0)]),
        ("maybe_later", False, []),
    ],
)
def test_replacing_dnf_directly_clears_dnf_across_live_archive_and_replay(
    action: str,
    use_bulk: bool,
    expected_pairs: list[tuple[str, float]],
) -> None:
    initialize(seed_demo=False)
    cid = _seed_candidate(
        title=f"Replace DNF With {action} {use_bulk}",
        author="Author Direct",
        status="recommended",
    )
    run_id = _seed_discover_run([cid])

    with TestClient(app) as client:
        headers = authenticated_headers()
        dnf_res = client.post(
            f"/api/recommendations/{cid}/feedback",
            json={"action": "dnf", "run_id": run_id},
            headers=headers,
        )
        assert dnf_res.status_code == 200, dnf_res.text

        if use_bulk:
            replace_res = client.post(
                "/api/recommendations/bulk-feedback",
                json={
                    "action": action,
                    "ids": [cid],
                    "run_ids": {str(cid): run_id},
                },
                headers=headers,
            )
        else:
            replace_res = client.post(
                f"/api/recommendations/{cid}/feedback",
                json={
                    "action": action,
                    "run_id": run_id,
                    **({"defer_until": "2199-01-01"} if action == "maybe_later" else {}),
                },
                headers=headers,
            )
        assert replace_res.status_code == 200, replace_res.text

    loaded = evaluation.load_rows(settings.db)
    by_cid = {int(row["candidate_id"]): row for row in loaded}
    completion_by_cid = {
        int(row["candidate_id"]): row
        for row in evaluation._facet_rows(loaded, "completion")
    }

    assert _outcome_pairs(_outcomes_for_candidate(cid)) == expected_pairs
    assert _outcome_pairs(_active_archived_outcomes_for_candidate(cid)) == expected_pairs
    assert _outcome_pairs(by_cid[cid]["observed_outcomes"]) == expected_pairs
    if action == "reject":
        assert (
            cid not in completion_by_cid
            or completion_by_cid[cid]["label_kind"] != "dnf"
        )
    else:
        assert cid not in completion_by_cid


@pytest.mark.parametrize("use_bulk", [False, True])
def test_librarr_import_then_restore_clears_import_outcome_across_live_archive_and_replay(
    use_bulk: bool,
) -> None:
    initialize(seed_demo=False)
    cid = _seed_candidate(
        title=f"Imported Then Restored {use_bulk}",
        author="Author Import",
        status="recommended",
    )
    run_id = _seed_discover_run([cid])
    with connect() as con:
        con.execute("UPDATE candidates SET status='imported' WHERE id=?", (cid,))
        _record_librarr_import_in_connection(con, cid, run_id=run_id)
        con.commit()

    with TestClient(app) as client:
        headers = authenticated_headers()
        if use_bulk:
            res = client.post(
                "/api/recommendations/bulk-feedback",
                json={"action": "restore", "ids": [cid]},
                headers=headers,
            )
        else:
            res = client.post(
                f"/api/recommendations/{cid}/feedback",
                json={"action": "restore"},
                headers=headers,
            )
        assert res.status_code == 200, res.text

    loaded = evaluation.load_rows(settings.db)
    by_cid = {int(row["candidate_id"]): row for row in loaded}

    assert _outcome_pairs(_outcomes_for_candidate(cid)) == []
    assert _outcome_pairs(_active_archived_outcomes_for_candidate(cid)) == []
    assert _outcome_pairs(by_cid[cid]["observed_outcomes"]) == []


@pytest.mark.parametrize("target_status", ["discover", "shortlist"])
def test_delete_read_clears_prior_dnf_outcome_for_restore_and_shortlist(
    target_status: str,
) -> None:
    initialize(seed_demo=False)
    title = f"Read Deletion After DNF {target_status}"
    author = "Author ReadDelete"
    cid = _seed_candidate(
        title=title,
        author=author,
        status="recommended",
    )
    run_id = _seed_discover_run([cid])

    with TestClient(app) as client:
        headers = authenticated_headers()
        dnf_res = client.post(
            f"/api/recommendations/{cid}/feedback",
            json={"action": "dnf", "run_id": run_id},
            headers=headers,
        )
        assert dnf_res.status_code == 200, dnf_res.text

        read_res = client.post(
            f"/api/recommendations/{cid}/read",
            json={"rating": 4.0},
            headers=headers,
        )
        assert read_res.status_code == 200, read_res.text
        read_id = int(read_res.json()["read_id"])

        url = (
            f"/api/reading-history/{read_id}?target_status=shortlist"
            if target_status == "shortlist"
            else f"/api/reading-history/{read_id}"
        )
        del_res = client.delete(url, headers=headers)
        assert del_res.status_code == 200, del_res.text

    loaded = evaluation.load_rows(settings.db)
    by_cid = {int(row["candidate_id"]): row for row in loaded}
    completion_cids = {
        int(row["candidate_id"]) for row in evaluation._facet_rows(loaded, "completion")
    }

    assert all(
        item["label_kind"] != "dnf" for item in _outcomes_for_candidate(cid)
    )
    assert all(
        item["label_kind"] != "dnf"
        for item in _active_archived_outcomes_for_candidate(cid)
    )
    assert all(
        item["label_kind"] != "dnf" for item in by_cid[cid]["observed_outcomes"]
    )
    assert cid not in completion_cids


def test_evaluation_replay_cutoff_preserves_dnf_before_later_restore() -> None:
    initialize(seed_demo=False)
    cid = _seed_candidate(
        title="Cutoff Preserves Earlier DNF",
        author="Author Cutoff",
        status="recommended",
    )
    run_id = _seed_discover_run([cid])

    with TestClient(app) as client:
        headers = authenticated_headers()
        assert (
            client.post(
                f"/api/recommendations/{cid}/feedback",
                json={"action": "dnf", "run_id": run_id},
                headers=headers,
            ).status_code
            == 200
        )
        assert (
            client.post(
                f"/api/recommendations/{cid}/feedback",
                json={"action": "restore"},
                headers=headers,
            ).status_code
            == 200
        )

    with connect() as con:
        con.execute(
            "UPDATE recommendation_runs SET created_at=? WHERE id=?",
            ("2026-01-01T00:00:00+00:00", run_id),
        )
        con.execute(
            "UPDATE recommendation_impressions SET presented_at=? WHERE candidate_id=?",
            ("2026-01-01T00:00:00+00:00", cid),
        )
        con.execute(
            "UPDATE recommendation_events SET occurred_at=? "
            "WHERE candidate_id=? AND event_type='dnf'",
            ("2026-01-02T00:00:00+00:00", cid),
        )
        con.execute(
            "UPDATE recommendation_events SET occurred_at=? "
            "WHERE candidate_id=? AND event_type='restore'",
            ("2026-01-05T00:00:00+00:00", cid),
        )
        con.commit()

    before_restore = evaluation.load_rows(
        settings.db,
        cutoff="2026-01-05T00:00:00+00:00",
    )
    by_cid_before = {int(row["candidate_id"]): row for row in before_restore}
    assert _outcome_pairs(by_cid_before[cid]["observed_outcomes"]) == [("dnf", 0.0)]

    after_restore = evaluation.load_rows(settings.db)
    by_cid_after = {int(row["candidate_id"]): row for row in after_restore}
    assert _outcome_pairs(by_cid_after[cid]["observed_outcomes"]) == []


def test_score_all_embeds_disabled_source_dnf_candidates_for_semantic_personalization() -> None:
    from afterword_engine.embeddings import resolve_embedding_target
    from afterword_engine.interaction_personalization import (
        load_cached_candidate_vectors,
        load_interaction_events,
        personalize_recommendations,
    )

    initialize(seed_demo=False)
    enabled_source_name = "Enabled Discovery Feed"
    disabled_source_name = "Disabled Manual Check"

    with connect() as con:
        enabled_source_id = int(
            con.execute(
                "INSERT INTO sources(name, url, kind, enabled) VALUES(?, ?, 'rss', 1)",
                (enabled_source_name, "https://example.test/enabled.xml"),
            ).lastrowid
            or 0
        )
        disabled_source_id = int(
            con.execute(
                "INSERT INTO sources(name, url, kind, enabled) VALUES(?, ?, 'manual', 0)",
                (disabled_source_name, "https://example.test/disabled-manual"),
            ).lastrowid
            or 0
        )
        con.execute(
            "INSERT INTO reads(title, author, rating, source) VALUES(?, ?, 5.0, 'manual')",
            ("Anchor Favorite Read", "Anchor Author"),
        )

        def _insert_candidate(
            title: str,
            author: str,
            source_id: int,
            status: str,
            genre: str,
        ) -> int:
            cid = int(
                con.execute(
                    "INSERT INTO candidates("
                    "title, author, normalized_key, source_id, source_url, genres, status, score"
                    ") VALUES(?, ?, ?, ?, ?, ?, ?, 0.0)",
                    (
                        title,
                        author,
                        normalize_key(title, author),
                        source_id,
                        f"https://example.test/books/{title.lower().replace(' ', '-')}",
                        json.dumps([genre]),
                        status,
                    ),
                ).lastrowid
                or 0
            )
            con.execute(
                "INSERT OR REPLACE INTO candidate_quality("
                "candidate_id, quality_status, quality_score, flags_json"
                ") VALUES(?, 'accepted', 0.95, '[]')",
                (cid,),
            )
            return cid

        similar_cid = _insert_candidate(
            "DNF Cluster Similar Unread",
            "Unread Author One",
            enabled_source_id,
            "new",
            "Dark Fantasy",
        )
        situational_cluster_cid = _insert_candidate(
            "Situational Cluster Unread",
            "Unread Author Two",
            enabled_source_id,
            "new",
            "Cozy Mystery",
        )

        saved_cids = [
            _insert_candidate(
                f"Saved Positive Book {idx}",
                f"Saved Author {idx}",
                enabled_source_id,
                "saved",
                "Solarpunk",
            )
            for idx in range(1, 8)
        ]
        for idx, cid in enumerate(saved_cids, start=1):
            fb_id = int(
                con.execute(
                    "INSERT INTO feedback(candidate_id, action, previous_status, created_at) "
                    "VALUES(?, 'save', 'recommended', ?)",
                    (cid, f"2026-11-0{idx}T10:00:00+00:00"),
                ).lastrowid
                or 0
            )
            con.execute(
                "INSERT INTO recommendation_events("
                "event_key, candidate_id, event_type, source, occurred_at"
                ") VALUES(?, ?, 'save', 'ui', ?)",
                (f"feedback:{fb_id}", cid, f"2026-11-0{idx}T10:00:00+00:00"),
            )

        taste_dnf_cids = [
            _insert_candidate(
                f"Taste DNF Book {idx}",
                f"Taste DNF Author {idx}",
                disabled_source_id,
                "dnf",
                "Grimdark",
            )
            for idx in range(1, 4)
        ]
        # Two taste-affecting DNFs backed by recommendation_events, one legacy feedback-only DNF.
        for idx, cid in enumerate(taste_dnf_cids[:2], start=1):
            fb_id = int(
                con.execute(
                    "INSERT INTO feedback(candidate_id, action, previous_status, created_at) "
                    "VALUES(?, 'dnf', 'recommended', ?)",
                    (cid, f"2026-11-1{idx}T10:00:00+00:00"),
                ).lastrowid
                or 0
            )
            con.execute(
                "INSERT INTO recommendation_events("
                "event_key, candidate_id, event_type, source, occurred_at, metadata"
                ") VALUES(?, ?, 'dnf', 'ui', ?, ?)",
                (
                    f"feedback:{fb_id}",
                    cid,
                    f"2026-11-1{idx}T10:00:00+00:00",
                    json.dumps({"dnf_reason": "not_for_me", "affects_taste": True}),
                ),
            )
        con.execute(
            "INSERT INTO feedback(candidate_id, action, previous_status, created_at) "
            "VALUES(?, 'dnf', 'recommended', '2026-11-13T10:00:00+00:00')",
            (taste_dnf_cids[2],),
        )

        situational_dnf_cids = [
            _insert_candidate(
                f"Situational DNF Book {idx}",
                f"Situational DNF Author {idx}",
                disabled_source_id,
                "dnf",
                "Historical",
            )
            for idx in range(1, 4)
        ]
        for idx, (cid, reason) in enumerate(
            zip(situational_dnf_cids, ("wrong_mood", "loan_expired", "wrong_mood")),
            start=1,
        ):
            fb_id = int(
                con.execute(
                    "INSERT INTO feedback(candidate_id, action, previous_status, created_at) "
                    "VALUES(?, 'dnf', 'recommended', ?)",
                    (cid, f"2026-11-2{idx}T10:00:00+00:00"),
                ).lastrowid
                or 0
            )
            con.execute(
                "INSERT INTO recommendation_events("
                "event_key, candidate_id, event_type, source, occurred_at, metadata"
                ") VALUES(?, ?, 'dnf', 'ui', ?, ?)",
                (
                    f"feedback:{fb_id}",
                    cid,
                    f"2026-11-2{idx}T10:00:00+00:00",
                    json.dumps({"dnf_reason": reason, "affects_taste": False}),
                ),
            )
        con.commit()

    target_backend, target_model = resolve_embedding_target(
        settings.embedding_backend,
        settings.embedding_model,
    )

    class _ClusterEmbedder:
        name = target_backend
        model = target_model

        async def embed(self, texts: list[str]) -> list[list[float]]:
            vectors: list[list[float]] = []
            for text in texts:
                if "Anchor Favorite Read" in text:
                    vectors.append([1.0, 0.0, 0.0, 0.0])
                elif "Taste DNF Book" in text or "DNF Cluster Similar Unread" in text:
                    vectors.append([0.0, 1.0, 0.0, 0.0])
                elif "Situational DNF Book" in text or "Situational Cluster Unread" in text:
                    vectors.append([0.0, 0.0, 1.0, 0.0])
                else:
                    vectors.append([0.0, 0.0, 0.0, 1.0])
            return vectors

    asyncio.run(score_all(embedder=_ClusterEmbedder()))

    with connect() as con:
        all_rows = [
            dict(r)
            for r in con.execute(
                "SELECT id, title, author, genres, description, status, score FROM candidates"
            ).fetchall()
        ]
        by_id = {int(r["id"]): r for r in all_rows}

    # Disabled-source DNF books must never be re-exposed as discoverable recommendations.
    for cid in (*taste_dnf_cids, *situational_dnf_cids):
        assert by_id[cid]["status"] == "dnf"
    assert by_id[similar_cid]["status"] == "recommended"
    assert by_id[situational_cluster_cid]["status"] == "recommended"

    cached_vectors = load_cached_candidate_vectors(all_rows)
    for cid in taste_dnf_cids:
        assert cid in cached_vectors

    events = load_interaction_events()
    recs = [
        {**by_id[similar_cid], "score": 80.0, "metadata_confidence": 1.0, "explanation": []},
        {
            **by_id[situational_cluster_cid],
            "score": 80.0,
            "metadata_confidence": 1.0,
            "explanation": [],
        },
    ]
    personalized, diagnostics = personalize_recommendations(
        recs,
        events,
        interaction_vectors=cached_vectors,
        candidate_vectors=cached_vectors,
    )
    scores_by_id = {int(item["id"]): float(item["score"]) for item in personalized}
    assert diagnostics["semantic_evidence_books"] == 10
    assert scores_by_id[similar_cid] < 80.0
    assert scores_by_id[situational_cluster_cid] == pytest.approx(80.0)



