import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from auth_helpers import authenticated_headers

from afterword_engine.config import settings
from afterword_engine.database import initialize, row, rows, transaction
from afterword_engine.interaction_personalization import load_interaction_events
from afterword_engine.main import app, tracked_recommendations
from afterword_engine.secrets import seal


@pytest.fixture()
def database(tmp_path):
    settings.db = str(tmp_path / "librarr.db")
    initialize()


def _configure_librarr():
    with transaction() as con:
        con.execute("INSERT INTO settings(key,value,secret) VALUES('librarr_url','http://librarr:5050',0)")
        con.execute("INSERT INTO settings(key,value,secret) VALUES('librarr_api_key',?,1)", (seal("test-key"),))


@pytest.mark.parametrize("initial_status", ["recommended", "saved"])
@respx.mock
def test_search_download_marks_unread_candidates_imported_and_logs_one_learning_event(database, initial_status):
    _configure_librarr()
    with transaction() as con:
        con.execute("UPDATE candidates SET status=? WHERE id=1", (initial_status,))
    recommendations, run_id = tracked_recommendations(include_imported=True)
    assert 1 in {item["id"] for item in recommendations}
    route = respx.post("http://librarr:5050/api/download").mock(
        return_value=httpx.Response(200, json={"id": "download-1"})
    )

    with TestClient(app, headers=authenticated_headers()) as client:
        response = client.post(
            "/api/librarr/download",
            json={
                "media_type": "ebook",
                "candidate_id": 1,
                "run_id": run_id,
                "result": {"title": "A Book", "author": "A Writer", "score": 97},
            },
        )
        # Simulate a browser telemetry event or format re-download on the same imported book:
        telemetry = client.post(
            "/api/telemetry/events",
            json={
                "events": [
                    {
                        "event_key": "ui-duplicate-import-1",
                        "candidate_id": 1,
                        "run_id": run_id,
                        "event_type": "librarr_import",
                        "metadata": {"result_index": 0},
                    }
                ]
            },
        )
        second_download = client.post(
            "/api/librarr/download",
            json={
                "media_type": "ebook",
                "candidate_id": 1,
                "run_id": run_id,
                "result": {"title": "A Book (EPUB)", "author": "A Writer", "score": 95},
            },
        )

    assert response.status_code == 200
    assert response.json()["candidate"] == {"id": 1, "status": "imported"}
    assert second_download.status_code == 200
    assert second_download.json()["candidate"] == {"id": 1, "status": "imported"}
    assert telemetry.status_code == 200
    assert telemetry.json()["duplicates"] == 1
    assert row("SELECT status FROM candidates WHERE id=1")["status"] == "imported"
    assert row("SELECT COUNT(*) count FROM feedback WHERE candidate_id=1 AND action='save'")["count"] == 0
    events = rows("SELECT * FROM recommendation_events WHERE candidate_id=1 AND event_type='librarr_import'")
    assert len(events) == 1
    assert events[0]["source"] == "librarr"
    assert events[0]["run_id"] == run_id
    outcome = row("SELECT * FROM recommendation_outcomes WHERE event_id=?", (events[0]["id"],))
    assert outcome["label"] == 1.0
    assert outcome["label_kind"] == "librarr_import"
    assert outcome["confidence"] == 0.7
    assert route.calls[0].request.headers["idempotency-key"]


@respx.mock
def test_search_download_does_not_overwrite_read_status(database):
    _configure_librarr()
    respx.post("http://librarr:5050/api/download").mock(
        return_value=httpx.Response(200, json={"id": "download-read"})
    )

    with TestClient(app, headers=authenticated_headers()) as client:
        marked = client.post("/api/recommendations/1/read", json={"rating": 5})
        assert marked.status_code == 200
        response = client.post(
            "/api/librarr/download",
            json={
                "media_type": "ebook",
                "candidate_id": 1,
                "result": {"title": "A Book", "author": "A Writer"},
            },
        )

    assert response.status_code == 200
    assert response.json()["candidate"] == {"id": 1, "status": "read"}
    assert row("SELECT status FROM candidates WHERE id=1")["status"] == "read"
    assert row("SELECT COUNT(*) count FROM recommendation_events WHERE candidate_id=1 AND event_type='librarr_import'")["count"] == 0


