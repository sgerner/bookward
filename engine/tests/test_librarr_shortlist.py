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
        token = client.post("/api/settings/api-tokens", json={"name": "Adaptive Shortlist"}).json()["token"]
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

        # Explicit save outcome is retracted on restore, while librarr_imports ledger AND 0.7 librarr_import outcome stay intact!
        assert (
            row(
                "SELECT COUNT(*) count FROM recommendation_outcomes o "
                "JOIN recommendation_events e ON e.id = o.event_id "
                "WHERE e.candidate_id=1 AND o.label_kind='explicit_feedback'"
            )["count"]
            == 0
        )
        assert (
            row(
                "SELECT label,label_kind,confidence FROM recommendation_outcomes o "
                "JOIN recommendation_events e ON e.id = o.event_id "
                "WHERE e.candidate_id=1 AND o.label_kind='librarr_import'"
            )
            == {"label": 1.0, "label_kind": "librarr_import", "confidence": 0.7}
        )
        assert row("SELECT COUNT(*) count FROM librarr_imports WHERE candidate_id=1")["count"] == 2

        with transaction() as con:
            evidence_after = load_decision_evidence(con, run_id)
            unacted = load_unacted_visible_impression_counts(con)
        assert any(
            item["candidate_id"] == 1 and item["label_kind"] == "librarr_import"
            for item in evidence_after["outcomes"]
        )
        assert not any(
            item["candidate_id"] == 1 and item["label_kind"] == "explicit_feedback"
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
    with transaction() as con:
        con.execute("UPDATE candidates SET status='saved' WHERE id IN (1, 2)")
    _, run_id = tracked_recommendations(include_imported=True)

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
        assert retried.json() == {"id": 1, "status": "imported", "remote_id": "primary-2"}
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
        assert duplicate_same_scope.json() == {
            "id": 1,
            "status": "imported",
            "remote_id": "primary-2",
            "duplicate": True,
        }
        assert len(primary_calls) == 2

        # 4. Removing from Shortlist (restore) and re-shortlisting (save) preserves the completed handoff:
        #    re-importing the same (book, audiobook) returns duplicate=True with zero upstream requests or extra events.
        restored = client.post("/api/recommendations/1/feedback", json={"action": "restore"})
        assert restored.status_code == 200
        assert row("SELECT COUNT(*) count FROM librarr_imports WHERE idempotency_key=?", (first_key,))["count"] == 1
        resaved = client.post("/api/recommendations/1/feedback", json={"action": "save"})
        assert resaved.status_code == 200
        reimported_same_format = client.post("/api/recommendations/1/import", json={"run_id": run_id})
        assert reimported_same_format.status_code == 200
        assert reimported_same_format.json() == {
            "id": 1,
            "status": "imported",
            "remote_id": "primary-2",
            "duplicate": True,
        }
        assert len(primary_calls) == 2
        assert (
            row("SELECT COUNT(*) count FROM recommendation_events WHERE candidate_id=1 AND event_type='librarr_import'")[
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
        assert dup_cand_import.json() == {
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
        assert ebook_import.json() == {"id": 1, "status": "imported", "remote_id": "primary-3"}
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
        assert other_book_import.json() == {"id": 2, "status": "imported", "remote_id": "primary-4"}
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
        assert retry_ok.json()["candidate"] == {"id": 1, "status": "imported"}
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
        token = client.post("/api/settings/api-tokens", json={"name": f"wl-{uuid4().hex[:8]}"}).json()["token"]
        v1_headers = {"Authorization": f"Bearer {token}"}

        # 1. Discovered ('recommended') book waitlisted from search modal with explicit 'ebook'
        #    succeeds without 409 and places the book onto the shortlist ('imported').
        discovered_ebook = client.post(
            "/api/recommendations/1/import",
            json={"run_id": run_id, "media_type": "ebook"},
        )
        assert discovered_ebook.status_code == 200
        assert discovered_ebook.json() == {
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
        assert duplicate_ebook.json() == {
            "id": 1,
            "status": "imported",
            "remote_id": "wl-primary-1",
            "duplicate": True,
        }
        assert len(primary_calls) == 1

        # 3. Second-format waitlist ('audiobook') on the now-'imported' book succeeds without 409,
        #    uses a distinct Idempotency-Key, and triggers a fresh POST /api/wishlist.
        second_format = client.post(
            "/api/recommendations/1/import",
            json={"run_id": run_id, "media_type": "audiobook"},
        )
        assert second_format.status_code == 200
        assert second_format.json() == {
            "id": 1,
            "status": "imported",
            "remote_id": "wl-primary-2",
        }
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
        assert v1_discovered.json() == {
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
        assert different_server.json() == {
            "id": 1,
            "status": "imported",
            "remote_id": "wl-secondary-1",
        }
        assert len(secondary_calls) == 1
        assert secondary_calls[0]["idempotency_key"] != ebook_key
