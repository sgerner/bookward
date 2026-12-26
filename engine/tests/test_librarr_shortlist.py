from datetime import datetime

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


def _without_valid_saved_at(payload: dict) -> dict:
    saved_at = payload.get("saved_at")
    assert isinstance(saved_at, str) and saved_at.endswith("Z"), payload
    parsed = datetime.fromisoformat(saved_at)
    assert parsed.tzinfo is not None
    return {key: value for key, value in payload.items() if key != "saved_at"}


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
    recommendations, run_id = tracked_recommendations(include_imported=True)
    assert 1 in {item["id"] for item in recommendations}
    if initial_status != "recommended":
        with transaction() as con:
            con.execute("UPDATE candidates SET status=? WHERE id=1", (initial_status,))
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
    assert _without_valid_saved_at(response.json()["candidate"]) == {"id": 1, "status": "imported"}
    assert second_download.status_code == 200
    assert _without_valid_saved_at(second_download.json()["candidate"]) == {"id": 1, "status": "imported"}
    assert second_download.json()["candidate"]["saved_at"] == response.json()["candidate"]["saved_at"]
    assert telemetry.status_code == 422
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
    _, run_id = tracked_recommendations(include_imported=True)
    with transaction() as con:
        con.execute("UPDATE candidates SET status='saved' WHERE id=1")
        con.execute("UPDATE candidates SET status='saved' WHERE id=2")
    route = respx.post("http://librarr:5050/api/wishlist").mock(
        return_value=httpx.Response(200, json={"id": "wishlist-1"})
    )

    with TestClient(app, headers=authenticated_headers()) as client:
        invalid_run = client.post("/api/recommendations/1/import", json={"run_id": "missing-run-1"})
        assert invalid_run.status_code == 400
        assert route.call_count == 0

        first = client.post("/api/recommendations/1/import", json={"run_id": run_id})
        second = client.post("/api/recommendations/1/import", json={"run_id": run_id})
        empty_run = client.post("/api/recommendations/2/import", json={"run_id": ""})

    assert first.status_code == 200
    assert _without_valid_saved_at(first.json()) == {"id": 1, "status": "imported", "remote_id": "wishlist-1"}
    assert second.status_code == 200
    assert _without_valid_saved_at(second.json()) == {"id": 1, "status": "imported", "remote_id": "wishlist-1", "duplicate": True}
    assert second.json()["saved_at"] == first.json()["saved_at"]
    assert empty_run.status_code == 200
    assert _without_valid_saved_at(empty_run.json()) == {"id": 2, "status": "imported", "remote_id": "wishlist-1"}
    assert route.call_count == 2
    assert row("SELECT status FROM candidates WHERE id=1")["status"] == "imported"
    events = rows("SELECT * FROM recommendation_events WHERE candidate_id=1 AND event_type='librarr_import'")
    assert len(events) == 1
    assert events[0]["source"] == "librarr"
    assert events[0]["run_id"] == run_id
    outcome = row("SELECT * FROM recommendation_outcomes WHERE event_id=?", (events[0]["id"],))
    assert outcome["label"] == 1.0
    assert outcome["label_kind"] == "librarr_import"
    assert outcome["confidence"] == 0.7
    fallback_event = row(
        "SELECT id,run_id FROM recommendation_events WHERE candidate_id=2 AND event_type='librarr_import'"
    )
    assert fallback_event["run_id"] is None
    fallback_outcome = row(
        "SELECT i.run_id,o.confidence FROM recommendation_outcomes o "
        "JOIN recommendation_impressions i ON i.id=o.impression_id WHERE o.event_id=?",
        (fallback_event["id"],),
    )
    assert fallback_outcome == {"run_id": run_id, "confidence": 0.7}


def test_remove_on_imported_shortlist_card_restores_to_discover_and_undo_restores_imported(database):
    _, run_id = tracked_recommendations(include_imported=True)
    with transaction() as con:
        con.execute("UPDATE candidates SET status='imported' WHERE id=1")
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


def test_adaptive_shortlist_restore_moves_non_restorable_books_to_dormant_new_and_supports_undo(database):
    import asyncio

    from afterword_engine.scoring import score_all

    with transaction() as con:
        disabled_source_id = con.execute(
            "INSERT INTO sources(kind,name,url,enabled) VALUES('rss','Paused Feed','https://example.test/paused.xml',0)"
        ).lastrowid
        genre_filtered_source_id = con.execute(
            "INSERT INTO sources(kind,name,url,enabled,filters) "
            "VALUES('rss','No Horror Feed','https://example.test/no-horror.xml',1,'{\"exclude_genres\":[\"Horror\"]}')"
        ).lastrowid
        con.execute("DELETE FROM candidate_sources WHERE candidate_id IN (1, 3, 4)")
        con.execute(
            "UPDATE candidates SET status='saved', source_id=? WHERE id=1",
            (disabled_source_id,),
        )
        con.execute("UPDATE candidate_quality SET quality_status='accepted' WHERE candidate_id=1")
        con.execute("UPDATE candidate_quality SET quality_status='quarantine' WHERE candidate_id=2")
        con.execute("UPDATE candidates SET status='imported' WHERE id=2")
        con.execute(
            "UPDATE candidates SET status='rejected', source_id=? WHERE id=3",
            (disabled_source_id,),
        )
        con.execute("UPDATE candidate_quality SET quality_status='accepted' WHERE candidate_id=3")
        con.execute(
            "UPDATE candidates SET status='saved', source_id=?, genres='[\"Horror\"]' WHERE id=4",
            (genre_filtered_source_id,),
        )
        con.execute("UPDATE candidate_quality SET quality_status='accepted' WHERE candidate_id=4")

    reads_before = row("SELECT COUNT(*) count FROM reads")["count"]

    with TestClient(app, headers=authenticated_headers()) as client:
        token = client.post(
            "/api/settings/api-tokens",
            json={"name": "Adaptive Shortlist", "scope": "read_write"},
        ).json()["token"]
        v1_headers = {"Authorization": f"Bearer {token}"}

        # History (rejected) still enforces _ensure_candidate_restorable HTTP 409.
        blocked_history = client.post("/api/recommendations/3/feedback", json={"action": "restore"})
        assert blocked_history.status_code == 409

        # Shortlist saved book from disabled source transitions to dormant 'new' without creating reads.
        removed_saved = client.post("/api/recommendations/1/feedback", json={"action": "restore"})
        assert removed_saved.status_code == 200
        saved_decision_id = removed_saved.json()["decision_id"]
        assert removed_saved.json() == {"id": 1, "status": "new", "decision_id": saved_decision_id}

        # Shortlist imported book failing quality checks transitions to dormant 'new' via /api/v1 as well.
        removed_imported = client.post(
            "/api/v1/recommendations/2/feedback",
            headers=v1_headers,
            json={"action": "restore"},
        )
        assert removed_imported.status_code == 200
        imported_decision_id = removed_imported.json()["decision_id"]
        assert removed_imported.json() == {"id": 2, "status": "new", "decision_id": imported_decision_id}

        # Shortlist saved book excluded by source genre filters also transitions to dormant 'new'.
        removed_filtered = client.post("/api/recommendations/4/feedback", json={"action": "restore"})
        assert removed_filtered.status_code == 200
        filtered_decision_id = removed_filtered.json()["decision_id"]
        assert removed_filtered.json() == {"id": 4, "status": "new", "decision_id": filtered_decision_id}

        assert row("SELECT status FROM candidates WHERE id=1")["status"] == "new"
        assert row("SELECT status FROM candidates WHERE id=2")["status"] == "new"
        assert row("SELECT status FROM candidates WHERE id=4")["status"] == "new"
        assert row("SELECT COUNT(*) count FROM reads")["count"] == reads_before

        # Dormant 'new' books do not surface in overview or recommendation endpoints.
        overview = client.get("/api/overview").json()
        overview_ids = {item["id"] for item in overview["recommendations"]} | {
            item["id"] for item in overview["decisions"]
        }
        assert {1, 2, 4}.isdisjoint(overview_ids)
        for status_filter in ("recommended", "saved", "imported", "all"):
            listed_ids = {
                item["id"]
                for item in client.get(f"/api/recommendations?status={status_filter}").json()
            }
            assert {1, 2, 4}.isdisjoint(listed_ids)

        # Undo restores previous saved and imported statuses even though current status is 'new'.
        undone_saved = client.post("/api/recommendations/1/undo", json={"decision_id": saved_decision_id})
        assert undone_saved.status_code == 200
        assert undone_saved.json() == {"id": 1, "status": "saved"}
        undone_imported = client.post("/api/recommendations/2/undo", json={"decision_id": imported_decision_id})
        assert undone_imported.status_code == 200
        assert undone_imported.json() == {"id": 2, "status": "imported"}
        undone_filtered = client.post("/api/recommendations/4/undo", json={"decision_id": filtered_decision_id})
        assert undone_filtered.status_code == 200
        assert undone_filtered.json() == {"id": 4, "status": "saved"}

        # Bulk restore and bulk undo also handle mixed/dormant Shortlist removals cleanly.
        bulk_removed = client.post(
            "/api/recommendations/bulk-feedback",
            json={"ids": [1, 2], "action": "restore"},
        )
        assert bulk_removed.status_code == 200
        assert bulk_removed.json()["status"] == "new"
        bulk_decisions = bulk_removed.json()["decisions"]
        assert row("SELECT status FROM candidates WHERE id=1")["status"] == "new"
        assert row("SELECT status FROM candidates WHERE id=2")["status"] == "new"

        bulk_undone = client.post(
            "/api/recommendations/bulk-undo",
            json={"decisions": bulk_decisions},
        )
        assert bulk_undone.status_code == 200
        assert row("SELECT status FROM candidates WHERE id=1")["status"] == "saved"
        assert row("SELECT status FROM candidates WHERE id=2")["status"] == "imported"

        # Remove 1 again, then re-enable its source and rescore: candidate 1 resurfaces in Discover.
        client.post("/api/recommendations/1/feedback", json={"action": "restore"})
        assert row("SELECT status FROM candidates WHERE id=1")["status"] == "new"
        with transaction() as con:
            con.execute("UPDATE sources SET enabled=1 WHERE id=?", (disabled_source_id,))
        asyncio.run(score_all())
        assert row("SELECT status FROM candidates WHERE id=1")["status"] == "recommended"