@respx.mock
def test_waitlist_import_records_idempotent_librarr_import_event_with_run_attribution(database):
    _configure_librarr()
    with transaction() as con:
        con.execute("UPDATE candidates SET status='saved' WHERE id=1")
    _, run_id = tracked_recommendations(include_imported=True)
    route = respx.post("http://librarr:5050/api/wishlist").mock(
        return_value=httpx.Response(200, json={"id": "wishlist-1"})
    )

    with TestClient(app, headers=authenticated_headers()) as client:
        invalid_run = client.post("/api/recommendations/1/import", json={"run_id": "missing-run-1"})
        assert invalid_run.status_code == 400
        assert route.call_count == 0

        first = client.post("/api/recommendations/1/import", json={"run_id": run_id})
        second = client.post("/api/recommendations/1/import", json={"run_id": run_id})

    assert first.status_code == 200
    assert first.json() == {"id": 1, "status": "imported", "remote_id": "wishlist-1"}
    assert second.status_code == 200
    assert second.json() == {"id": 1, "status": "imported", "remote_id": "wishlist-1", "duplicate": True}
    assert route.call_count == 1
    assert row("SELECT status FROM candidates WHERE id=1")["status"] == "imported"
    events = rows("SELECT * FROM recommendation_events WHERE candidate_id=1 AND event_type='librarr_import'")
    assert len(events) == 1
    assert events[0]["source"] == "librarr"
    assert events[0]["run_id"] == run_id
    outcome = row("SELECT * FROM recommendation_outcomes WHERE event_id=?", (events[0]["id"],))
    assert outcome["label"] == 1.0
    assert outcome["label_kind"] == "librarr_import"
    assert outcome["confidence"] == 0.7


def test_remove_on_imported_shortlist_card_restores_to_discover_and_undo_restores_imported(database):
    with transaction() as con:
        con.execute("UPDATE candidates SET status='imported' WHERE id=1")
    _, run_id = tracked_recommendations(include_imported=True)
    reads_before = row("SELECT COUNT(*) count FROM reads")["count"]

    with TestClient(app, headers=authenticated_headers()) as client:
        removed = client.post(
            "/api/recommendations/1/feedback",
            json={"action": "restore", "run_id": run_id},
        )
        assert removed.status_code == 200
        decision_id = removed.json()["decision_id"]
        assert removed.json() == {"id": 1, "status": "recommended", "decision_id": decision_id}
        assert row("SELECT status FROM candidates WHERE id=1")["status"] == "recommended"
        assert row("SELECT COUNT(*) count FROM reads")["count"] == reads_before
        assert row("SELECT action,previous_status FROM feedback WHERE id=?", (decision_id,)) == {
            "action": "restore",
            "previous_status": "imported",
        }

        undone = client.post(
            "/api/recommendations/1/undo",
            json={"decision_id": decision_id},
        )
        assert undone.status_code == 200
        assert undone.json() == {"id": 1, "status": "imported"}
        assert row("SELECT status FROM candidates WHERE id=1")["status"] == "imported"
        assert row("SELECT COUNT(*) count FROM reads")["count"] == reads_before
        events = [item for item in load_interaction_events() if item["candidate_id"] == 1]
        assert events[0]["event_type"] == "librarr_import"


def test_recommendations_endpoints_include_imported_in_saved_and_all_and_filter_imported(database):
    with transaction() as con:
        con.execute("UPDATE candidates SET status='recommended', score=id")
        con.execute("UPDATE candidates SET status='saved', score=90 WHERE id=1")
        con.execute("UPDATE candidates SET status='imported', score=85 WHERE id=2")

    with TestClient(app, headers=authenticated_headers()) as client:
        token = client.post("/api/settings/api-tokens", json={"name": "Shortlist CLI"}).json()["token"]
        v1_headers = {"Authorization": f"Bearer {token}"}

        internal_saved = client.get("/api/recommendations?status=saved")
        v1_saved = client.get("/api/v1/recommendations?status=saved", headers=v1_headers)
        overview = client.get("/api/overview")
        internal_imported = client.get("/api/recommendations?status=imported")
        v1_imported = client.get("/api/v1/recommendations?status=imported", headers=v1_headers)
        internal_all = client.get("/api/recommendations?status=all")
        v1_all = client.get("/api/v1/recommendations?status=all", headers=v1_headers)

    overview_shortlist = [
        (item["id"], item["status"])
        for item in overview.json()["recommendations"]
        if item["status"] in {"saved", "imported"}
    ]
    assert internal_saved.status_code == 200
    assert v1_saved.status_code == 200
    assert [(item["id"], item["status"]) for item in internal_saved.json()] == [(1, "saved"), (2, "imported")]
    assert [(item["id"], item["status"]) for item in v1_saved.json()] == overview_shortlist

    assert internal_imported.status_code == 200
    assert v1_imported.status_code == 200
    assert [(item["id"], item["status"]) for item in internal_imported.json()] == [(2, "imported")]
    assert [(item["id"], item["status"]) for item in v1_imported.json()] == [(2, "imported")]

    assert internal_all.status_code == 200
    assert v1_all.status_code == 200
    assert {1, 2} <= {item["id"] for item in internal_all.json()}
    assert {1, 2} <= {item["id"] for item in v1_all.json()}


