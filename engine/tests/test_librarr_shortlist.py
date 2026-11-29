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

        assert row("SELECT status FROM candidates WHERE id=1")["status"] == "new"
        assert row("SELECT status FROM candidates WHERE id=2")["status"] == "new"
        assert row("SELECT COUNT(*) count FROM reads")["count"] == reads_before

        # Dormant 'new' books do not surface in overview or recommendation endpoints.
        overview = client.get("/api/overview").json()
        overview_ids = {item["id"] for item in overview["recommendations"]} | {
            item["id"] for item in overview["decisions"]
        }
        assert 1 not in overview_ids
        assert 2 not in overview_ids
        for status_filter in ("recommended", "saved", "imported", "all"):
            listed_ids = {
                item["id"]
                for item in client.get(f"/api/recommendations?status={status_filter}").json()
            }
            assert 1 not in listed_ids
            assert 2 not in listed_ids

        # Undo restores previous saved and imported statuses even though current status is 'new'.
        undone_saved = client.post("/api/recommendations/1/undo", json={"decision_id": saved_decision_id})
        assert undone_saved.status_code == 200
        assert undone_saved.json() == {"id": 1, "status": "saved"}
        undone_imported = client.post("/api/recommendations/2/undo", json={"decision_id": imported_decision_id})
        assert undone_imported.status_code == 200
        assert undone_imported.json() == {"id": 2, "status": "imported"}

        # Bulk restore and bulk undo also handle mixed/dormant Shortlist removals cleanly.
        bulk_removed = client.post(
            "/api/recommendations/bulk-feedback",
            json={"ids": [1, 2], "action": "restore"},
        )
        assert bulk_removed.status_code == 200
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
def test_shortlist_restore_retracts_librarr_import_outcomes_and_stays_neutral_in_personalization_and_fatigue(database):
    from afterword_engine.decision_evidence import load_decision_evidence
    from afterword_engine.impression_fatigue import load_unacted_visible_impression_counts
    from afterword_engine.interaction_personalization import personalize_recommendations

    _configure_librarr()
    with transaction() as con:
        con.execute("UPDATE candidates SET status='saved' WHERE id=1")
    recommendations, run_id = tracked_recommendations(include_imported=True)
    respx.post("http://librarr:5050/api/wishlist").mock(
        return_value=httpx.Response(200, json={"id": "wishlist-retract-1"})
    )

    with TestClient(app, headers=authenticated_headers()) as client:
        # Record a visible impression before importing so impression fatigue can be checked.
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
        imported = client.post("/api/recommendations/1/import", json={"run_id": run_id})
        assert imported.status_code == 200

        with transaction() as con:
            evidence_before = load_decision_evidence(con, run_id)
            budget_before = con.execute(
                "SELECT used_bytes FROM recommendation_evidence_budget WHERE id=1"
            ).fetchone()["used_bytes"]
            max_rev_before = con.execute(
                "SELECT COALESCE(MAX(revision), 0) AS rev FROM recommendation_evidence_events WHERE candidate_id=1"
            ).fetchone()["rev"]
        assert max_rev_before == 1
        assert any(
            item["candidate_id"] == 1 and item["label_kind"] == "librarr_import"
            for item in evidence_before["outcomes"]
        )

        removed = client.post(
            "/api/recommendations/1/feedback",
            json={"action": "restore", "run_id": run_id},
        )
        assert removed.status_code == 200

    assert (
        row(
            "SELECT COUNT(*) count FROM recommendation_outcomes o "
            "JOIN recommendation_events e ON e.id = o.event_id "
            "WHERE e.candidate_id=1 AND o.label_kind='librarr_import'"
        )["count"]
        == 0
    )
    with transaction() as con:
        evidence_after = load_decision_evidence(con, run_id)
        budget_after = con.execute(
            "SELECT used_bytes FROM recommendation_evidence_budget WHERE id=1"
        ).fetchone()["used_bytes"]
        max_rev_after = con.execute(
            "SELECT COALESCE(MAX(revision), 0) AS rev FROM recommendation_evidence_events WHERE candidate_id=1"
        ).fetchone()["rev"]
        unacted = load_unacted_visible_impression_counts(con)
    assert max_rev_after >= 2
    assert budget_after > budget_before
    assert not any(item["candidate_id"] == 1 for item in evidence_after["outcomes"])
    # Restore remains neutral for impression fatigue (neither positive reset nor unacted penalty flip).
    assert 1 not in unacted

    # Restore alone creates no positive/negative affinity bias in interaction personalization.
    personalized, diagnostics = personalize_recommendations(
        [{"id": 2, "title": "Peer Book", "author": "A Writer", "genres": ["Fiction"], "score": 70.0, "status": "recommended"}],
        [{"candidate_id": 1, "event_type": "restore", "created_at": "2026-04-01 12:00:00"}],
    )
    assert diagnostics["applied"] is False
    assert personalized[0]["score"] == 70.0