@respx.mock
def test_shortlist_restore_decoupled_from_librarr_handoffs_and_coordinates_outcomes_and_undo(database):
    from afterword_engine.decision_evidence import load_decision_evidence
    from afterword_engine.impression_fatigue import load_unacted_visible_impression_counts
    from afterword_engine.interaction_personalization import personalize_recommendations

    _configure_librarr()
    recommendations, run_id = tracked_recommendations(include_imported=True)
    assert {1, 2} <= {item["id"] for item in recommendations}
    respx.post("http://librarr:5050/api/wishlist").mock(
        return_value=httpx.Response(200, json={"id": "wishlist-keep-1"})
    )

    with TestClient(app, headers=authenticated_headers()) as client:
        # Candidate 2: explicit shortlist ('save') -> remove ('restore') -> undo restores explicit_feedback (1.0, 0.8).
        saved_two = client.post(
            "/api/recommendations/2/feedback",
            json={"action": "save", "run_id": run_id},
        )
        assert saved_two.status_code == 200
        assert (
            row(
                "SELECT label,label_kind,confidence FROM recommendation_outcomes o "
                "JOIN recommendation_events e ON e.id = o.event_id "
                "WHERE e.candidate_id=2 AND o.label_kind='explicit_feedback'"
            )
            == {"label": 1.0, "label_kind": "explicit_feedback", "confidence": 0.8}
        )
        removed_two = client.post(
            "/api/recommendations/2/feedback",
            json={"action": "restore", "run_id": run_id},
        )
        assert removed_two.status_code == 200
        assert (
            row(
                "SELECT COUNT(*) count FROM recommendation_outcomes o "
                "JOIN recommendation_events e ON e.id = o.event_id "
                "WHERE e.candidate_id=2 AND o.label_kind='explicit_feedback'"
            )["count"]
            == 0
        )
        undone_two = client.post(
            "/api/recommendations/2/undo",
            json={"decision_id": removed_two.json()["decision_id"]},
        )
        assert undone_two.status_code == 200
        assert undone_two.json() == {"id": 2, "status": "saved"}
        assert (
            row(
                "SELECT label,label_kind,confidence FROM recommendation_outcomes o "
                "JOIN recommendation_events e ON e.id = o.event_id "
                "WHERE e.candidate_id=2 AND o.label_kind='explicit_feedback'"
            )
            == {"label": 1.0, "label_kind": "explicit_feedback", "confidence": 0.8}
        )

        # Candidate 1: visible impression + shortlist + Librarr wishlist handoff.
        client.post(
            "/api/telemetry/events",
            json={
                "events": [
                    {
                        "event_key": "visible-before-import-1",
                        "candidate_id": 1,
                        "run_id": run_id,
                        "event_type": "impression_visible",
                        "visible_ms": 1500,
                    }
                ]
            },
        )
        saved_one = client.post(
            "/api/recommendations/1/feedback",
            json={"action": "save", "run_id": run_id},
        )
        assert saved_one.status_code == 200
        imported = client.post("/api/recommendations/1/import", json={"run_id": run_id})
        assert imported.status_code == 200

        # Insert an unrelated pending format handoff row to prove shortlist restore is decoupled from librarr_imports.
        with transaction() as con:
            con.execute(
                "INSERT INTO librarr_imports(candidate_id,idempotency_key,status,remote_id) "
                "VALUES(1,'other-format-pending','pending','')"
            )

        removed_one = client.post(
            "/api/recommendations/1/feedback",
            json={"action": "restore", "run_id": run_id},
        )
        assert removed_one.status_code == 200
        restore_decision_id = removed_one.json()["decision_id"]

        # Explicit save and librarr_import outcomes are cleared on restore while librarr_imports ledger stays intact.
        assert (
            row(
                "SELECT COUNT(*) count FROM recommendation_outcomes o "
                "JOIN recommendation_events e ON e.id = o.event_id "
                "WHERE e.candidate_id=1 AND o.label_kind IN ('explicit_feedback', 'librarr_import')"
            )["count"]
            == 0
        )
        assert row("SELECT COUNT(*) count FROM librarr_imports WHERE candidate_id=1")["count"] == 2

        with transaction() as con:
            evidence_after = load_decision_evidence(con, run_id)
            unacted = load_unacted_visible_impression_counts(con)
        assert not any(
            item["candidate_id"] == 1
            and item["label_kind"] in {"explicit_feedback", "librarr_import"}
            for item in evidence_after["outcomes"]
        )
        # Restore remains neutral for impression fatigue.
        assert 1 not in unacted

        # Undo restores candidate 1 to 'imported' with attributed run_id without duplicating the 0.7 librarr_import outcome.
        undone_one = client.post(
            "/api/recommendations/1/undo",
            json={"decision_id": restore_decision_id},
        )
        assert undone_one.status_code == 200
        assert undone_one.json() == {"id": 1, "status": "imported"}
        assert (
            row(
                "SELECT COUNT(*) count FROM recommendation_outcomes o "
                "JOIN recommendation_events e ON e.id = o.event_id "
                "WHERE e.candidate_id=1 AND o.label_kind='librarr_import'"
            )["count"]
            == 1
        )
        undo_event = row(
            "SELECT event_type,run_id,source FROM recommendation_events WHERE event_key=?",
            (f"undo-feedback:{restore_decision_id}",),
        )
        assert undo_event == {"event_type": "librarr_import", "run_id": run_id, "source": "ui_undo"}

    # Restore alone creates no positive/negative affinity bias in interaction personalization.
    personalized, diagnostics = personalize_recommendations(
        [{"id": 2, "title": "Peer Book", "author": "A Writer", "genres": ["Fiction"], "score": 70.0, "status": "recommended"}],
        [{"candidate_id": 1, "event_type": "restore", "created_at": "2026-04-01 12:00:00"}],
    )
    assert diagnostics["applied"] is False
    assert personalized[0]["score"] == 70.0


@respx.mock
def test_wishlist_retry_idempotency_by_book_and_media_format_and_concurrent_restore_guard(database):
    from afterword_engine.librarr import wishlist_idempotency_key

    _configure_librarr()
    _, run_id = tracked_recommendations(include_imported=True)
    with transaction() as con:
        con.execute("UPDATE candidates SET status='saved' WHERE id IN (1, 2)")

    primary_calls: list[dict] = []
    secondary_calls: list[dict] = []
    fail_next_primary = True

    def handle_primary(request: httpx.Request) -> httpx.Response:
        nonlocal fail_next_primary
        import json as _json

        payload = _json.loads(request.content.decode("utf-8"))
        call = {
            "payload": payload,
            "idempotency_key": request.headers.get("idempotency-key", ""),
            "api_key": request.headers.get("x-api-key", ""),
        }
        primary_calls.append(call)
        if fail_next_primary:
            fail_next_primary = False
            return httpx.Response(503, json={"detail": "upstream unavailable"})
        return httpx.Response(200, json={"id": f"primary-{len(primary_calls)}"})

    def handle_secondary(request: httpx.Request) -> httpx.Response:
        import json as _json

        payload = _json.loads(request.content.decode("utf-8"))
        secondary_calls.append(
            {
                "payload": payload,
                "idempotency_key": request.headers.get("idempotency-key", ""),
            }
        )
        return httpx.Response(200, json={"id": f"secondary-{len(secondary_calls)}"})

    respx.post("http://librarr:5050/api/wishlist").mock(side_effect=handle_primary)
    respx.post("http://librarr:5051/api/wishlist").mock(side_effect=handle_secondary)

    with TestClient(app, headers=authenticated_headers()) as client:
        # 1. First audiobook wishlist attempt fails (502): status stays 'saved' and ledger records 'failed'.
        failed_attempt = client.post("/api/recommendations/1/import", json={"run_id": run_id})
        assert failed_attempt.status_code == 502
        assert row("SELECT status FROM candidates WHERE id=1")["status"] == "saved"
        failed_ledger = row("SELECT status,idempotency_key,error FROM librarr_imports WHERE candidate_id=1")
        assert failed_ledger["status"] == "failed"
        assert failed_ledger["error"]
        assert len(primary_calls) == 1
        first_key = primary_calls[0]["idempotency_key"]
        assert "test-key" not in first_key
        assert first_key == failed_ledger["idempotency_key"]

        # 2. Retry for the same (book, audiobook) reuses the EXACT same Idempotency-Key and transitions failed -> complete.
        retried = client.post("/api/recommendations/1/import", json={"run_id": run_id})
        assert retried.status_code == 200
        assert _without_valid_saved_at(retried.json()) == {"id": 1, "status": "imported", "remote_id": "primary-2"}
        assert len(primary_calls) == 2
        assert primary_calls[1]["idempotency_key"] == first_key
        assert primary_calls[1]["payload"]["media_type"] == "audiobook"
        assert row("SELECT status,remote_id,error FROM librarr_imports WHERE idempotency_key=?", (first_key,)) == {
            "status": "complete",
            "remote_id": "primary-2",
            "error": None,
        }

        # 3. Rotating API key, non-canonical URL casing/slash, and normalized_key drift still hit the same book+format scope.
        with transaction() as con:
            con.execute("UPDATE settings SET value='HTTP://LIBRARR:5050/' WHERE key='librarr_url'")
            con.execute("UPDATE settings SET value=? WHERE key='librarr_api_key'", (seal("rotated-secret-key"),))
            con.execute("UPDATE candidates SET normalized_key='drifted-key-1' WHERE id=1")
        duplicate_same_scope = client.post("/api/recommendations/1/import", json={"run_id": run_id})
        assert duplicate_same_scope.status_code == 200
        assert _without_valid_saved_at(duplicate_same_scope.json()) == {
            "id": 1,
            "status": "imported",
            "remote_id": "primary-2",
            "duplicate": True,
        }
        assert len(primary_calls) == 2

        # 4. Removing from Shortlist (restore) and re-shortlisting (save) preserves the completed handoff:
        #    re-importing the same (book, audiobook) returns duplicate=True with zero upstream requests,
        #    while re-recording the active librarr_import outcome that restore cleared.
        restored = client.post("/api/recommendations/1/feedback", json={"action": "restore"})
        assert restored.status_code == 200
        assert row("SELECT COUNT(*) count FROM librarr_imports WHERE idempotency_key=?", (first_key,))["count"] == 1
        resaved = client.post("/api/recommendations/1/feedback", json={"action": "save"})
        assert resaved.status_code == 200
        reimported_same_format = client.post("/api/recommendations/1/import", json={"run_id": run_id})
        assert reimported_same_format.status_code == 200
        assert _without_valid_saved_at(reimported_same_format.json()) == {
            "id": 1,
            "status": "imported",
            "remote_id": "primary-2",
            "duplicate": True,
        }
        assert len(primary_calls) == 2
        assert (
            row("SELECT COUNT(*) count FROM recommendation_outcomes o JOIN recommendation_events e ON e.id=o.event_id WHERE e.candidate_id=1 AND o.label_kind='librarr_import'")[
                "count"
            ]
            == 1
        )

        # 5. Another candidate row for the same canonical book (title + author) also deduplicates by book + media format.
        cand_one = row("SELECT title,author,source_id FROM candidates WHERE id=1")
        with transaction() as con:
            dup_cid = int(
                con.execute(
                    "INSERT INTO candidates(source_id,title,author,normalized_key,status,score) "
                    "VALUES(?,?,?,'alt-edition-key','saved',50.0)",
                    (cand_one["source_id"], f"  {cand_one['title']} ", cand_one["author"]),
                ).lastrowid
            )
            con.execute(
                "INSERT INTO candidate_quality(candidate_id,quality_status) VALUES(?,'accepted') "
                "ON CONFLICT(candidate_id) DO UPDATE SET quality_status='accepted'",
                (dup_cid,),
            )
        dup_cand_import = client.post(f"/api/recommendations/{dup_cid}/import")
        assert dup_cand_import.status_code == 200
        assert _without_valid_saved_at(dup_cand_import.json()) == {
            "id": dup_cid,
            "status": "imported",
            "remote_id": "primary-2",
            "duplicate": True,
        }
        assert len(primary_calls) == 2

        # 6. Same book with a DIFFERENT media format ('ebook') generates a distinct Idempotency-Key and posts to Librarr.
        ebook_import = client.post(
            "/api/recommendations/1/import",
            json={"run_id": run_id, "media_type": "ebook"},
        )
        assert ebook_import.status_code == 200
        assert _without_valid_saved_at(ebook_import.json()) == {"id": 1, "status": "imported", "remote_id": "primary-3"}
        assert len(primary_calls) == 3
        assert primary_calls[2]["payload"]["media_type"] == "ebook"
        assert primary_calls[2]["idempotency_key"] != first_key
        assert (
            row(
                "SELECT COUNT(*) count FROM recommendation_outcomes o "
                "JOIN recommendation_events e ON e.id = o.event_id "
                "WHERE e.candidate_id=1 AND o.label_kind='librarr_import'"
            )["count"]
            == 1
        )

        # 7. Different book (candidate 2) with 'audiobook' generates a distinct Idempotency-Key and posts to Librarr.
        other_book_import = client.post(
            "/api/recommendations/2/import",
            json={"run_id": run_id, "media_type": "audiobook"},
        )
        assert other_book_import.status_code == 200
        assert _without_valid_saved_at(other_book_import.json()) == {"id": 2, "status": "imported", "remote_id": "primary-4"}
        assert len(primary_calls) == 4
        assert primary_calls[3]["idempotency_key"] not in {
            first_key,
            primary_calls[2]["idempotency_key"],
        }

        # 8. Pending handoff for (book 2, ebook) blocks duplicate (book 2, ebook) with 409,
        #    while pointing librarr_url at a second Librarr endpoint dispatches independently.
        cand_two = row("SELECT title,author FROM candidates WHERE id=2")
        from afterword_engine.identity import book_identity

        pending_ebook_key = wishlist_idempotency_key(
            book_key=book_identity(cand_two["title"], cand_two["author"]),
            media_type="ebook",
            service_url="http://librarr:5050",
        )
        with transaction() as con:
            con.execute(
                "INSERT INTO librarr_imports(candidate_id,idempotency_key,status) VALUES(2,?,'pending')",
                (pending_ebook_key,),
            )
        pending_conflict = client.post(
            "/api/recommendations/2/import",
            json={"media_type": "ebook"},
        )
        assert pending_conflict.status_code == 409
        assert "already being imported" in pending_conflict.json()["detail"].lower()

        # 9. If a candidate leaves the shortlist concurrently while POST /api/wishlist is in flight,
        #    completion records librarr_imports='complete' without overwriting candidates.status back to 'imported'.
        def restore_during_inflight(request: httpx.Request) -> httpx.Response:
            secondary_calls.append({"idempotency_key": request.headers.get("idempotency-key", "")})
            with transaction() as con:
                con.execute("UPDATE candidates SET status='recommended' WHERE id=1")
            return httpx.Response(200, json={"id": "secondary-race-1"})

        respx.post("http://librarr:5051/api/wishlist").mock(side_effect=restore_during_inflight)
        with transaction() as con:
            con.execute("UPDATE settings SET value='http://librarr:5051' WHERE key='librarr_url'")
        raced = client.post("/api/recommendations/1/import", json={"media_type": "ebook"})
        assert raced.status_code == 200
        assert raced.json() == {"id": 1, "status": "recommended", "remote_id": "secondary-race-1"}
        assert row("SELECT status FROM candidates WHERE id=1")["status"] == "recommended"
        assert (
            row("SELECT status FROM librarr_imports WHERE remote_id='secondary-race-1'")["status"]
            == "complete"
        )