@pytest.mark.parametrize("removal_action", ["restore", "maybe_later"])
@pytest.mark.parametrize("explicit_import_run_id", [True, False], ids=["explicit-run", "fallback-run"])
def test_librarr_remove_and_defer_retract_outcomes_and_undo_restores_librarr_import(
    database, removal_action: str, explicit_import_run_id: bool
):
    import math

    from afterword_engine.database import connect
    from afterword_engine.decision_evidence import load_decision_evidence
    from afterword_engine.evaluation import build_report, load_rows
    from afterword_engine.main import _record_librarr_import_in_connection

    with transaction() as con:
        source_id = con.execute("SELECT id FROM sources WHERE is_default=1 LIMIT 1").fetchone()[0]
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM candidate_quality")
        cand_ids: list[int] = []
        for rank_idx in range(1, 7):
            cid = con.execute(
                "INSERT INTO candidates("
                "title,author,score,status,source_id,normalized_key"
                ") VALUES(?,?,?,?,?,?)",
                (
                    f"Slate Pick {rank_idx}",
                    f"Author {rank_idx}",
                    float(100 - rank_idx),
                    "recommended",
                    source_id,
                    f"slate pick {rank_idx}",
                ),
            ).lastrowid
            con.execute(
                "INSERT OR REPLACE INTO candidate_quality("
                "candidate_id,quality_status,quality_score,metadata_confidence,audited_at"
                ") VALUES(?,'accepted',0.95,0.9,CURRENT_TIMESTAMP)",
                (cid,),
            )
            cand_ids.append(int(cid))

    _, run_id = tracked_recommendations()
    top_id = cand_ids[0]
    rank_five_id = cand_ids[4]

    with TestClient(app, headers=authenticated_headers()) as client:
        assert (
            client.post(
                f"/api/recommendations/{top_id}/feedback",
                json={"action": "save", "run_id": run_id},
            ).status_code
            == 200
        )
        assert (
            client.post(
                f"/api/recommendations/{rank_five_id}/feedback",
                json={"action": "save", "run_id": run_id},
            ).status_code
            == 200
        )
        with transaction() as con:
            con.execute("UPDATE candidates SET status='imported' WHERE id=?", (top_id,))
            _record_librarr_import_in_connection(
                con,
                top_id,
                run_id=run_id if explicit_import_run_id else None,
            )

        before_report = build_report(load_rows(settings.db), bootstrap_iterations=10)
        assert before_report["sample"]["ndcg_at_20"] > 0.8

        acted = client.post(
            f"/api/recommendations/{top_id}/feedback",
            json={"action": removal_action},
        )
        assert acted.status_code == 200
        decision_id = acted.json()["decision_id"]

        assert (
            row(
                "SELECT COUNT(*) count FROM recommendation_outcomes o "
                "JOIN recommendation_impressions i ON i.id=o.impression_id "
                "WHERE i.candidate_id=?",
                (top_id,),
            )["count"]
            == 0
        )
        retracted_revisions = rows(
            "SELECT event_key, revision, event_type FROM recommendation_evidence_events "
            "WHERE candidate_id=? ORDER BY revision DESC",
            (top_id,),
        )
        assert any(
            item["revision"] >= 2 and item["event_type"] == removal_action
            for item in retracted_revisions
        )
        with connect() as con:
            retracted_bundle = load_decision_evidence(con, run_id)
            assert retracted_bundle is not None
            assert [
                item
                for item in retracted_bundle["outcomes"]
                if item["candidate_id"] == top_id
            ] == []

        after_report = build_report(load_rows(settings.db), bootstrap_iterations=10)
        expected_ndcg = 1.0 / math.log2(6)
        assert after_report["sample"]["ndcg_at_20"] == pytest.approx(expected_ndcg, abs=1e-4)
        assert (
            after_report["signal_diagnostics"]["shortlist_intent"]["ndcg_at_20"]
            == pytest.approx(expected_ndcg, abs=1e-4)
        )

        undone = client.post(
            f"/api/recommendations/{top_id}/undo",
            json={"decision_id": decision_id},
        )
        assert undone.status_code == 200
        assert undone.json() == {"id": top_id, "status": "imported"}

        live_restored = row(
            "SELECT o.label, o.label_kind, o.confidence "
            "FROM recommendation_outcomes o "
            "JOIN recommendation_impressions i ON i.id=o.impression_id "
            "WHERE i.candidate_id=?",
            (top_id,),
        )
        assert live_restored == {
            "label": 1.0,
            "label_kind": "librarr_import",
            "confidence": 0.7,
        }
        with connect() as con:
            restored_bundle = load_decision_evidence(con, run_id)
            assert restored_bundle is not None
            restored_archived = [
                item
                for item in restored_bundle["outcomes"]
                if item["candidate_id"] == top_id
            ]
            assert len(restored_archived) == 1
            assert restored_archived[0]["label"] == 1.0
            assert restored_archived[0]["label_kind"] == "librarr_import"
            assert restored_archived[0]["confidence"] == 0.7