@respx.mock
def test_scoped_librarr_waitlist_idempotency_across_format_url_key_rotation_restore_and_pending_conflict(database):
    _configure_librarr()
    with transaction() as con:
        con.execute("UPDATE candidates SET status='saved' WHERE id=1")
    _, run_id = tracked_recommendations(include_imported=True)

    primary_calls: list[dict] = []
    secondary_calls: list[dict] = []

    def handle_primary(request: httpx.Request) -> httpx.Response:
        import json as _json

        payload = _json.loads(request.content.decode("utf-8"))
        primary_calls.append(
            {
                "payload": payload,
                "idempotency_key": request.headers.get("idempotency-key", ""),
                "api_key": request.headers.get("x-api-key", ""),
            }
        )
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
        # 1. Initial ebook waitlist import succeeds.
        first = client.post("/api/recommendations/1/import", json={"run_id": run_id})
        assert first.status_code == 200
        assert first.json() == {"id": 1, "status": "imported", "remote_id": "primary-1"}
        assert len(primary_calls) == 1
        assert "test-key" not in primary_calls[0]["idempotency_key"]

        # 2. Rotating API key + non-canonical URL casing/trailing slash still hits the same idempotency scope.
        with transaction() as con:
            con.execute("UPDATE settings SET value='HTTP://LIBRARR:5050/' WHERE key='librarr_url'")
            con.execute("UPDATE settings SET value=? WHERE key='librarr_api_key'", (seal("rotated-secret-key"),))
        duplicate_same_scope = client.post("/api/recommendations/1/import", json={"run_id": run_id})
        assert duplicate_same_scope.status_code == 200
        assert duplicate_same_scope.json() == {
            "id": 1,
            "status": "imported",
            "remote_id": "primary-1",
            "duplicate": True,
        }
        assert len(primary_calls) == 1

        # 3. Switching media_type from default audiobook to ebook on an already-imported book sends a fresh POST /api/wishlist.
        with transaction() as con:
            con.execute(
                "INSERT INTO settings(key,value,secret) VALUES('librarr_media_type','ebook',0) "
                "ON CONFLICT(key) DO UPDATE SET value='ebook'"
            )
        ebook_import = client.post("/api/recommendations/1/import", json={"run_id": run_id})
        assert ebook_import.status_code == 200
        assert ebook_import.json() == {"id": 1, "status": "imported", "remote_id": "primary-2"}
        assert len(primary_calls) == 2
        assert primary_calls[0]["payload"]["media_type"] == "audiobook"
        assert primary_calls[1]["payload"]["media_type"] == "ebook"
        assert primary_calls[1]["idempotency_key"] != primary_calls[0]["idempotency_key"]

        # 4. Pointing librarr_url at a second Librarr endpoint sends a fresh POST /api/wishlist.
        with transaction() as con:
            con.execute("UPDATE settings SET value='http://librarr:5051' WHERE key='librarr_url'")
        second_server_import = client.post("/api/recommendations/1/import", json={"run_id": run_id})
        assert second_server_import.status_code == 200
        assert second_server_import.json() == {"id": 1, "status": "imported", "remote_id": "secondary-1"}
        assert len(secondary_calls) == 1

        # 5. Pending librarr_imports row blocks both single and bulk restore with HTTP 409.
        with transaction() as con:
            con.execute(
                "INSERT INTO librarr_imports(candidate_id,idempotency_key,status,remote_id) VALUES(1,'pending-key-1','pending','')"
            )
        pending_single = client.post("/api/recommendations/1/feedback", json={"action": "restore"})
        assert pending_single.status_code == 409
        assert "currently being imported" in pending_single.json()["detail"].lower()

        pending_bulk = client.post(
            "/api/recommendations/bulk-feedback",
            json={"ids": [1], "action": "restore"},
        )
        assert pending_bulk.status_code == 409
        assert row("SELECT status FROM candidates WHERE id=1")["status"] == "imported"

        # 6. Once no longer pending, restore clears librarr_imports rows so re-shortlisting + re-importing sends a fresh request.
        with transaction() as con:
            con.execute("DELETE FROM librarr_imports WHERE idempotency_key='pending-key-1'")
        restored = client.post("/api/recommendations/1/feedback", json={"action": "restore"})
        assert restored.status_code == 200
        assert row("SELECT COUNT(*) count FROM librarr_imports WHERE candidate_id=1")["count"] == 0

        resaved = client.post("/api/recommendations/1/feedback", json={"action": "save"})
        assert resaved.status_code == 200
        reimported = client.post("/api/recommendations/1/import", json={"run_id": run_id})
        assert reimported.status_code == 200
        assert reimported.json() == {"id": 1, "status": "imported", "remote_id": "secondary-2"}
        assert len(secondary_calls) == 2