@respx.mock
def test_direct_download_retry_idempotency_by_book_and_media_format(database):
    _configure_librarr()
    _, run_id = tracked_recommendations(include_imported=True)

    ebook_keys: list[str] = []
    audio_keys: list[str] = []
    fail_first = True

    def handle_ebook(request: httpx.Request) -> httpx.Response:
        nonlocal fail_first
        ebook_keys.append(request.headers.get("idempotency-key", ""))
        if fail_first:
            fail_first = False
            return httpx.Response(502, json={"detail": "temporary indexer error"})
        return httpx.Response(200, json={"id": f"ebook-{len(ebook_keys)}"})

    def handle_audio(request: httpx.Request) -> httpx.Response:
        audio_keys.append(request.headers.get("idempotency-key", ""))
        return httpx.Response(200, json={"id": f"audio-{len(audio_keys)}"})

    respx.post("http://librarr:5050/api/download").mock(side_effect=handle_ebook)
    respx.post("http://librarr:5050/api/download/audiobook").mock(side_effect=handle_audio)

    shared_result = {"id": "work-shared-99", "score": 96}

    with TestClient(app, headers=authenticated_headers()) as client:
        # 1. Failed ebook download followed by retry reuses the exact same Idempotency-Key.
        first_fail = client.post(
            "/api/librarr/download",
            json={
                "media_type": "ebook",
                "candidate_id": 1,
                "run_id": run_id,
                "result": shared_result,
            },
        )
        assert first_fail.status_code == 502

        with transaction() as con:
            con.execute("UPDATE settings SET value='HTTP://LIBRARR:5050/' WHERE key='librarr_url'")
            con.execute("UPDATE settings SET value=? WHERE key='librarr_api_key'", (seal("rotated-dl-key"),))

        retry_ok = client.post(
            "/api/librarr/download",
            json={
                "media_type": "ebook",
                "candidate_id": 1,
                "run_id": run_id,
                "result": shared_result,
            },
        )
        assert retry_ok.status_code == 200
        assert _without_valid_saved_at(retry_ok.json()["candidate"]) == {"id": 1, "status": "imported"}
        assert len(ebook_keys) == 2
        assert ebook_keys[0] == ebook_keys[1]

        # 2. Same book + same upstream result id in audiobook format uses a distinct Idempotency-Key.
        audio_ok = client.post(
            "/api/librarr/download",
            json={
                "media_type": "audiobook",
                "candidate_id": 1,
                "run_id": run_id,
                "result": shared_result,
            },
        )
        assert audio_ok.status_code == 200
        assert len(audio_keys) == 1
        assert audio_keys[0] != ebook_keys[0]

        # 3. Different book (candidate_id=2) with the same minimal result dict uses a distinct Idempotency-Key.
        other_book_ok = client.post(
            "/api/librarr/download",
            json={
                "media_type": "ebook",
                "candidate_id": 2,
                "run_id": run_id,
                "result": shared_result,
            },
        )
        assert other_book_ok.status_code == 200
        assert len(ebook_keys) == 3
        assert ebook_keys[2] not in {ebook_keys[0], audio_keys[0]}


@respx.mock
def test_import_waitlist_supports_discovered_and_second_format_across_internal_and_v1_routes(
    database, monkeypatch
):
    from uuid import uuid4

    monkeypatch.setattr(settings, "librarr_allowed_hosts", "librarr")
    _configure_librarr()
    with transaction() as con:
        con.execute("INSERT OR REPLACE INTO settings(key,value,secret) VALUES('librarr_media_type','audiobook',0)")
        con.execute("UPDATE candidates SET status='recommended' WHERE id IN (1, 2)")
        con.execute("UPDATE candidates SET status='rejected' WHERE id=3")

    recommendations, run_id = tracked_recommendations(include_imported=True)
    assert {1, 2}.issubset({item["id"] for item in recommendations})

    primary_calls: list[dict] = []
    secondary_calls: list[dict] = []

    def handle_primary(request: httpx.Request) -> httpx.Response:
        import json as _json

        payload = _json.loads(request.content.decode("utf-8"))
        primary_calls.append(
            {
                "idempotency_key": request.headers.get("idempotency-key", ""),
                "payload": payload,
            }
        )
        return httpx.Response(200, json={"id": f"wl-primary-{len(primary_calls)}"})

    def handle_secondary(request: httpx.Request) -> httpx.Response:
        import json as _json

        payload = _json.loads(request.content.decode("utf-8"))
        secondary_calls.append(
            {
                "idempotency_key": request.headers.get("idempotency-key", ""),
                "payload": payload,
            }
        )
        return httpx.Response(200, json={"id": f"wl-secondary-{len(secondary_calls)}"})

    respx.post("http://librarr:5050/api/wishlist").mock(side_effect=handle_primary)
    respx.post("http://librarr:5051/api/wishlist").mock(side_effect=handle_secondary)

    with TestClient(app, headers=authenticated_headers()) as client:
        token = client.post(
            "/api/settings/api-tokens",
            json={"name": f"wl-{uuid4().hex[:8]}", "scope": "read_write"},
        ).json()["token"]
        v1_headers = {"Authorization": f"Bearer {token}"}

        # 1. Discovered ('recommended') book waitlisted from search modal with explicit 'ebook'
        #    succeeds without 409 and places the book onto the shortlist ('imported').
        discovered_ebook = client.post(
            "/api/recommendations/1/import",
            json={"run_id": run_id, "media_type": "ebook"},
        )
        assert discovered_ebook.status_code == 200
        assert _without_valid_saved_at(discovered_ebook.json()) == {
            "id": 1,
            "status": "imported",
            "remote_id": "wl-primary-1",
        }
        assert row("SELECT status FROM candidates WHERE id=1")["status"] == "imported"
        assert len(primary_calls) == 1
        assert primary_calls[0]["payload"]["media_type"] == "ebook"
        ebook_key = primary_calls[0]["idempotency_key"]

        # 2. Repeating the same (book 1, ebook, librarr:5050) returns duplicate=True without calling Librarr.
        duplicate_ebook = client.post(
            "/api/recommendations/1/import",
            json={"run_id": run_id, "media_type": "ebook"},
        )
        assert duplicate_ebook.status_code == 200
        assert _without_valid_saved_at(duplicate_ebook.json()) == {
            "id": 1,
            "status": "imported",
            "remote_id": "wl-primary-1",
            "duplicate": True,
        }
        assert duplicate_ebook.json()["saved_at"] == discovered_ebook.json()["saved_at"]
        assert len(primary_calls) == 1

        # 3. Second-format waitlist ('audiobook') on the now-'imported' book succeeds without 409,
        #    uses a distinct Idempotency-Key, and triggers a fresh POST /api/wishlist.
        second_format = client.post(
            "/api/recommendations/1/import",
            json={"run_id": run_id, "media_type": "audiobook"},
        )
        assert second_format.status_code == 200
        assert _without_valid_saved_at(second_format.json()) == {
            "id": 1,
            "status": "imported",
            "remote_id": "wl-primary-2",
        }
        assert second_format.json()["saved_at"] == discovered_ebook.json()["saved_at"]
        assert len(primary_calls) == 2
        assert primary_calls[1]["payload"]["media_type"] == "audiobook"
        assert primary_calls[1]["idempotency_key"] != ebook_key

        # 4. External v1 route accepts optional media_type for a discovered book, places it on shortlist,
        #    and rejects unsupported media_type values.
        v1_discovered = client.post(
            "/api/v1/recommendations/2/import",
            headers=v1_headers,
            json={"run_id": run_id, "media_type": "ebook"},
        )
        assert v1_discovered.status_code == 200
        assert _without_valid_saved_at(v1_discovered.json()) == {
            "id": 2,
            "status": "imported",
            "remote_id": "wl-primary-3",
        }
        assert row("SELECT status FROM candidates WHERE id=2")["status"] == "imported"
        assert primary_calls[2]["payload"]["media_type"] == "ebook"

        v1_duplicate = client.post(
            "/api/v1/recommendations/2/import",
            headers=v1_headers,
            json={"media_type": "ebook"},
        )
        assert v1_duplicate.status_code == 200
        assert v1_duplicate.json()["duplicate"] is True
        assert len(primary_calls) == 3

        v1_invalid_format = client.post(
            "/api/v1/recommendations/2/import",
            headers=v1_headers,
            json={"media_type": "vinyl"},
        )
        assert v1_invalid_format.status_code == 400

        # 5. Rejected books still require shortlisting first (409).
        rejected_import = client.post(
            "/api/recommendations/3/import",
            json={"media_type": "ebook"},
        )
        assert rejected_import.status_code == 409

        # 6. Switching librarr_url produces a distinct Idempotency-Key for (book 1, ebook) and posts to the new server.
        with transaction() as con:
            con.execute("UPDATE settings SET value='http://librarr:5051' WHERE key='librarr_url'")
            con.execute("UPDATE settings SET value=? WHERE key='librarr_api_key'", (seal(uuid4().hex),))
        different_server = client.post(
            "/api/recommendations/1/import",
            json={"media_type": "ebook"},
        )
        assert different_server.status_code == 200
        assert _without_valid_saved_at(different_server.json()) == {
            "id": 1,
            "status": "imported",
            "remote_id": "wl-secondary-1",
        }
        assert len(secondary_calls) == 1
        assert secondary_calls[0]["idempotency_key"] != ebook_key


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
        second_id = cand_ids[1]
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
                json.dumps([target_id, second_id]),
            ),
        )

    wishlist_route = respx.post("http://librarr:5050/api/wishlist").mock(
        return_value=httpx.Response(201, json={"id": "wish-multi-1"})
    )
    download_route = respx.post("http://librarr:5050/api/download/audiobook").mock(
        return_value=httpx.Response(200, json={"queued": True})
    )

    with TestClient(app, headers=authenticated_headers()) as client:
        # Run 1: Digest Review exposure for target_id and second_id.
        digest_res = client.get("/api/digest/review", params={"period": "2026-W41"})
        assert digest_res.status_code == 200
        run_1 = digest_res.json()["recommendation_run_id"]
        assert isinstance(run_1, str) and len(run_1) >= 8
        assert [item["id"] for item in digest_res.json()["items"]] == [
            target_id,
            second_id,
        ]

        # Run 2: Discover overview exposure for the same books (target_id, second_id, ...).
        overview_res = client.get("/api/overview", params={"recommendation_limit": 24})
        assert overview_res.status_code == 200
        run_2 = overview_res.json()["recommendation_run_id"]
        assert isinstance(run_2, str) and len(run_2) >= 8
        assert run_2 != run_1

        # Save target_id under Run 1, then perform first Librarr handoff bound to Run 1.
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

        # Shortlist surface hydrates originating active save run_id on saved/imported items.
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
        assert shortlist_entry["recommendation_run_id"] == run_1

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

        # Restore clears explicit_feedback and librarr_import outcomes;
        # Undo restores status='imported' (even from dormant 'new') with Run 1 provenance and no duplicates.
        restore_1 = client.post(
            f"/api/recommendations/{target_id}/feedback",
            json={"action": "restore"},
        )
        assert restore_1.status_code == 200
        restore_1_decision = restore_1.json()["decision_id"]
        with transaction() as con:
            con.execute("UPDATE candidates SET status='new' WHERE id=?", (target_id,))
        assert (
            rows(
                "SELECT i.run_id, o.label_kind, o.label, o.confidence "
                "FROM recommendation_outcomes o "
                "JOIN recommendation_impressions i ON i.id=o.impression_id "
                "WHERE i.candidate_id=?",
                (target_id,),
            )
            == []
        )

        undo_1 = client.post(
            f"/api/recommendations/{target_id}/undo",
            json={"decision_id": restore_1_decision},
        )
        assert undo_1.status_code == 200
        assert undo_1.json() == {"id": target_id, "status": "imported"}
        assert row(
            "SELECT event_type, run_id, source FROM recommendation_events WHERE event_key=?",
            (f"undo-feedback:{restore_1_decision}",),
        ) == {"event_type": "librarr_import", "run_id": run_1, "source": "ui_undo"}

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

        # Perform a Run 2 Librarr handoff on second_id (Discover direct download) and an
        # unlinked Librarr handoff on cand_ids[2] (fallback to Run 2), then defer and undo both.
        third_id = cand_ids[2]
        second_handoff = client.post(
            "/api/librarr/download",
            json={
                "media_type": "audiobook",
                "result": {"id": "rel-multi-second", "title": "Multi-Run Orbit 2"},
                "candidate_id": second_id,
                "run_id": run_2,
            },
        )
        assert second_handoff.status_code == 200
        assert _without_valid_saved_at(second_handoff.json()["candidate"]) == {"id": second_id, "status": "imported"}

        pass_2 = client.post(
            f"/api/recommendations/{second_id}/feedback",
            json={"action": "reject"},
        )
        assert pass_2.status_code == 200
        pass_2_decision = pass_2.json()["decision_id"]
        undo_2 = client.post(
            f"/api/recommendations/{second_id}/undo",
            json={"decision_id": pass_2_decision},
        )
        assert undo_2.status_code == 200
        assert undo_2.json() == {"id": second_id, "status": "imported"}
        assert row(
            "SELECT event_type, run_id, source FROM recommendation_events WHERE event_key=?",
            (f"undo-feedback:{pass_2_decision}",),
        ) == {"event_type": "librarr_import", "run_id": run_2, "source": "ui_undo"}

        third_handoff = client.post(
            "/api/librarr/download",
            json={
                "media_type": "audiobook",
                "result": {"id": "rel-multi-third", "title": "Multi-Run Orbit 3"},
                "candidate_id": third_id,
            },
        )
        assert third_handoff.status_code == 200
        pass_3 = client.post(
            f"/api/recommendations/{third_id}/feedback",
            json={"action": "reject"},
        )
        assert pass_3.status_code == 200
        pass_3_decision = pass_3.json()["decision_id"]
        undo_3 = client.post(
            f"/api/recommendations/{third_id}/undo",
            json={"decision_id": pass_3_decision},
        )
        assert undo_3.status_code == 200
        assert undo_3.json() == {"id": third_id, "status": "imported"}
        assert row(
            "SELECT event_type, run_id, source FROM recommendation_events WHERE event_key=?",
            (f"undo-feedback:{pass_3_decision}",),
        ) == {"event_type": "librarr_import", "run_id": None, "source": "ui_undo"}
        assert rows(
            "SELECT i.run_id, o.label_kind, o.confidence FROM recommendation_outcomes o "
            "JOIN recommendation_impressions i ON i.id=o.impression_id "
            "WHERE i.candidate_id=?",
            (third_id,),
        ) == [{"run_id": run_2, "label_kind": "librarr_import", "confidence": 0.7}]

        with connect() as con:
            bundle_1 = load_decision_evidence(con, run_1)
            bundle_2 = load_decision_evidence(con, run_2)
            assert bundle_1 is not None and bundle_2 is not None
            assert bundle_1["capture_status"] == "incomplete"
            assert bundle_1["reason"] == "digest_subset"
            assert verify_decision_evidence_replay(bundle_2)["matches_archived"] is True
            assert [
                (item["candidate_id"], item["label_kind"], item["label"], item["confidence"])
                for item in bundle_2["outcomes"]
                if item["candidate_id"] == second_id
            ] == [(second_id, "librarr_import", 1.0, 0.7)]

        # Purge Run 1: Run 1 evidence is removed, while Run 2's live & archived
        # librarr_import outcome and replay parity remain intact.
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
                if item["candidate_id"] == second_id
            ] == [(second_id, "librarr_import", 1.0)]

        # Save + unlinked restore on second_id, then purge Run 2: once no run references
        # target_id, second_id, or third_id, orphaned unlinked retraction/undo evidence rows
        # are swept cleanly and late undo will not fabricate an outcome.
        save_before_purge = client.post(
            f"/api/recommendations/{second_id}/feedback",
            json={"action": "save", "run_id": run_2},
        )
        assert save_before_purge.status_code == 200
        restore_3 = client.post(
            f"/api/recommendations/{second_id}/feedback",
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
                "SELECT COUNT(*) count FROM recommendation_evidence_events WHERE candidate_id IN (?, ?, ?)",
                (target_id, second_id, third_id),
            )["count"]
            == 0
        )
        assert (
            row(
                "SELECT COUNT(*) count FROM recommendation_evidence_outcomes WHERE candidate_id IN (?, ?, ?)",
                (target_id, second_id, third_id),
            )["count"]
            == 0
        )

        # Undoing restore_3 after both runs are purged restores status='saved'
        # without raising or fabricating any outcome.
        undo_after_purge = client.post(
            f"/api/recommendations/{second_id}/undo",
            json={"decision_id": restore_3_decision},
        )
        assert undo_after_purge.status_code == 200
        assert undo_after_purge.json() == {"id": second_id, "status": "saved"}
        assert (
            row("SELECT COUNT(*) count FROM recommendation_outcomes")["count"] == 0
        )