@respx.mock
def test_two_runs_same_book_repeated_librarr_handoff_undo_and_archive_purge(database):
    import json

    from afterword_engine.database import connect
    from afterword_engine.decision_evidence import (
        load_decision_evidence,
        purge_recommendation_evidence,
        verify_decision_evidence_replay,
    )

    _configure_librarr()

    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE is_default=1 LIMIT 1"
        ).fetchone()[0]
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM candidate_quality")
        cand_ids: list[int] = []
        for idx in range(1, 5):
            cid = con.execute(
                "INSERT INTO candidates("
                "title,author,score,status,source_id,normalized_key"
                ") VALUES(?,?,?,?,?,?)",
                (
                    f"Multi-Run Orbit {idx}",
                    f"Orbit Author {idx}",
                    float(100 - idx),
                    "recommended",
                    source_id,
                    f"multi run orbit {idx}",
                ),
            ).lastrowid
            con.execute(
                "INSERT OR REPLACE INTO candidate_quality("
                "candidate_id,quality_status,quality_score,metadata_confidence,audited_at"
                ") VALUES(?,'accepted',0.96,0.92,CURRENT_TIMESTAMP)",
                (cid,),
            )
            cand_ids.append(int(cid))
        target_id = cand_ids[0]
        con.execute(
            "INSERT INTO notification_deliveries("
            "id,period_key,channel,status,recipient,candidate_ids"
            ") VALUES(?,?,?,?,?,?)",
            (
                "delivery-2026-w41",
                "2026-W41",
                "discord",
                "sent",
                "webhook",
                json.dumps([target_id, cand_ids[1]]),
            ),
        )

    wishlist_route = respx.post("http://librarr:5050/api/wishlist").mock(
        return_value=httpx.Response(201, json={"id": "wish-multi-1"})
    )
    download_route = respx.post("http://librarr:5050/api/download/audiobook").mock(
        return_value=httpx.Response(200, json={"queued": True})
    )

    with TestClient(app, headers=authenticated_headers()) as client:
        # Run 1: Digest Review exposure for target_id.
        digest_res = client.get("/api/digest/review", params={"period": "2026-W41"})
        assert digest_res.status_code == 200
        run_1 = digest_res.json()["recommendation_run_id"]
        assert isinstance(run_1, str) and len(run_1) >= 8
        assert [item["id"] for item in digest_res.json()["items"]] == [
            target_id,
            cand_ids[1],
        ]

        # Run 2: Discover overview exposure for the same book (target_id).
        overview_res = client.get("/api/overview", params={"recommendation_limit": 24})
        assert overview_res.status_code == 200
        run_2 = overview_res.json()["recommendation_run_id"]
        assert isinstance(run_2, str) and len(run_2) >= 8
        assert run_2 != run_1

        # Save under Run 1, then perform first Librarr handoff bound to Run 1.
        save_res = client.post(
            f"/api/recommendations/{target_id}/feedback",
            json={"action": "save", "run_id": run_1},
        )
        assert save_res.status_code == 200
        first_import = client.post(
            f"/api/recommendations/{target_id}/import",
            json={"run_id": run_1},
        )
        assert first_import.status_code == 200
        assert first_import.json()["status"] == "imported"
        assert wishlist_route.call_count == 1

        # Shortlist surface omits run_id on non-recommended items.
        after_import_overview = client.get(
            "/api/overview",
            params={"recommendation_limit": 24, "track_recommendations": "false"},
        ).json()
        shortlist_entry = next(
            item
            for item in after_import_overview["recommendations"]
            if item["id"] == target_id
        )
        assert shortlist_entry["status"] == "imported"
        assert shortlist_entry["recommendation_run_id"] == ""

        # Repeated Librarr handoff via duplicate import (empty run_id normalized) and
        # search/download stays idempotent on Run 1 without creating a second live outcome.
        duplicate_import = client.post(
            f"/api/recommendations/{target_id}/import",
            json={"run_id": ""},
        )
        assert duplicate_import.status_code == 200
        assert duplicate_import.json()["duplicate"] is True
        assert wishlist_route.call_count == 1

        first_download = client.post(
            "/api/librarr/download",
            json={
                "media_type": "audiobook",
                "result": {"id": "rel-multi-1", "title": "Multi-Run Orbit 1"},
                "candidate_id": target_id,
                "run_id": "",
            },
        )
        assert first_download.status_code == 200
        assert download_route.call_count == 1

        live_outcomes = rows(
            "SELECT i.run_id, o.label_kind, o.label, o.confidence "
            "FROM recommendation_outcomes o "
            "JOIN recommendation_impressions i ON i.id=o.impression_id "
            "WHERE i.candidate_id=? ORDER BY o.label_kind",
            (target_id,),
        )
        assert live_outcomes == [
            {
                "run_id": run_1,
                "label_kind": "explicit_feedback",
                "label": 1.0,
                "confidence": 0.8,
            },
            {
                "run_id": run_1,
                "label_kind": "librarr_import",
                "label": 1.0,
                "confidence": 0.7,
            },
        ]

        # Restore retracts Run 1 shortlist/import outcomes; Undo restores librarr_import on Run 1
        # (including when adaptive shortlist restore transitions the candidate to dormant 'new').
        restore_1 = client.post(
            f"/api/recommendations/{target_id}/feedback",
            json={"action": "restore"},
        )
        assert restore_1.status_code == 200
        restore_1_decision = restore_1.json()["decision_id"]
        with transaction() as con:
            con.execute("UPDATE candidates SET status='new' WHERE id=?", (target_id,))
        assert (
            row(
                "SELECT COUNT(*) count FROM recommendation_outcomes o "
                "JOIN recommendation_impressions i ON i.id=o.impression_id "
                "WHERE i.candidate_id=?",
                (target_id,),
            )["count"]
            == 0
        )

        undo_1 = client.post(
            f"/api/recommendations/{target_id}/undo",
            json={"decision_id": restore_1_decision},
        )
        assert undo_1.status_code == 200
        assert undo_1.json() == {"id": target_id, "status": "imported"}
        assert rows(
            "SELECT i.run_id, o.label_kind, o.label, o.confidence "
            "FROM recommendation_outcomes o "
            "JOIN recommendation_impressions i ON i.id=o.impression_id "
            "WHERE i.candidate_id=?",
            (target_id,),
        ) == [
            {
                "run_id": run_1,
                "label_kind": "librarr_import",
                "label": 1.0,
                "confidence": 0.7,
            }
        ]

        # Even after import -> restore -> undo, another Librarr download without run_id
        # sees the live Run 1 librarr_import outcome and does not duplicate onto Run 2.
        repeat_after_undo = client.post(
            "/api/librarr/download",
            json={
                "media_type": "audiobook",
                "result": {"id": "rel-multi-2", "title": "Multi-Run Orbit 1 Second"},
                "candidate_id": target_id,
            },
        )
        assert repeat_after_undo.status_code == 200
        assert rows(
            "SELECT i.run_id, o.label_kind FROM recommendation_outcomes o "
            "JOIN recommendation_impressions i ON i.id=o.impression_id "
            "WHERE i.candidate_id=?",
            (target_id,),
        ) == [{"run_id": run_1, "label_kind": "librarr_import"}]

        # Restore to Discover, then perform a fresh Librarr handoff bound to Run 2.
        restore_2 = client.post(
            f"/api/recommendations/{target_id}/feedback",
            json={"action": "restore"},
        )
        assert restore_2.status_code == 200
        second_handoff = client.post(
            "/api/librarr/download",
            json={
                "media_type": "audiobook",
                "result": {"id": "rel-multi-3", "title": "Multi-Run Orbit 1 Run 2"},
                "candidate_id": target_id,
                "run_id": run_2,
            },
        )
        assert second_handoff.status_code == 200
        assert second_handoff.json()["candidate"] == {"id": target_id, "status": "imported"}

        with connect() as con:
            bundle_1 = load_decision_evidence(con, run_1)
            bundle_2 = load_decision_evidence(con, run_2)
            assert bundle_1 is not None and bundle_2 is not None
            assert verify_decision_evidence_replay(bundle_1)["matches_archived"] is True
            assert verify_decision_evidence_replay(bundle_2)["matches_archived"] is True
            assert [
                item
                for item in bundle_1["outcomes"]
                if item["candidate_id"] == target_id
            ] == []
            assert [
                (item["candidate_id"], item["label_kind"], item["label"])
                for item in bundle_2["outcomes"]
                if item["candidate_id"] == target_id
            ] == [(target_id, "librarr_import", 1.0)]

        # Defer Run 2's imported book and undo: restores Run 2's librarr_import cleanly.
        defer_2 = client.post(
            f"/api/recommendations/{target_id}/feedback",
            json={"action": "maybe_later"},
        )
        assert defer_2.status_code == 200
        defer_2_decision = defer_2.json()["decision_id"]
        undo_2 = client.post(
            f"/api/recommendations/{target_id}/undo",
            json={"decision_id": defer_2_decision},
        )
        assert undo_2.status_code == 200
        assert undo_2.json() == {"id": target_id, "status": "imported"}
        assert rows(
            "SELECT i.run_id, o.label_kind FROM recommendation_outcomes o "
            "JOIN recommendation_impressions i ON i.id=o.impression_id "
            "WHERE i.candidate_id=?",
            (target_id,),
        ) == [{"run_id": run_2, "label_kind": "librarr_import"}]

        # Purge Run 1: Run 1 evidence is removed, while Run 2's live & archived
        # librarr_import outcome and unlinked retraction history remain intact.
        with transaction() as con:
            purged_1 = purge_recommendation_evidence(con, run_ids=[run_1])
            assert purged_1["runs_removed"] == 1
            assert load_decision_evidence(con, run_1) is None
            surviving_bundle_2 = load_decision_evidence(con, run_2)
            assert surviving_bundle_2 is not None
            assert verify_decision_evidence_replay(surviving_bundle_2)["matches_archived"] is True
            assert [
                (item["candidate_id"], item["label_kind"], item["label"])
                for item in surviving_bundle_2["outcomes"]
                if item["candidate_id"] == target_id
            ] == [(target_id, "librarr_import", 1.0)]

        # Purge Run 2 as well: once no run references target_id, orphaned unlinked
        # retraction/undo evidence rows are swept cleanly and late undo will not
        # fabricate an outcome.
        restore_3 = client.post(
            f"/api/recommendations/{target_id}/feedback",
            json={"action": "restore"},
        )
        assert restore_3.status_code == 200
        restore_3_decision = restore_3.json()["decision_id"]

        with transaction() as con:
            purged_2 = purge_recommendation_evidence(con, run_ids=[run_2])
            assert purged_2["runs_removed"] == 1
            assert load_decision_evidence(con, run_2) is None

        assert (
            row(
                "SELECT COUNT(*) count FROM recommendation_evidence_events WHERE candidate_id=?",
                (target_id,),
            )["count"]
            == 0
        )
        assert (
            row(
                "SELECT COUNT(*) count FROM recommendation_evidence_outcomes WHERE candidate_id=?",
                (target_id,),
            )["count"]
            == 0
        )

        # Undoing restore_3 after both runs are purged restores status='imported'
        # without raising or fabricating any outcome.
        undo_after_purge = client.post(
            f"/api/recommendations/{target_id}/undo",
            json={"decision_id": restore_3_decision},
        )
        assert undo_after_purge.status_code == 200
        assert undo_after_purge.json() == {"id": target_id, "status": "imported"}
        assert (
            row("SELECT COUNT(*) count FROM recommendation_outcomes")["count"] == 0
        )