@respx.mock
def test_librarr_search_stream_and_download_offload_dns_pin_public_ip_and_preserve_allowlist(
    database, monkeypatch
):
    import asyncio
    import socket
    import threading
    from afterword_engine import librarr as librarr_module

    public_ip = "93.184.216.34"
    dns_threads: list[int] = []

    def offloop_getaddrinfo(host, port, *_args, **_kwargs):
        dns_threads.append(threading.get_ident())
        normalized = str(host).lower().rstrip(".")
        if normalized == "librarr.example":
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (public_ip, port))]
        if normalized == "127.0.0.1.nip.io":
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))]
        raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")

    monkeypatch.setattr(socket, "getaddrinfo", offloop_getaddrinfo)
    observed_client_kwargs: list[dict] = []
    real_async_client = httpx.AsyncClient

    def spy_client(*args, **kwargs):
        observed_client_kwargs.append(dict(kwargs))
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", spy_client)

    search_route = respx.get(f"https://{public_ip}:8443/api/search/audiobooks").mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": "application/json"},
            json={"results": [{"id": "r1", "title": "Pinned Book"}]},
        )
    )
    stream_route = respx.get(f"https://{public_ip}:8443/api/search/audiobooks/stream").mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=b"data: {\"results\": []}\n\n",
        )
    )
    download_route = respx.post(f"https://{public_ip}:8443/api/download/audiobook").mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": "application/json"},
            json={"queued": True},
        )
    )

    cfg = {
        "librarr_url": "https://librarr.example:8443",
        "librarr_api_key": "k",
        "librarr_allowed_hosts": "",
    }

    async def exercise_public():
        loop_tid = threading.get_ident()
        found = await librarr_module.search(cfg, "Ursula Le Guin", "audiobook")
        stream_client, stream_resp = await librarr_module.open_search_stream(
            cfg, "Ursula Le Guin", "audiobook"
        )
        try:
            stream_body = await stream_resp.aread()
            stream_req_url = str(stream_resp.request.url)
        finally:
            await stream_resp.aclose()
            await stream_client.aclose()
        dl = await librarr_module.download(
            cfg, {"id": "r1", "title": "Pinned Book"}, "audiobook", "idem-1"
        )
        return loop_tid, found, stream_body, stream_req_url, dl

    loop_tid, found, stream_body, stream_req_url, dl = asyncio.run(exercise_public())
    assert found["results"] == [{"id": "r1", "title": "Pinned Book"}]
    assert b"results" in stream_body
    assert stream_req_url == "https://librarr.example:8443/api/search/audiobooks/stream?[redacted]"
    assert dl == {"queued": True}
    assert len(dns_threads) == 3
    assert all(tid != loop_tid for tid in dns_threads)

    for route in (search_route, stream_route, download_route):
        assert route.call_count == 1
        sent = route.calls[0].request
        assert sent.url.host == public_ip
        assert sent.url.port == 8443
        assert sent.headers["host"] == "librarr.example:8443"
        assert sent.extensions["sni_hostname"] == "librarr.example"

    assert len(observed_client_kwargs) == 3
    for kwargs in observed_client_kwargs:
        assert kwargs.get("follow_redirects") is False
        assert kwargs.get("trust_env") is False

    # Connection errors sanitize the pinned IP literal and query parameters.
    respx.routes.clear()
    respx.get(f"https://{public_ip}:8443/api/search/audiobooks").mock(
        side_effect=httpx.ConnectTimeout(
            f"Timed out connecting to {public_ip}:8443 for https://{public_ip}:8443/api/search/audiobooks?q=secret-query"
        )
    )
    with pytest.raises(httpx.ConnectTimeout) as timeout_exc:
        asyncio.run(librarr_module.search(cfg, "secret-query", "audiobook"))
    assert public_ip not in str(timeout_exc.value)
    assert "secret-query" not in str(timeout_exc.value)
    assert "librarr.example" in str(timeout_exc.value)

    # Unallowlisted DNS rebinding to loopback fails closed before sending HTTP.
    with pytest.raises(ValueError, match="Private, loopback, and link-local"):
        asyncio.run(
            librarr_module.search(
                {
                    "librarr_url": "https://127.0.0.1.nip.io",
                    "librarr_api_key": "k",
                    "librarr_allowed_hosts": "",
                },
                "Dune",
                "ebook",
            )
        )

    # Allowlisted host connects directly to hostname without calling socket.getaddrinfo.
    respx.routes.clear()
    dns_threads.clear()
    allow_route = respx.get("http://librarr:5050/api/search").mock(
        return_value=httpx.Response(200, json={"results": []})
    )
    allow_res = asyncio.run(
        librarr_module.search(
            {
                "librarr_url": "http://librarr:5050",
                "librarr_api_key": "k",
                "librarr_allowed_hosts": "librarr",
            },
            "Dune",
            "ebook",
        )
    )
    assert allow_res == {"results": [], "media_type": "ebook"}
    assert dns_threads == []
    assert allow_route.call_count == 1
    assert allow_route.calls[0].request.url.host == "librarr"


@respx.mock
def test_import_librarr_resolves_target_off_loop_before_transaction_and_pins_wishlist(
    database, monkeypatch
):
    import socket
    import sqlite3
    import threading
    from contextlib import contextmanager
    import afterword_engine.main as main_module
    from afterword_engine.database import seal

    public_ip = "93.184.216.34"
    events: list[str] = []
    dns_threads: list[int] = []

    def assert_sqlite_unlocked():
        probe = sqlite3.connect(settings.db, timeout=0.05, isolation_level=None)
        try:
            probe.execute("BEGIN IMMEDIATE")
            probe.execute("ROLLBACK")
        finally:
            probe.close()

    real_transaction = main_module.transaction

    @contextmanager
    def tracked_transaction():
        events.append("transaction_enter")
        with real_transaction() as con:
            yield con
        events.append("transaction_exit")

    def tracked_getaddrinfo(host, port, *_args, **_kwargs):
        events.append("dns_resolve")
        dns_threads.append(threading.get_ident())
        assert_sqlite_unlocked()
        if str(host).lower().rstrip(".") == "librarr.example":
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (public_ip, port))]
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))]

    monkeypatch.setattr(main_module, "transaction", tracked_transaction)
    monkeypatch.setattr(socket, "getaddrinfo", tracked_getaddrinfo)
    monkeypatch.setattr(settings, "librarr_allowed_hosts", "")

    with real_transaction() as con:
        con.execute(
            "INSERT OR REPLACE INTO settings(key,value,secret) VALUES('librarr_url','https://librarr.example:8443',0)"
        )
        con.execute(
            "INSERT OR REPLACE INTO settings(key,value,secret) VALUES('librarr_api_key',?,1)",
            (seal("k"),),
        )
        con.execute("UPDATE candidates SET status='saved' WHERE id=1")

    def handle_wishlist(request: httpx.Request) -> httpx.Response:
        events.append("http_wishlist")
        assert_sqlite_unlocked()
        assert request.url.host == public_ip
        assert request.url.port == 8443
        assert request.headers["host"] == "librarr.example:8443"
        assert request.extensions["sni_hostname"] == "librarr.example"
        return httpx.Response(201, json={"id": "pinned-wish-1"})

    wishlist_route = respx.post(f"https://{public_ip}:8443/api/wishlist").mock(
        side_effect=handle_wishlist
    )

    with TestClient(app, headers=authenticated_headers()) as client:
        imported = client.post("/api/recommendations/1/import", json={"media_type": "ebook"})
        assert imported.status_code == 200
        assert _without_valid_saved_at(imported.json()) == {
            "id": 1,
            "status": "imported",
            "remote_id": "pinned-wish-1",
        }
        assert wishlist_route.call_count == 1
        assert len(dns_threads) == 1
        assert events.index("dns_resolve") < events.index("transaction_enter")
        assert events == [
            "dns_resolve",
            "transaction_enter",
            "transaction_exit",
            "http_wishlist",
            "transaction_enter",
            "transaction_exit",
        ]

        # Unallowlisted loopback/private target fails with 502 before entering transaction().
        events.clear()
        with real_transaction() as con:
            con.execute(
                "INSERT OR REPLACE INTO settings(key,value,secret) VALUES('librarr_url','https://127.0.0.1.nip.io',0)"
            )
            con.execute("UPDATE candidates SET status='saved' WHERE id=2")
        blocked = client.post("/api/recommendations/2/import", json={"media_type": "ebook"})
        assert blocked.status_code == 502
        assert events == ["dns_resolve"]
        assert row("SELECT COUNT(*) count FROM librarr_imports WHERE candidate_id=2")["count"] == 0


@respx.mock
def test_librarr_connection_test_probes_authenticated_endpoint_without_mutating_settings(database):
    probe_route = respx.get("http://librarr:5050/api/search/audiobooks").mock(
        return_value=httpx.Response(200, json={"results": []})
    )
    ebook_probe_route = respx.get("http://librarr:5050/api/search").mock(
        return_value=httpx.Response(401, json={"detail": "Invalid X-Api-Key: bad-key-99"})
    )

    with TestClient(app, headers=authenticated_headers()) as client:
        # 1. Explicit URL + key succeeds without persisting settings or writing librarr_imports
        ok = client.post(
            "/api/settings/librarr/test",
            json={
                "url": "http://librarr:5050",
                "api_key": "probe-key-1",
                "media_type": "audiobook",
            },
        )
        assert ok.status_code == 200
        body = ok.json()
        assert body["ok"] is True
        assert body["checked"] is True
        assert body["media_type"] == "audiobook"
        assert isinstance(body["latency_ms"], int) and body["latency_ms"] >= 0
        assert probe_route.call_count == 1
        assert probe_route.calls[0].request.headers["x-api-key"] == "probe-key-1"
        assert row("SELECT value FROM settings WHERE key='librarr_url'") is None
        assert row("SELECT COUNT(*) count FROM librarr_imports")["count"] == 0

        # 2. 401 auth failure returns 401 and never leaks the API key
        rejected = client.post(
            "/api/settings/librarr/test",
            json={
                "url": "http://librarr:5050",
                "api_key": "bad-key-99",
                "media_type": "ebook",
            },
        )
        assert rejected.status_code == 401
        assert "bad-key-99" not in rejected.text
        assert ebook_probe_route.call_count == 1

        # 3. Unallowlisted private LAN host is rejected with 400 before outbound HTTP
        blocked = client.post(
            "/api/settings/librarr/test",
            json={
                "url": "http://192.168.1.42:5050",
                "api_key": "probe-key-1",
                "media_type": "audiobook",
            },
        )
        assert blocked.status_code == 400

        # 4. Saved credentials can be reused for the same canonical origin, not a different origin
        _configure_librarr()
        same_origin = client.post(
            "/api/settings/librarr/test",
            json={
                "url": "http://LIBRARR:5050/",
                "api_key": "",
                "media_type": "audiobook",
            },
        )
        assert same_origin.status_code == 200
        assert probe_route.call_count == 2
        assert probe_route.calls[1].request.headers["x-api-key"] == "test-key"

        other_origin_route = respx.get("http://librarr:5051/api/search/audiobooks").mock(
            return_value=httpx.Response(200, json={"results": []})
        )
        changed_origin = client.post(
            "/api/settings/librarr/test",
            json={
                "url": "http://librarr:5051",
                "api_key": "",
                "media_type": "audiobook",
            },
        )
        assert changed_origin.status_code == 400
        assert "new Librarr API key" in changed_origin.json()["detail"]
        assert other_origin_route.call_count == 0


def test_settings_merge_enforces_origin_scoped_librarr_api_key_reuse(database):
    _configure_librarr()
    with TestClient(app, headers=authenticated_headers()) as client:
        # Same canonical origin with blank key preserves the saved key
        same = client.put(
            "/api/settings",
            json={
                "librarr_url": "http://LIBRARR:5050/",
                "librarr_api_key": "",
                "librarr_media_type": "ebook",
            },
        )
        assert same.status_code == 200
        assert same.json()["settings"]["librarr_api_key_set"] is True
        assert same.json()["settings"]["librarr_media_type"] == "ebook"

        # Different origin with blank key is rejected (never reuses saved key across origins)
        changed = client.put(
            "/api/settings",
            json={
                "librarr_url": "http://librarr:5051",
                "librarr_api_key": "",
                "librarr_media_type": "ebook",
            },
        )
        assert changed.status_code == 400
        assert "new Librarr API key" in changed.json()["detail"]

        # Different origin with a fresh key succeeds
        updated = client.put(
            "/api/settings",
            json={
                "librarr_url": "http://librarr:5051",
                "librarr_api_key": "fresh-key-2",
                "librarr_media_type": "audiobook",
            },
        )
        assert updated.status_code == 200
        assert updated.json()["settings"]["librarr_url"] == "http://librarr:5051"
        assert updated.json()["settings"]["librarr_api_key_set"] is True


@respx.mock
def test_librarr_download_and_wishlist_persist_handoffs_and_expose_local_history(database):
    _configure_librarr()
    with transaction() as con:
        con.execute("UPDATE candidates SET status='saved' WHERE id=1")

    respx.post("http://librarr:5050/api/download").mock(
        return_value=httpx.Response(200, json={"id": "dl-ebook-1"})
    )
    respx.post("http://librarr:5050/api/wishlist").mock(
        return_value=httpx.Response(200, json={"id": "wl-audio-1"})
    )

    with TestClient(app, headers=authenticated_headers()) as client:
        dl = client.post(
            "/api/librarr/download",
            json={
                "media_type": "ebook",
                "candidate_id": 1,
                "result": {
                    "id": "ED-EPUB-1",
                    "title": "A Book (EPUB)",
                    "author": "A Writer",
                    "media_type": "ebook",
                },
            },
        )
        assert dl.status_code == 200
        dl_handoff = dl.json()["handoff"]
        assert dl_handoff["media_type"] == "ebook"
        assert dl_handoff["handoff_kind"] == "download"
        assert dl_handoff["result_identity"] == "ebook:ed-epub-1"
        assert dl_handoff["result_title"] == "A Book (EPUB)"

        wl = client.post(
            "/api/recommendations/1/import",
            json={"media_type": "audiobook"},
        )
        assert wl.status_code == 200

        # Query local SQLite handoffs with no extra upstream Librarr routes
        history = client.get("/api/librarr/handoffs", params={"candidate_id": 1})
        assert history.status_code == 200
        payload = history.json()
        assert payload["candidate_id"] == 1
        assert "ebook:ed-epub-1" in payload["result_identities"]
        kinds = {(item["media_type"], item["handoff_kind"]) for item in payload["handoffs"]}
        assert ("ebook", "download") in kinds
        assert ("audiobook", "wishlist") in kinds


def test_wishlist_import_recovers_after_cancelled_outbound_call(database, monkeypatch):
    import asyncio
    import afterword_engine.main as main_mod
    from afterword_engine.identity import book_identity
    from afterword_engine.librarr import wishlist_idempotency_key

    _configure_librarr()
    with transaction() as con:
        con.execute("UPDATE candidates SET status='saved' WHERE id=1")
    cand = row("SELECT title,author FROM candidates WHERE id=1")
    expected_key = wishlist_idempotency_key(
        book_key=book_identity(cand["title"], cand["author"]),
        media_type="audiobook",
        service_url="http://librarr:5050",
    )

    seen_keys: list[str] = []

    async def fake_send_pinned_bytes_async(method, target, **kwargs):
        seen_keys.append(kwargs["headers"]["Idempotency-Key"])
        if len(seen_keys) == 1:
            raise asyncio.CancelledError()
        return httpx.Response(200), b'{"id": "wl-recovered-cancel"}'

    monkeypatch.setattr(main_mod, "send_pinned_bytes_async", fake_send_pinned_bytes_async)

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(
            main_mod.import_librarr(
                1,
                main_mod.LibrarrImportIn(media_type="audiobook"),
            )
        )

    failed_row = row(
        "SELECT status,error FROM librarr_imports WHERE idempotency_key=?",
        (expected_key,),
    )
    assert failed_row is not None
    assert failed_row["status"] == "failed"
    assert "interrupted" in (failed_row["error"] or "").lower()

    with TestClient(app, headers=authenticated_headers()) as client:
        retried = client.post(
            "/api/recommendations/1/import",
            json={"media_type": "audiobook"},
        )
    assert retried.status_code == 200
    assert _without_valid_saved_at(retried.json()) == {"id": 1, "status": "imported", "remote_id": "wl-recovered-cancel"}
    assert seen_keys == [expected_key, expected_key]
    completed_row = row(
        "SELECT status,remote_id,error FROM librarr_imports WHERE idempotency_key=?",
        (expected_key,),
    )
    assert completed_row["status"] == "complete"
    assert completed_row["remote_id"] == "wl-recovered-cancel"
    assert completed_row["error"] is None


def test_wishlist_import_recovers_after_unexpected_error_and_guards_completed_row(database, monkeypatch):
    import asyncio
    import afterword_engine.main as main_mod
    from afterword_engine.identity import book_identity
    from afterword_engine.librarr import wishlist_idempotency_key

    _configure_librarr()
    with transaction() as con:
        con.execute("UPDATE candidates SET status='saved' WHERE id IN (1, 2)")
    cand_one = row("SELECT title,author FROM candidates WHERE id=1")
    cand_two = row("SELECT title,author FROM candidates WHERE id=2")
    key_one = wishlist_idempotency_key(
        book_key=book_identity(cand_one["title"], cand_one["author"]),
        media_type="audiobook",
        service_url="http://librarr:5050",
    )
    key_two = wishlist_idempotency_key(
        book_key=book_identity(cand_two["title"], cand_two["author"]),
        media_type="ebook",
        service_url="http://librarr:5050",
    )

    seen_keys: list[str] = []

    async def fake_send_pinned_bytes_async(method, target, **kwargs):
        key = kwargs["headers"]["Idempotency-Key"]
        seen_keys.append(key)
        if key == key_one and len(seen_keys) == 1:
            raise RuntimeError("unexpected transport crash")
        if key == key_two:
            # Simulate a concurrent completion committing before cancellation unwinds.
            with transaction() as con:
                con.execute(
                    "UPDATE librarr_imports SET status='complete', remote_id='wl-done-concurrent' "
                    "WHERE idempotency_key=?",
                    (key_two,),
                )
            raise asyncio.CancelledError()
        return httpx.Response(200), b'{"id": "wl-recovered-runtime"}'

    monkeypatch.setattr(main_mod, "send_pinned_bytes_async", fake_send_pinned_bytes_async)

    with pytest.raises(RuntimeError, match="unexpected transport crash"):
        asyncio.run(
            main_mod.import_librarr(
                1,
                main_mod.LibrarrImportIn(media_type="audiobook"),
            )
        )

    failed_row = row("SELECT status,error FROM librarr_imports WHERE idempotency_key=?", (key_one,))
    assert failed_row["status"] == "failed"
    assert "unexpected transport crash" in (failed_row["error"] or "")

    with TestClient(app, headers=authenticated_headers()) as client:
        retried = client.post(
            "/api/recommendations/1/import",
            json={"media_type": "audiobook"},
        )
    assert retried.status_code == 200
    assert _without_valid_saved_at(retried.json()) == {"id": 1, "status": "imported", "remote_id": "wl-recovered-runtime"}
    assert seen_keys == [key_one, key_one]

    # Late cancellation after row transitioned to complete must not revert status back to failed.
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(
            main_mod.import_librarr(
                2,
                main_mod.LibrarrImportIn(media_type="ebook"),
            )
        )
    preserved = row("SELECT status,remote_id FROM librarr_imports WHERE idempotency_key=?", (key_two,))
    assert preserved["status"] == "complete"
    assert preserved["remote_id"] == "wl-done-concurrent"


@respx.mock
def test_wishlist_import_reclaims_stale_pending_row_and_rejects_fresh_pending_row(database):
    from afterword_engine.identity import book_identity
    from afterword_engine.librarr import wishlist_idempotency_key
    from afterword_engine.main import LIBRARR_WISHLIST_PENDING_TTL_SECONDS

    _configure_librarr()
    with transaction() as con:
        con.execute("UPDATE candidates SET status='saved' WHERE id IN (1, 2)")
    cand_one = row("SELECT title,author FROM candidates WHERE id=1")
    cand_two = row("SELECT title,author FROM candidates WHERE id=2")
    stale_key = wishlist_idempotency_key(
        book_key=book_identity(cand_one["title"], cand_one["author"]),
        media_type="audiobook",
        service_url="http://librarr:5050",
    )
    fresh_key = wishlist_idempotency_key(
        book_key=book_identity(cand_two["title"], cand_two["author"]),
        media_type="ebook",
        service_url="http://librarr:5050",
    )

    sent_keys: list[str] = []

    def handle_wishlist(request: httpx.Request) -> httpx.Response:
        sent_keys.append(request.headers.get("idempotency-key", ""))
        return httpx.Response(200, json={"id": "wl-reclaimed-1"})

    respx.post("http://librarr:5050/api/wishlist").mock(side_effect=handle_wishlist)

    with TestClient(app, headers=authenticated_headers()) as client:
        with transaction() as con:
            con.execute(
                "INSERT INTO librarr_imports(candidate_id,idempotency_key,status,updated_at) "
                "VALUES(1,?,'pending',datetime('now', ?))",
                (stale_key, f"-{LIBRARR_WISHLIST_PENDING_TTL_SECONDS + 30} seconds"),
            )
            con.execute(
                "INSERT INTO librarr_imports(candidate_id,idempotency_key,status) VALUES(2,?,'pending')",
                (fresh_key,),
            )

        # Fresh pending row still returns HTTP 409 without dispatching upstream.
        fresh_resp = client.post(
            "/api/recommendations/2/import",
            json={"media_type": "ebook"},
        )
        assert fresh_resp.status_code == 409
        assert "already being imported" in fresh_resp.json()["detail"].lower()
        assert sent_keys == []

        # Stale pending row is reclaimed in place with the same Idempotency-Key.
        stale_resp = client.post(
            "/api/recommendations/1/import",
            json={"media_type": "audiobook"},
        )
        assert stale_resp.status_code == 200
        assert _without_valid_saved_at(stale_resp.json()) == {"id": 1, "status": "imported", "remote_id": "wl-reclaimed-1"}
        assert sent_keys == [stale_key]
        reclaimed = row("SELECT status,remote_id,error FROM librarr_imports WHERE idempotency_key=?", (stale_key,))
        assert reclaimed["status"] == "complete"
        assert reclaimed["remote_id"] == "wl-reclaimed-1"
        assert reclaimed["error"] is None


@respx.mock
def test_engine_lifespan_resets_orphaned_pending_librarr_imports_on_startup(database):
    from afterword_engine.identity import book_identity
    from afterword_engine.librarr import wishlist_idempotency_key

    _configure_librarr()
    with transaction() as con:
        con.execute("UPDATE candidates SET status='saved' WHERE id IN (1, 2)")
    cand_one = row("SELECT title,author FROM candidates WHERE id=1")
    cand_two = row("SELECT title,author FROM candidates WHERE id=2")
    orphan_key = wishlist_idempotency_key(
        book_key=book_identity(cand_one["title"], cand_one["author"]),
        media_type="audiobook",
        service_url="http://librarr:5050",
    )
    complete_key = wishlist_idempotency_key(
        book_key=book_identity(cand_two["title"], cand_two["author"]),
        media_type="ebook",
        service_url="http://librarr:5050",
    )

    with transaction() as con:
        con.execute(
            "INSERT INTO librarr_imports(candidate_id,idempotency_key,status,updated_at) VALUES(1,?,'pending', '2000-01-01 00:00:00')",
            (orphan_key,),
        )
        con.execute(
            "INSERT INTO librarr_imports(candidate_id,idempotency_key,status,remote_id) VALUES(2,?,'complete','already-done')",
            (complete_key,),
        )

    with transaction() as con:
        con.execute(
            "INSERT INTO librarr_imports(candidate_id,idempotency_key,status) "
            "VALUES(2,?,?)",
            ("fresh-foreign-attempt", "pending"),
        )

    sent_keys: list[str] = []

    def handle_wishlist(request: httpx.Request) -> httpx.Response:
        sent_keys.append(request.headers.get("idempotency-key", ""))
        return httpx.Response(200, json={"id": "wl-after-restart"})

    respx.post("http://librarr:5050/api/wishlist").mock(side_effect=handle_wishlist)

    # Entering TestClient triggers _engine_lifespan startup recovery before serving traffic.
    with TestClient(app, headers=authenticated_headers()) as client:
        recovered = row("SELECT status,error FROM librarr_imports WHERE idempotency_key=?", (orphan_key,))
        assert recovered["status"] == "failed"
        assert "expired" in (recovered["error"] or "").lower()

        untouched = row("SELECT status,remote_id FROM librarr_imports WHERE idempotency_key=?", (complete_key,))
        assert untouched["status"] == "complete"
        assert untouched["remote_id"] == "already-done"
        fresh = row(
            "SELECT status FROM librarr_imports WHERE idempotency_key=?",
            ("fresh-foreign-attempt",),
        )
        assert fresh["status"] == "pending"


        retried = client.post(
            "/api/recommendations/1/import",
            json={"media_type": "audiobook"},
        )
        assert retried.status_code == 200
        assert _without_valid_saved_at(retried.json()) == {"id": 1, "status": "imported", "remote_id": "wl-after-restart"}
        assert sent_keys == [orphan_key]


@respx.mock
def test_waitlist_import_accepts_checked_candidates_across_internal_and_v1_endpoints(database):
    from afterword_engine.scoring import DORMANT_CHECK_STATUS, _ensure_manual_check_source

    _configure_librarr()
    with transaction() as con:
        manual_source_id = _ensure_manual_check_source(con)
        checked_id = int(
            con.execute(
                "INSERT INTO candidates(source_id,title,author,normalized_key,status,score) "
                "VALUES(?,'Checked Orbit','Ada Writer','checked-orbit-1',?,62.0)",
                (manual_source_id, DORMANT_CHECK_STATUS),
            ).lastrowid
        )
        dup_checked_id = int(
            con.execute(
                "INSERT INTO candidates(source_id,title,author,normalized_key,status,score) "
                "VALUES(?,'  Checked Orbit ','Ada Writer','checked-orbit-dup',?,62.0)",
                (manual_source_id, DORMANT_CHECK_STATUS),
            ).lastrowid
        )
        checked_v1_id = int(
            con.execute(
                "INSERT INTO candidates(source_id,title,author,normalized_key,status,score) "
                "VALUES(?,'Checked Signal','Ben Author','checked-signal-1',?,64.0)",
                (manual_source_id, DORMANT_CHECK_STATUS),
            ).lastrowid
        )
        dup_checked_v1_id = int(
            con.execute(
                "INSERT INTO candidates(source_id,title,author,normalized_key,status,score) "
                "VALUES(?,'  Checked Signal ','Ben Author','checked-signal-dup',?,64.0)",
                (manual_source_id, DORMANT_CHECK_STATUS),
            ).lastrowid
        )

    calls: list[dict] = []

    def handle_wishlist(request: httpx.Request) -> httpx.Response:
        calls.append({"idempotency_key": request.headers.get("idempotency-key", "")})
        return httpx.Response(200, json={"id": f"wl-checked-{len(calls)}"})

    respx.post("http://librarr:5050/api/wishlist").mock(side_effect=handle_wishlist)

    with TestClient(app, headers=authenticated_headers()) as client:
        token = client.post(
            "/api/settings/api-tokens",
            json={"name": "Checked Waitlist", "scope": "read_write"},
        ).json()["token"]
        v1_headers = {"Authorization": f"Bearer {token}"}

        # 1. First-time waitlist import of a 'checked' candidate via internal endpoint.
        first_internal = client.post(
            f"/api/recommendations/{checked_id}/import",
            json={"media_type": "ebook"},
        )
        assert first_internal.status_code == 200
        assert _without_valid_saved_at(first_internal.json()) == {"id": checked_id, "status": "imported", "remote_id": "wl-checked-1"}
        assert row("SELECT status FROM candidates WHERE id=?", (checked_id,))["status"] == "imported"
        assert len(calls) == 1
        assert (
            row(
                "SELECT COUNT(*) count FROM recommendation_events "
                "WHERE candidate_id=? AND event_type='librarr_import'",
                (checked_id,),
            )["count"]
            == 1
        )

        # 2. Duplicate completed waitlist key for a 'checked' candidate transitions it to 'imported' without upstream calls.
        dup_internal = client.post(
            f"/api/recommendations/{dup_checked_id}/import",
            json={"media_type": "ebook"},
        )
        assert dup_internal.status_code == 200
        assert _without_valid_saved_at(dup_internal.json()) == {
            "id": dup_checked_id,
            "status": "imported",
            "remote_id": "wl-checked-1",
            "duplicate": True,
        }
        assert row("SELECT status FROM candidates WHERE id=?", (dup_checked_id,))["status"] == "imported"
        assert len(calls) == 1

        # 3. First-time and duplicate waitlist import of 'checked' candidates via /api/v1 endpoint.
        first_v1 = client.post(
            f"/api/v1/recommendations/{checked_v1_id}/import",
            headers=v1_headers,
            json={"media_type": "audiobook"},
        )
        assert first_v1.status_code == 200
        assert _without_valid_saved_at(first_v1.json()) == {"id": checked_v1_id, "status": "imported", "remote_id": "wl-checked-2"}
        assert row("SELECT status FROM candidates WHERE id=?", (checked_v1_id,))["status"] == "imported"
        assert len(calls) == 2

        dup_v1 = client.post(
            f"/api/v1/recommendations/{dup_checked_v1_id}/import",
            headers=v1_headers,
            json={"media_type": "audiobook"},
        )
        assert dup_v1.status_code == 200
        assert _without_valid_saved_at(dup_v1.json()) == {
            "id": dup_checked_v1_id,
            "status": "imported",
            "remote_id": "wl-checked-2",
            "duplicate": True,
        }
        assert row("SELECT status FROM candidates WHERE id=?", (dup_checked_v1_id,))["status"] == "imported"
        assert len(calls) == 2

        # 4. Non-eligible statuses still return HTTP 409 without hitting Librarr.
        for rejected_status in ("dismissed", "maybe_later", "new", "read"):
            with transaction() as con:
                con.execute("UPDATE candidates SET status=? WHERE id=3", (rejected_status,))
            resp = client.post("/api/recommendations/3/import", json={"media_type": "ebook"})
            assert resp.status_code == 409
            resp_v1 = client.post(
                "/api/v1/recommendations/3/import",
                headers=v1_headers,
                json={"media_type": "ebook"},
            )
            assert resp_v1.status_code == 409
        assert len(calls) == 2


@respx.mock
def test_waitlist_import_checked_candidate_concurrent_status_change_races(database):
    from afterword_engine.scoring import DORMANT_CHECK_STATUS, _ensure_manual_check_source

    _configure_librarr()
    with transaction() as con:
        manual_source_id = _ensure_manual_check_source(con)
        checked_read_id = int(
            con.execute(
                "INSERT INTO candidates(source_id,title,author,normalized_key,status,score) "
                "VALUES(?,'Race Read Book','Race Author A','race-read-1',?,55.0)",
                (manual_source_id, DORMANT_CHECK_STATUS),
            ).lastrowid
        )
        checked_dismissed_id = int(
            con.execute(
                "INSERT INTO candidates(source_id,title,author,normalized_key,status,score) "
                "VALUES(?,'Race Dismissed Book','Race Author B','race-dismissed-1',?,55.0)",
                (manual_source_id, DORMANT_CHECK_STATUS),
            ).lastrowid
        )
        saved_manual_id = int(
            con.execute(
                "INSERT INTO candidates(source_id,title,author,normalized_key,status,score) "
                "VALUES(?,'Race Saved Manual','Race Author C','race-saved-1','saved',55.0)",
                (manual_source_id,),
            ).lastrowid
        )
        imported_manual_id = int(
            con.execute(
                "INSERT INTO candidates(source_id,title,author,normalized_key,status,score) "
                "VALUES(?,'Race Imported Manual','Race Author D','race-imported-1','imported',55.0)",
                (manual_source_id,),
            ).lastrowid
        )

    with TestClient(app, headers=authenticated_headers()) as client:
        token = client.post(
            "/api/settings/api-tokens",
            json={"name": "Checked Race", "scope": "read_write"},
        ).json()["token"]
        v1_headers = {"Authorization": f"Bearer {token}"}

        # 1. Checked candidate concurrently marked 'read' while wishlist request is in flight:
        #    preserves 'read' and records librarr_imports='complete'.
        def mark_read_during_inflight(request: httpx.Request) -> httpx.Response:
            with transaction() as con:
                con.execute("UPDATE candidates SET status='read' WHERE id=?", (checked_read_id,))
            return httpx.Response(200, json={"id": "wl-race-read"})

        respx.post("http://librarr:5050/api/wishlist").mock(side_effect=mark_read_during_inflight)
        raced_read = client.post(
            f"/api/recommendations/{checked_read_id}/import",
            json={"media_type": "ebook"},
        )
        assert raced_read.status_code == 200
        assert raced_read.json() == {"id": checked_read_id, "status": "read", "remote_id": "wl-race-read"}
        assert row("SELECT status FROM candidates WHERE id=?", (checked_read_id,))["status"] == "read"
        assert row("SELECT status FROM librarr_imports WHERE remote_id='wl-race-read'")["status"] == "complete"

        # 2. Checked candidate concurrently marked 'dismissed' while wishlist request is in flight (via /api/v1):
        #    preserves 'dismissed' and records librarr_imports='complete'.
        def mark_dismissed_during_inflight(request: httpx.Request) -> httpx.Response:
            with transaction() as con:
                con.execute("UPDATE candidates SET status='dismissed' WHERE id=?", (checked_dismissed_id,))
            return httpx.Response(200, json={"id": "wl-race-dismissed"})

        respx.post("http://librarr:5050/api/wishlist").mock(side_effect=mark_dismissed_during_inflight)
        raced_dismissed = client.post(
            f"/api/v1/recommendations/{checked_dismissed_id}/import",
            headers=v1_headers,
            json={"media_type": "ebook"},
        )
        assert raced_dismissed.status_code == 200
        assert raced_dismissed.json() == {
            "id": checked_dismissed_id,
            "status": "dismissed",
            "remote_id": "wl-race-dismissed",
        }
        assert row("SELECT status FROM candidates WHERE id=?", (checked_dismissed_id,))["status"] == "dismissed"
        assert row("SELECT status FROM librarr_imports WHERE remote_id='wl-race-dismissed'")["status"] == "complete"

        # 3. Saved manual-check candidate concurrently restored back to 'checked' while wishlist request is in flight:
        #    eligible_completion_statuses ('saved', 'imported') excludes 'checked' and preserves the restore.
        def restore_saved_to_checked_during_inflight(request: httpx.Request) -> httpx.Response:
            with transaction() as con:
                con.execute(
                    "UPDATE candidates SET status=? WHERE id=?",
                    (DORMANT_CHECK_STATUS, saved_manual_id),
                )
            return httpx.Response(200, json={"id": "wl-race-restore-saved"})

        respx.post("http://librarr:5050/api/wishlist").mock(side_effect=restore_saved_to_checked_during_inflight)
        raced_saved = client.post(
            f"/api/recommendations/{saved_manual_id}/import",
            json={"media_type": "ebook"},
        )
        assert raced_saved.status_code == 200
        assert raced_saved.json() == {
            "id": saved_manual_id,
            "status": DORMANT_CHECK_STATUS,
            "remote_id": "wl-race-restore-saved",
        }
        assert row("SELECT status FROM candidates WHERE id=?", (saved_manual_id,))["status"] == DORMANT_CHECK_STATUS
        assert row("SELECT status FROM librarr_imports WHERE remote_id='wl-race-restore-saved'")["status"] == "complete"

        # 4. Imported manual-check candidate concurrently restored back to 'checked' while wishlist request is in flight:
        #    eligible_completion_statuses ('saved', 'imported') excludes 'checked' and preserves the restore.
        def restore_imported_to_checked_during_inflight(request: httpx.Request) -> httpx.Response:
            with transaction() as con:
                con.execute(
                    "UPDATE candidates SET status=? WHERE id=?",
                    (DORMANT_CHECK_STATUS, imported_manual_id),
                )
            return httpx.Response(200, json={"id": "wl-race-restore-imported"})

        respx.post("http://librarr:5050/api/wishlist").mock(side_effect=restore_imported_to_checked_during_inflight)
        raced_imported = client.post(
            f"/api/v1/recommendations/{imported_manual_id}/import",
            headers=v1_headers,
            json={"media_type": "audiobook"},
        )
        assert raced_imported.status_code == 200
        assert raced_imported.json() == {
            "id": imported_manual_id,
            "status": DORMANT_CHECK_STATUS,
            "remote_id": "wl-race-restore-imported",
        }
        assert row("SELECT status FROM candidates WHERE id=?", (imported_manual_id,))["status"] == DORMANT_CHECK_STATUS
        assert (
            row("SELECT status FROM librarr_imports WHERE remote_id='wl-race-restore-imported'")["status"]
            == "complete"
        )


@respx.mock
def test_download_replays_completed_key_without_extra_upstream_call_and_preserves_read(database):
    _configure_librarr()
    _, run_id = tracked_recommendations(include_imported=True)
    with transaction() as con:
        con.execute("UPDATE candidates SET status='saved' WHERE id=1")

    route = respx.post("http://librarr:5050/api/download").mock(
        return_value=httpx.Response(200, json={"id": "dl-replay-1"})
    )
    payload_body = {
        "media_type": "ebook",
        "candidate_id": 1,
        "run_id": run_id,
        "result": {"id": "ed-replay-1", "title": "Replay Book", "author": "Replay Author"},
    }

    with TestClient(app, headers=authenticated_headers()) as client:
        first = client.post("/api/librarr/download", json=payload_body)
        second = client.post("/api/librarr/download", json=payload_body)

        # If the candidate is restored to 'saved', replaying the same completed key
        # reconciles it back to 'imported' without calling Librarr again.
        with transaction() as con:
            con.execute("UPDATE candidates SET status='saved' WHERE id=1")
        third = client.post("/api/librarr/download", json=payload_body)

        # Read candidate download succeeds, records handoff, and replays cleanly without
        # mutating status or logging librarr_import events.
        marked = client.post("/api/recommendations/2/read", json={"rating": 4})
        assert marked.status_code == 200
        read_payload = {
            "media_type": "ebook",
            "candidate_id": 2,
            "result": {"id": "ed-read-replay-2", "title": "Read Book", "author": "Read Author"},
        }
        read_first = client.post("/api/librarr/download", json=read_payload)
        read_second = client.post("/api/librarr/download", json=read_payload)

        # Detached download without candidate_id succeeds without writing to librarr_imports.
        detached = client.post(
            "/api/librarr/download",
            json={
                "media_type": "ebook",
                "result": {"id": "ed-detached-1", "title": "Detached Book", "author": "Anyone"},
            },
        )

    assert first.status_code == 200
    assert "duplicate" not in first.json()
    assert _without_valid_saved_at(first.json()["candidate"]) == {"id": 1, "status": "imported"}
    assert second.status_code == 200
    assert second.json()["duplicate"] is True
    assert second.json()["handoff"] == first.json()["handoff"]
    assert second.json()["candidate"] == first.json()["candidate"]
    assert third.status_code == 200
    assert third.json()["duplicate"] is True
    assert third.json()["handoff"] == first.json()["handoff"]
    assert _without_valid_saved_at(third.json()["candidate"]) == {"id": 1, "status": "imported"}
    assert row("SELECT status FROM candidates WHERE id=1")["status"] == "imported"
    assert len(rows("SELECT * FROM recommendation_events WHERE candidate_id=1 AND event_type='librarr_import'")) == 1

    assert read_first.status_code == 200
    assert read_first.json()["candidate"] == {"id": 2, "status": "read"}
    assert read_second.status_code == 200
    assert read_second.json()["duplicate"] is True
    assert read_second.json()["candidate"] == {"id": 2, "status": "read"}
    assert read_second.json()["handoff"] == read_first.json()["handoff"]
    assert row("SELECT status FROM candidates WHERE id=2")["status"] == "read"
    assert row("SELECT COUNT(*) count FROM recommendation_events WHERE candidate_id=2 AND event_type='librarr_import'")["count"] == 0

    assert detached.status_code == 200
    assert detached.json()["ok"] is True
    assert "candidate" not in detached.json()
    assert "handoff" not in detached.json()
    assert row("SELECT COUNT(*) count FROM librarr_imports WHERE result_identity='ebook:ed-detached-1'")["count"] == 0

    # Upstream was called once for candidate 1, once for candidate 2, and once for detached.
    assert route.call_count == 3


def test_download_rejects_concurrent_pending_lock_with_409_and_reclaims_stale_pending(database, monkeypatch):
    import asyncio
    from fastapi import HTTPException
    import afterword_engine.main as main_mod
    from afterword_engine.identity import book_identity
    from afterword_engine.librarr import download_idempotency_key

    _configure_librarr()
    with transaction() as con:
        con.execute("UPDATE candidates SET status='saved' WHERE id IN (1, 2)")

    result_one = {"id": "ed-concurrent-1", "title": "Concurrent Book", "author": "Author One"}
    nested_errors: list[tuple[int, str]] = []
    upstream_calls: list[str] = []

    async def fake_librarr_download(config, result, media_type, idempotency_key):
        upstream_calls.append(idempotency_key)
        if not nested_errors:
            pending_row = row(
                "SELECT status, handoff_kind, result_identity, result_title "
                "FROM librarr_imports WHERE candidate_id=1"
            )
            assert pending_row == {
                "status": "pending",
                "handoff_kind": "download",
                "result_identity": "ebook:ed-concurrent-1",
                "result_title": "Concurrent Book",
            }
            try:
                await main_mod.download_librarr(
                    main_mod.LibrarrDownloadIn(media_type="ebook", candidate_id=1, result=result_one)
                )
            except HTTPException as exc:
                nested_errors.append((exc.status_code, str(exc.detail)))
        return {"id": "dl-concurrent-ok"}

    monkeypatch.setattr(main_mod, "librarr_download", fake_librarr_download)
    first = asyncio.run(
        main_mod.download_librarr(
            main_mod.LibrarrDownloadIn(media_type="ebook", candidate_id=1, result=result_one)
        )
    )

    assert first["ok"] is True
    assert len(upstream_calls) == 1
    assert len(nested_errors) == 1
    assert nested_errors[0][0] == 409
    assert "already" in nested_errors[0][1].lower()

    # Active pending row also returns HTTP 409 through the HTTP route without calling upstream,
    # and a stale pending row outside the pending window can be reclaimed.
    cand_two = row("SELECT title, author FROM candidates WHERE id=2")
    result_two = {"id": "ed-stale-2", "title": "Stale Book", "author": "Author Two"}
    key_two = download_idempotency_key(
        book_key=book_identity(cand_two["title"], cand_two["author"]),
        media_type="ebook",
        result=result_two,
        service_url="http://librarr:5050",
    )
    with transaction() as con:
        con.execute(
            "INSERT INTO librarr_imports("
            "candidate_id,idempotency_key,status,media_type,handoff_kind,result_identity,result_title,updated_at"
            ") VALUES(?,?,'pending','ebook','download','ebook:ed-stale-2','Stale Book',CURRENT_TIMESTAMP)",
            (2, key_two),
        )
    with TestClient(app, headers=authenticated_headers()) as client:
        active_conflict = client.post(
            "/api/librarr/download",
            json={"media_type": "ebook", "candidate_id": 2, "result": result_two},
        )
        assert active_conflict.status_code == 409
        assert len(upstream_calls) == 1

        with transaction() as con:
            con.execute(
                "UPDATE librarr_imports SET updated_at=datetime('now','-10 minutes') WHERE idempotency_key=?",
                (key_two,),
            )
        reclaimed = client.post(
            "/api/librarr/download",
            json={"media_type": "ebook", "candidate_id": 2, "result": result_two},
        )
        assert reclaimed.status_code == 200
        assert len(upstream_calls) == 2
        assert row("SELECT status FROM librarr_imports WHERE idempotency_key=?", (key_two,))["status"] == "complete"


def test_download_marks_pending_failed_on_error_and_cancellation_and_allows_retry(database, monkeypatch):
    import asyncio
    import afterword_engine.main as main_mod
    from afterword_engine.http_bounds import ResponseBoundsError
    from afterword_engine.identity import book_identity
    from afterword_engine.librarr import download_idempotency_key

    _configure_librarr()
    with transaction() as con:
        con.execute("UPDATE candidates SET status='saved' WHERE id IN (1, 2)")

    cand_one = row("SELECT title, author FROM candidates WHERE id=1")
    result_one = {"id": "ed-cancel-1", "title": "Cancel Book", "author": "Cancel Author"}
    key_one = download_idempotency_key(
        book_key=book_identity(cand_one["title"], cand_one["author"]),
        media_type="ebook",
        result=result_one,
        service_url="http://librarr:5050",
    )

    seen_keys: list[str] = []
    outcomes: list[object] = [
        asyncio.CancelledError(),
        ResponseBoundsError("Librarr download response is too large"),
        ValueError("Invalid upstream download payload"),
        {"id": "dl-recovered-1"},
    ]

    async def fake_librarr_download(config, result, media_type, idempotency_key):
        seen_keys.append(idempotency_key)
        action = outcomes.pop(0)
        if isinstance(action, BaseException):
            raise action
        return action

    monkeypatch.setattr(main_mod, "librarr_download", fake_librarr_download)

    # 1. CancelledError marks pending row failed.
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(
            main_mod.download_librarr(
                main_mod.LibrarrDownloadIn(media_type="ebook", candidate_id=1, result=result_one)
            )
        )
    cancel_row = row("SELECT status, error FROM librarr_imports WHERE idempotency_key=?", (key_one,))
    assert cancel_row["status"] == "failed"
    assert "interrupted" in (cancel_row["error"] or "").lower()

    with TestClient(app, headers=authenticated_headers()) as client:
        # 2. ResponseBoundsError returns 502 and marks row failed.
        bounds_resp = client.post(
            "/api/librarr/download",
            json={"media_type": "ebook", "candidate_id": 1, "result": result_one},
        )
        assert bounds_resp.status_code == 502
        bounds_row = row("SELECT status, error FROM librarr_imports WHERE idempotency_key=?", (key_one,))
        assert bounds_row["status"] == "failed"
        assert "too large" in (bounds_row["error"] or "").lower()

        # 3. ValueError returns 400 and marks row failed.
        val_resp = client.post(
            "/api/librarr/download",
            json={"media_type": "ebook", "candidate_id": 1, "result": result_one},
        )
        assert val_resp.status_code == 400
        val_row = row("SELECT status, error FROM librarr_imports WHERE idempotency_key=?", (key_one,))
        assert val_row["status"] == "failed"
        assert "invalid upstream download payload" in (val_row["error"] or "").lower()

        # 4. Subsequent retry with the exact same Idempotency-Key succeeds.
        retry_ok = client.post(
            "/api/librarr/download",
            json={"media_type": "ebook", "candidate_id": 1, "result": result_one},
        )
        assert retry_ok.status_code == 200
        assert _without_valid_saved_at(retry_ok.json()["candidate"]) == {"id": 1, "status": "imported"}
        assert retry_ok.json()["handoff"]["remote_id"] == "dl-recovered-1"

    assert seen_keys == [key_one, key_one, key_one, key_one]
    completed_row = row("SELECT status, remote_id, error FROM librarr_imports WHERE idempotency_key=?", (key_one,))
    assert completed_row == {"status": "complete", "remote_id": "dl-recovered-1", "error": None}


@respx.mock
def test_download_preflight_guard_rejects_dnf_rejected_and_maybe_later_without_mutating_state(database):
    _configure_librarr()
    _, run_id = tracked_recommendations(include_imported=True)
    route = respx.post("http://librarr:5050/api/download").mock(
        return_value=httpx.Response(200, json={"id": "should-not-be-called"})
    )

    with TestClient(app, headers=authenticated_headers()) as client:
        dnf_resp = client.post(
            "/api/recommendations/1/feedback",
            json={"action": "dnf", "run_id": run_id, "dnf_reason": "pacing", "affects_taste": True},
        )
        assert dnf_resp.status_code == 200
        rejected_resp = client.post(
            "/api/recommendations/2/feedback",
            json={"action": "reject", "run_id": run_id},
        )
        assert rejected_resp.status_code == 200
        maybe_resp = client.post(
            "/api/recommendations/3/feedback",
            json={"action": "maybe_later", "defer_until": "2199-01-01", "run_id": run_id},
        )
        assert maybe_resp.status_code == 200

        before_dnf = row("SELECT status, dnf_reason, affects_taste FROM candidates WHERE id=1")
        before_dnf_outcomes = rows(
            "SELECT o.label_kind, o.label FROM recommendation_outcomes o "
            "JOIN recommendation_impressions i ON i.id=o.impression_id "
            "WHERE i.candidate_id=1 ORDER BY o.id"
        )
        assert before_dnf == {"status": "dnf", "dnf_reason": "pacing", "affects_taste": 1}
        assert any(item["label_kind"] == "dnf" for item in before_dnf_outcomes)

        for candidate_id, expected_status in ((1, "dnf"), (2, "rejected"), (3, "maybe_later")):
            blocked = client.post(
                "/api/librarr/download",
                json={
                    "media_type": "ebook",
                    "candidate_id": candidate_id,
                    "run_id": run_id,
                    "result": {"id": f"ed-blocked-{candidate_id}", "title": f"Blocked {candidate_id}"},
                },
            )
            assert blocked.status_code == 409
            assert row("SELECT status FROM candidates WHERE id=?", (candidate_id,))["status"] == expected_status

    assert route.call_count == 0
    assert row("SELECT COUNT(*) count FROM librarr_imports WHERE candidate_id IN (1, 2, 3)")["count"] == 0
    assert row("SELECT status, dnf_reason, affects_taste FROM candidates WHERE id=1") == before_dnf
    after_dnf_outcomes = rows(
        "SELECT o.label_kind, o.label FROM recommendation_outcomes o "
        "JOIN recommendation_impressions i ON i.id=o.impression_id "
        "WHERE i.candidate_id=1 ORDER BY o.id"
    )
    assert after_dnf_outcomes == before_dnf_outcomes


@pytest.mark.parametrize("inflight_status", ["dnf", "rejected", "maybe_later", "read"])
@respx.mock
def test_download_postflight_guard_preserves_inflight_status_changes(database, inflight_status):
    _configure_librarr()
    _, run_id = tracked_recommendations(include_imported=True)
    with transaction() as con:
        con.execute("UPDATE candidates SET status='saved' WHERE id=1")

    def mutate_during_inflight(request: httpx.Request) -> httpx.Response:
        with transaction() as con:
            if inflight_status == "dnf":
                con.execute(
                    "UPDATE candidates SET status='dnf', dnf_reason='pacing', affects_taste=1 WHERE id=1"
                )
            else:
                con.execute("UPDATE candidates SET status=? WHERE id=1", (inflight_status,))
        return httpx.Response(200, json={"id": f"dl-race-{inflight_status}"})

    respx.post("http://librarr:5050/api/download").mock(side_effect=mutate_during_inflight)

    with TestClient(app, headers=authenticated_headers()) as client:
        resp = client.post(
            "/api/librarr/download",
            json={
                "media_type": "ebook",
                "candidate_id": 1,
                "run_id": run_id,
                "result": {"id": f"ed-race-{inflight_status}", "title": "Raced Book"},
            },
        )

    assert resp.status_code == 200
    assert resp.json()["candidate"] == {"id": 1, "status": inflight_status}
    assert "saved_at" not in resp.json()["candidate"]
    assert resp.json()["handoff"]["remote_id"] == f"dl-race-{inflight_status}"
    assert row("SELECT status FROM candidates WHERE id=1")["status"] == inflight_status
    if inflight_status == "dnf":
        assert row("SELECT dnf_reason, affects_taste FROM candidates WHERE id=1") == {
            "dnf_reason": "pacing",
            "affects_taste": 1,
        }
    assert (
        row("SELECT status FROM librarr_imports WHERE remote_id=?", (f"dl-race-{inflight_status}",))["status"]
        == "complete"
    )
    assert row("SELECT COUNT(*) count FROM recommendation_events WHERE candidate_id=1 AND event_type='librarr_import'")["count"] == 0

