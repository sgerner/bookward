import asyncio
import csv
import io
import json
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from auth_helpers import authenticated_headers

from afterword_engine.config import settings
from afterword_engine.database import connect, initialize, row, rows, transaction
from afterword_engine.decision_evidence import build_decision_evidence, load_decision_evidence
from afterword_engine.ingestion import import_goodreads_csv
from afterword_engine.learning import (
    _find_latest_impression,
    attribute_read_outcomes,
    create_recommendation_run,
    record_event_in_connection,
)
from afterword_engine.interaction_personalization import (
    load_interaction_events,
    personalize_recommendations,
)
from afterword_engine.main import (
    app,
    recommendation_list,
    tracked_recommendations,
    tracked_recommendations_page,
)
from afterword_engine.scoring import score_all
from afterword_engine.tenancy import profile_scope, session_scope


@pytest.fixture()
def database(tmp_path: Path):
    settings.db = str(tmp_path / "learning.db")
    initialize()
    return settings.db


def test_recommendation_responses_create_ranked_run_and_impressions(database):
    recommendations, run_id = tracked_recommendations()
    run = row("SELECT * FROM recommendation_runs WHERE id=?", (run_id,))
    impressions = row(
        "SELECT COUNT(*) count FROM recommendation_impressions WHERE run_id=?",
        (run_id,),
    )
    assert run["policy"] == "rating-neighborhood"
    assert run["policy_version"] == "rating-kernel-recency-era-confidence-interaction-installation-slate-v4"
    assert run["candidate_count"] == len(recommendations)
    assert impressions["count"] == len(recommendations)
    assert row(
        "SELECT COUNT(*) count FROM recommendation_impressions WHERE run_id=? AND propensity=1",
        (run_id,),
    )["count"] == len(recommendations)
    learning = json.loads(run["metadata"])["interaction_learning"]
    assert learning["mode"] == "confidence_gated_live"
    assert learning["scope"] == "installation"

    with TestClient(app, headers=authenticated_headers()) as client:
        response = client.get("/api/recommendations")
    assert response.status_code == 200
    header_run = response.headers["x-bookward-recommendation-run"]
    api_run = row("SELECT metadata FROM recommendation_runs WHERE id=?", (header_run,))
    assert json.loads(api_run["metadata"])["interaction_learning"]["scope"] == "installation"


def test_confident_existing_actions_reorder_live_results_before_page_limit(database):
    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE is_default=1 LIMIT 1"
        ).fetchone()[0]
        con.execute("UPDATE candidates SET status='rejected'")

        def add_book(title, author, subject, status, score=0):
            candidate_id = con.execute(
                "INSERT INTO candidates(title,author,genres,score,status,source_id,normalized_key) "
                "VALUES(?,?,?,?,?,?,?)",
                (
                    title,
                    author,
                    json.dumps([subject]),
                    score,
                    status,
                    source_id,
                    f"interaction test {title.casefold()}",
                ),
            ).lastrowid
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',metadata_confidence=1 "
                "WHERE candidate_id=?",
                (candidate_id,),
            )
            return candidate_id

        for index in range(6):
            candidate_id = add_book(
                f"Saved solar book {index}",
                f"Solar author {index}",
                "Solar myth",
                "saved",
            )
            record_event_in_connection(
                con,
                event_key=f"learning-save-{index:04d}",
                candidate_id=candidate_id,
                event_type="save",
                source="ui",
            )
        for index in range(6):
            candidate_id = add_book(
                f"Rejected noir book {index}",
                f"Noir author {index}",
                "Dark thriller",
                "rejected",
            )
            record_event_in_connection(
                con,
                event_key=f"learning-reject-{index:04d}",
                candidate_id=candidate_id,
                event_type="reject",
                source="ui",
            )

        solar_id = add_book(
            "New solar recommendation", "New solar author", "Solar myth", "recommended", 49
        )
        add_book(
            "New noir recommendation", "New noir author", "Dark thriller", "recommended", 50
        )
        neutral_id = add_book(
            "New neutral recommendation", "New neutral author", "Quiet romance", "recommended", 49.5
        )

    recommendations, run_id = tracked_recommendations(
        status="recommended", limit=2
    )

    run = row("SELECT metadata FROM recommendation_runs WHERE id=?", (run_id,))
    learning = json.loads(run["metadata"])["interaction_learning"]
    assert [item["id"] for item in recommendations] == [solar_id, neutral_id], (
        [(item["id"], item["score"]) for item in recommendations],
        learning,
    )
    assert recommendations[0]["score"] > recommendations[1]["score"]
    run = row("SELECT policy_version,metadata FROM recommendation_runs WHERE id=?", (run_id,))
    metadata = json.loads(run["metadata"])["interaction_learning"]
    assert run["policy_version"] == "rating-kernel-recency-era-confidence-interaction-installation-slate-v4"
    assert metadata["mode"] == "confidence_gated_live"
    assert metadata["applied"] is True
    assert metadata["observed_books"] == 12


def test_legacy_feedback_is_used_without_double_counting_new_events(database):
    with transaction() as con:
        legacy_id = con.execute(
            "INSERT INTO candidates(title,author,normalized_key) VALUES(?,?,?)",
            ("Legacy save", "Reader", "legacy save reader"),
        ).lastrowid
        con.execute(
            "INSERT INTO feedback(candidate_id,action) VALUES(?, 'save')",
            (legacy_id,),
        )

        event_id = con.execute(
            "INSERT INTO candidates(title,author,normalized_key) VALUES(?,?,?)",
            ("Event reject", "Reader", "event reject reader"),
        ).lastrowid
        feedback_id = con.execute(
            "INSERT INTO feedback(candidate_id,action) VALUES(?, 'reject')",
            (event_id,),
        ).lastrowid
        record_event_in_connection(
            con,
            event_key=f"feedback:{feedback_id}",
            candidate_id=event_id,
            event_type="reject",
            source="ui",
        )

    events = load_interaction_events()

    assert len(events) == 2
    assert {(event["candidate_id"], event["event_type"]) for event in events} == {
        (legacy_id, "save"),
        (event_id, "reject"),
    }


def test_learning_aggregates_actions_across_legacy_browser_sessions(database):
    with transaction() as con:
        reader_a_id = con.execute(
            "INSERT INTO candidates(title,author,genres,normalized_key) VALUES(?,?,?,?)",
            ("Reader A favorite", "Writer A", '["Solar myth"]', "reader a favorite writer a"),
        ).lastrowid
        reader_b_id = con.execute(
            "INSERT INTO candidates(title,author,genres,normalized_key) VALUES(?,?,?,?)",
            ("Reader B favorite", "Writer B", '["Dark thriller"]', "reader b favorite writer b"),
        ).lastrowid
    run_a = create_recommendation_run(
        [{"id": reader_a_id, "score": 50}], session_id="session-reader-a"
    )
    run_b = create_recommendation_run(
        [{"id": reader_b_id, "score": 50}], session_id="session-reader-b"
    )
    with transaction() as con:
        record_event_in_connection(
            con,
            event_key="reader-a-save-0001",
            candidate_id=reader_a_id,
            event_type="save",
            run_id=run_a,
            source="ui",
        )
        record_event_in_connection(
            con,
            event_key="reader-b-save-0001",
            candidate_id=reader_b_id,
            event_type="save",
            run_id=run_b,
            source="ui",
        )

    events = load_interaction_events()
    assert {
        (event["candidate_id"], event["event_type"])
        for event in events
        if event["candidate_id"] in {reader_a_id, reader_b_id}
    } == {
        (reader_a_id, "save"),
        (reader_b_id, "save"),
    }
    _, run_id = tracked_recommendations()
    learning = json.loads(
        row("SELECT metadata FROM recommendation_runs WHERE id=?", (run_id,))["metadata"]
    )["interaction_learning"]
    assert learning["scope"] == "installation"
    assert learning["observed_books"] >= 2


def test_manual_read_marks_candidate_read_and_learns_without_a_session(database):
    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE is_default=1 LIMIT 1"
        ).fetchone()[0]
        candidate_id = con.execute(
            "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
            "VALUES(?,?,20,'recommended',?,?)",
            ("Already Read", "A Reader", source_id, "already read a reader"),
        ).lastrowid
        unrated_id = con.execute(
            "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
            "VALUES(?,?,19,'recommended',?,?)",
            ("Unrated Read", "Another Reader", source_id, "unrated read another reader"),
        ).lastrowid
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted' WHERE candidate_id IN (?,?)",
            (candidate_id, unrated_id),
        )

    assert candidate_id in {
        item["id"] for item in recommendation_list(status="recommended", limit=None)
    }
    with TestClient(app, headers=authenticated_headers()) as client:
        response = client.post(
            f"/api/recommendations/{candidate_id}/read",
            json={"rating": 4},
        )

    assert response.status_code == 200
    assert response.json()["status"] == "read"
    assert response.json()["rating"] == 4
    read = row(
        "SELECT title,author,rating,read_at,source FROM reads WHERE title=? AND author=?",
        ("Already Read", "A Reader"),
    )
    assert (read["title"], read["author"], read["rating"], read["source"]) == (
        "Already Read", "A Reader", 4.0, "manual"
    )
    assert read["read_at"]
    assert candidate_id not in {
        item["id"] for item in recommendation_list(status="recommended", limit=None)
    }
    event = row(
        "SELECT event_type,value,source,metadata FROM recommendation_events "
        "WHERE candidate_id=? AND source='manual_read'",
        (candidate_id,),
    )
    assert event["event_type"] == "read"
    assert event["value"] == 4
    assert json.loads(event["metadata"]) == {
        "read_source": "manual",
        "time_precision": "timestamp",
    }
    assert candidate_id in {
        event["candidate_id"] for event in load_interaction_events()
    }

    with TestClient(app, headers=authenticated_headers()) as client:
        no_rating = client.post(
            f"/api/recommendations/{candidate_id}/read",
            json={},
        )
        unrated = client.post(
            f"/api/recommendations/{unrated_id}/read",
            json={},
        )
        invalid = client.post(
            f"/api/recommendations/{candidate_id}/read",
            json={"rating": 6},
        )
    assert no_rating.status_code == 200
    assert no_rating.json()["rating"] == 4
    assert unrated.status_code == 200
    assert unrated.json()["rating"] is None
    assert invalid.status_code == 422
    assert row(
        "SELECT COUNT(*) count FROM reads WHERE title=? AND author=?",
        ("Already Read", "A Reader"),
    )["count"] == 1
    assert row(
        "SELECT rating FROM reads WHERE title=? AND author=?",
        ("Unrated Read", "Another Reader"),
    )["rating"] is None
    assert unrated_id not in {
        item["id"] for item in recommendation_list(status="recommended", limit=None)
    }


def test_telemetry_batch_is_strict_and_idempotent(database):
    recommendations, run_id = tracked_recommendations()
    candidate_id = recommendations[0]["id"]
    payload = {
        "events": [
            {
                "event_key": "visible-event-1",
                "candidate_id": candidate_id,
                "run_id": run_id,
                "event_type": "visible",
                "metadata": {"view": "discover"},
            }
        ]
    }
    with TestClient(app, headers=authenticated_headers()) as client:
        first = client.post("/api/telemetry/events", json=payload)
        second = client.post("/api/telemetry/events", json=payload)
        conflict = client.post(
            "/api/telemetry/events",
            json={
                "events": [
                    {
                        **payload["events"][0],
                        "candidate_id": recommendations[1]["id"],
                    }
                ]
            },
        )
        missing_run = client.post(
            "/api/telemetry/events",
            json={
                "events": [
                    {
                        "event_key": "visible-event-2",
                        "candidate_id": candidate_id,
                        "run_id": "missing-run-1",
                        "event_type": "visible",
                    }
                ]
            },
        )
        invalid_type = client.post(
            "/api/telemetry/events",
            json={
                "events": [
                    {
                        "event_key": "invalid-event-1",
                        "candidate_id": candidate_id,
                        "event_type": "rating",
                    }
                ]
            },
        )
    assert first.status_code == 200 and first.json() == {"accepted": 1, "duplicates": 0, "ids": [1]}
    assert second.status_code == 200 and second.json() == {"accepted": 0, "duplicates": 1, "ids": [1]}
    assert conflict.status_code == 400
    assert missing_run.status_code == 400
    assert invalid_type.status_code == 422
    assert row(
        "SELECT visible_at FROM recommendation_impressions WHERE run_id=? AND candidate_id=?",
        (run_id, candidate_id),
    )["visible_at"]
    assert row("SELECT COUNT(*) count FROM recommendation_events")["count"] == 1


def test_feedback_with_run_id_creates_explicit_outcome(database):
    recommendations, run_id = tracked_recommendations()
    candidate_id = recommendations[0]["id"]
    with TestClient(app, headers=authenticated_headers()) as client:
        response = client.post(
            f"/api/recommendations/{candidate_id}/feedback",
            json={"action": "save", "run_id": run_id},
        )
    assert response.status_code == 200
    event = row(
        "SELECT * FROM recommendation_events WHERE event_type='save' AND candidate_id=?",
        (candidate_id,),
    )
    outcome = row(
        "SELECT o.* FROM recommendation_outcomes o JOIN recommendation_events e ON e.id=o.event_id WHERE e.id=?",
        (event["id"],),
    )
    assert event["run_id"] == run_id
    assert outcome["label"] == 1
    assert outcome["label_kind"] == "explicit_feedback"
    assert outcome["confidence"] == 0.8

    with TestClient(app, headers=authenticated_headers()) as client:
        invalid = client.post(
            f"/api/recommendations/{candidate_id}/feedback",
            json={"action": "reject", "run_id": "missing-run-1"},
        )
    assert invalid.status_code == 400
    assert row("SELECT COUNT(*) count FROM feedback WHERE action='reject'")["count"] == 0


def test_maybe_later_is_persisted_as_neutral_and_can_be_undone(database):
    recommendations, run_id = tracked_recommendations()
    candidate_id = recommendations[0]["id"]

    with TestClient(app, headers=authenticated_headers()) as client:
        passed = client.post(
            f"/api/recommendations/{candidate_id}/feedback",
            json={"action": "reject", "run_id": run_id},
        )
        deferred = client.post(
            f"/api/recommendations/{candidate_id}/feedback",
            json={"action": "maybe_later", "defer_until": "2199-01-01", "run_id": run_id},
        )
        decision_id = deferred.json()["decision_id"]

        assert passed.status_code == 200
        assert deferred.status_code == 200
        assert deferred.json()["status"] == "maybe_later"
        assert row("SELECT status FROM candidates WHERE id=?", (candidate_id,))["status"] == "maybe_later"
        assert row(
            "SELECT action,previous_status FROM feedback WHERE id=?",
            (decision_id,),
        ) == {"action": "maybe_later", "previous_status": "rejected"}
        event = row(
            "SELECT event_type FROM recommendation_events WHERE event_key=?",
            (f"feedback:{decision_id}",),
        )
        assert event["event_type"] == "maybe_later"
        assert row(
            "SELECT COUNT(*) count FROM recommendation_outcomes WHERE event_id="
            "(SELECT id FROM recommendation_events WHERE event_key=?)",
            (f"feedback:{decision_id}",),
        )["count"] == 0
        events = [
            item for item in load_interaction_events()
            if item["candidate_id"] == candidate_id
        ]
        assert {item["event_type"] for item in events} == {"reject", "maybe_later"}
        _, neutral_learning = personalize_recommendations([], events)
        assert neutral_learning["observed_books"] == 0
        assert candidate_id not in {item["id"] for item in recommendation_list()}
        assert candidate_id in {
            item["id"] for item in recommendation_list(status="decisions")
        }

        undone = client.post(
            f"/api/recommendations/{candidate_id}/undo",
            json={"decision_id": decision_id},
        )

    assert undone.status_code == 200
    assert undone.json()["status"] == "rejected"
    assert row("SELECT undone_at FROM feedback WHERE id=?", (decision_id,))["undone_at"]
    assert row("SELECT status FROM candidates WHERE id=?", (candidate_id,))["status"] == "rejected"
    assert row(
        "SELECT event_type FROM recommendation_events WHERE event_key=?",
        (f"undo-feedback:{decision_id}",),
    )["event_type"] == "reject"
    _, passed_learning = personalize_recommendations(
        [],
        [
            item for item in load_interaction_events()
            if item["candidate_id"] == candidate_id
        ],
    )
    assert passed_learning["observed_books"] == 1


@pytest.mark.parametrize(
    ("action", "status", "expected_label"),
    [("save", "saved", 1.0), ("reject", "rejected", 0.0)],
)
def test_undo_reverses_save_and_pass_state_without_relabeling_maybe_later(
    database, action, status, expected_label
):
    recommendations, run_id = tracked_recommendations()
    candidate_id = recommendations[0]["id"]
    with TestClient(app, headers=authenticated_headers()) as client:
        decision = client.post(
            f"/api/recommendations/{candidate_id}/feedback",
            json={"action": action, "run_id": run_id},
        ).json()
        outcome = row(
            "SELECT o.label FROM recommendation_outcomes o JOIN recommendation_events e "
            "ON e.id=o.event_id WHERE e.event_key=?",
            (f"feedback:{decision['decision_id']}",),
        )
        assert outcome["label"] == expected_label
        assert row("SELECT status FROM candidates WHERE id=?", (candidate_id,))["status"] == status

        undone = client.post(
            f"/api/recommendations/{candidate_id}/undo",
            json={"decision_id": decision["decision_id"]},
        )
        stale = client.post(
            f"/api/recommendations/{candidate_id}/undo",
            json={"decision_id": decision["decision_id"]},
        )

    assert undone.status_code == 200
    assert row("SELECT status FROM candidates WHERE id=?", (candidate_id,))["status"] == recommendations[0]["status"]
    assert row(
        "SELECT event_type FROM recommendation_events WHERE event_key=?",
        (f"undo-feedback:{decision['decision_id']}",),
    )["event_type"] == "restore"
    assert row(
        "SELECT COUNT(*) count FROM recommendation_outcomes WHERE event_id="
        "(SELECT id FROM recommendation_events WHERE event_key=?)",
        (f"feedback:{decision['decision_id']}",),
    )["count"] == 0
    assert stale.status_code == 409


def test_only_the_latest_feedback_can_be_undone(database):
    recommendations, run_id = tracked_recommendations()
    candidate_id = recommendations[0]["id"]
    with TestClient(app, headers=authenticated_headers()) as client:
        first = client.post(
            f"/api/recommendations/{candidate_id}/feedback",
            json={"action": "save", "run_id": run_id},
        ).json()
        second = client.post(
            f"/api/recommendations/{candidate_id}/feedback",
            json={"action": "reject", "run_id": run_id},
        ).json()
        stale = client.post(
            f"/api/recommendations/{candidate_id}/undo",
            json={"decision_id": first["decision_id"]},
        )
        latest = client.post(
            f"/api/recommendations/{candidate_id}/undo",
            json={"decision_id": second["decision_id"]},
        )

    assert stale.status_code == 409
    assert latest.status_code == 200
    assert row("SELECT status FROM candidates WHERE id=?", (candidate_id,))["status"] == "saved"


@pytest.mark.parametrize(
    ("initial_action", "initial_status", "expected_compensation", "expected_observed"),
    [
        ("save", "saved", "save", 1),
        ("reject", "rejected", "reject", 1),
        ("maybe_later", "maybe_later", "maybe_later", 0),
    ],
)
def test_undo_reverses_restore_and_restores_compensation_signal(
    database, initial_action, initial_status, expected_compensation, expected_observed
):
    recommendations, run_id = tracked_recommendations()
    candidate_id = recommendations[0]["id"]
    with TestClient(app, headers=authenticated_headers()) as client:
        client.post(
            f"/api/recommendations/{candidate_id}/feedback",
            json={"action": initial_action, "run_id": run_id, **({"defer_until": "2199-01-01"} if initial_action == "maybe_later" else {})},
        )
        restored = client.post(
            f"/api/recommendations/{candidate_id}/feedback",
            json={"action": "restore"},
        )
        assert restored.status_code == 200
        restore_payload = restored.json()
        assert restore_payload["status"] == "recommended"
        assert restore_payload["decision_id"] > 0

        _, neutral_learning = personalize_recommendations(
            [],
            [
                item for item in load_interaction_events()
                if item["candidate_id"] == candidate_id
            ],
        )
        assert neutral_learning["observed_books"] == 0

        undone = client.post(
            f"/api/recommendations/{candidate_id}/undo",
            json={"decision_id": restore_payload["decision_id"]},
        )

    assert undone.status_code == 200
    expected = {"id": candidate_id, "status": initial_status}
    if initial_status == "maybe_later":
        expected |= {"defer_until": "2199-01-01", "defer_reason": "date", "defer_return_status": "recommended"}
    assert undone.json() == expected
    assert row("SELECT status FROM candidates WHERE id=?", (candidate_id,))["status"] == initial_status
    assert row("SELECT undone_at FROM feedback WHERE id=?", (restore_payload["decision_id"],))["undone_at"]
    assert row(
        "SELECT event_type FROM recommendation_events WHERE event_key=?",
        (f"undo-feedback:{restore_payload['decision_id']}",),
    )["event_type"] == expected_compensation
    _, reverted_learning = personalize_recommendations(
        [],
        [
            item for item in load_interaction_events()
            if item["candidate_id"] == candidate_id
        ],
    )
    assert reverted_learning["observed_books"] == expected_observed


def test_restore_undo_rejects_empty_previous_status_and_completed_reads(database):
    recommendations, _ = tracked_recommendations()
    read_candidate_id = recommendations[0]["id"]
    legacy_candidate_id = recommendations[1]["id"]
    with TestClient(app, headers=authenticated_headers()) as client:
        marked = client.post(f"/api/recommendations/{read_candidate_id}/read", json={"rating": 4})
        assert marked.status_code == 200

        restored_from_read = client.post(
            f"/api/recommendations/{read_candidate_id}/feedback",
            json={"action": "restore"},
        )
        assert restored_from_read.status_code == 200
        assert "decision_id" not in restored_from_read.json()
        read_restore_id = row(
            "SELECT id FROM feedback WHERE candidate_id=? ORDER BY id DESC LIMIT 1",
            (read_candidate_id,),
        )["id"]
        undo_read_restore = client.post(
            f"/api/recommendations/{read_candidate_id}/undo",
            json={"decision_id": read_restore_id},
        )
        assert undo_read_restore.status_code == 404

        with transaction() as con:
            legacy_decision_id = con.execute(
                "INSERT INTO feedback(candidate_id,action,previous_status) VALUES(?,?,?)",
                (legacy_candidate_id, "restore", ""),
            ).lastrowid
        undo_legacy = client.post(
            f"/api/recommendations/{legacy_candidate_id}/undo",
            json={"decision_id": legacy_decision_id},
        )
        assert undo_legacy.status_code == 404


def test_bulk_feedback_records_run_attribution_and_supports_v1_bulk_undo(database):
    recommendations, run_id = tracked_recommendations()
    batch_ids = [recommendations[0]["id"], recommendations[1]["id"]]
    with TestClient(app, headers=authenticated_headers()) as client:
        bulk = client.post(
            "/api/recommendations/bulk-feedback",
            json={"ids": batch_ids, "action": "save", "run_id": run_id},
        )
        assert bulk.status_code == 200
        payload = bulk.json()
        assert payload["updated"] == 2
        assert payload["skipped"] == 0
        assert payload["status"] == "saved"
        assert payload["ids"] == sorted(batch_ids)
        assert [item["id"] for item in payload["decisions"]] == batch_ids

        for item in payload["decisions"]:
            feedback_row = row(
                "SELECT previous_status,undone_at FROM feedback WHERE id=?",
                (item["decision_id"],),
            )
            assert feedback_row == {"previous_status": "recommended", "undone_at": None}
            outcome = row(
                "SELECT o.label,o.confidence FROM recommendation_outcomes o "
                "JOIN recommendation_events e ON e.id=o.event_id WHERE e.event_key=?",
                (f"feedback:{item['decision_id']}",),
            )
            assert outcome == {"label": 1.0, "confidence": 0.8}

        token = client.post(
            "/api/settings/api-tokens",
            json={"name": "Batch Undo", "scope": "read_write"},
        ).json()["token"]
        undone = client.post(
            "/api/v1/recommendations/bulk-undo",
            headers={"Authorization": f"Bearer {token}"},
            json={"decisions": payload["decisions"]},
        )
        stale = client.post(
            "/api/recommendations/bulk-undo",
            json={"decisions": payload["decisions"]},
        )

    assert undone.status_code == 200
    assert undone.json() == {
        "undone": 2,
        "items": [{"id": candidate_id, "status": "recommended"} for candidate_id in batch_ids],
    }
    assert stale.status_code == 409
    for item in payload["decisions"]:
        assert row("SELECT status FROM candidates WHERE id=?", (item["id"],))["status"] == "recommended"
        assert row("SELECT undone_at FROM feedback WHERE id=?", (item["decision_id"],))["undone_at"]
        assert row(
            "SELECT COUNT(*) count FROM recommendation_outcomes WHERE event_id="
            "(SELECT id FROM recommendation_events WHERE event_key=?)",
            (f"feedback:{item['decision_id']}",),
        )["count"] == 0
        assert row(
            "SELECT event_type FROM recommendation_events WHERE event_key=?",
            (f"undo-feedback:{item['decision_id']}",),
        )["event_type"] == "restore"


def test_bulk_feedback_offers_no_undo_for_books_that_were_already_read(database):
    recommendations, _run_id = tracked_recommendations()
    read_id = recommendations[0]["id"]
    other_id = recommendations[1]["id"]
    single_read_id = recommendations[2]["id"]
    with transaction() as con:
        con.execute(
            "UPDATE candidates SET status='read' WHERE id IN (?,?)", (read_id, single_read_id)
        )
    with TestClient(app, headers=authenticated_headers()) as client:
        bulk = client.post(
            "/api/recommendations/bulk-feedback",
            json={"ids": [read_id, other_id], "action": "save"},
        )
        single = client.post(
            f"/api/recommendations/{single_read_id}/feedback", json={"action": "reject"}
        )
    assert bulk.status_code == 200
    assert [item["id"] for item in bulk.json()["decisions"]] == [other_id]
    assert single.status_code == 200
    assert "decision_id" not in single.json()


def test_bulk_undo_rolls_back_atomically_on_conflict(database):
    recommendations, run_id = tracked_recommendations()
    first_id, second_id, third_id, fourth_id = [item["id"] for item in recommendations[:4]]
    with TestClient(app, headers=authenticated_headers()) as client:
        first_batch = client.post(
            "/api/recommendations/bulk-feedback",
            json={"ids": [first_id, second_id], "action": "save", "run_id": run_id},
        ).json()
        client.post(
            f"/api/recommendations/{second_id}/feedback",
            json={"action": "reject", "run_id": run_id},
        )
        newer_conflict = client.post(
            "/api/recommendations/bulk-undo",
            json={"decisions": first_batch["decisions"]},
        )
        assert newer_conflict.status_code == 409
        first_decision_id = first_batch["decisions"][0]["decision_id"]
        assert row("SELECT status FROM candidates WHERE id=?", (first_id,))["status"] == "saved"
        assert row("SELECT undone_at FROM feedback WHERE id=?", (first_decision_id,))["undone_at"] is None
        assert row(
            "SELECT COUNT(*) count FROM recommendation_outcomes WHERE event_id="
            "(SELECT id FROM recommendation_events WHERE event_key=?)",
            (f"feedback:{first_decision_id}",),
        )["count"] == 1
        assert row(
            "SELECT COUNT(*) count FROM recommendation_events WHERE event_key=?",
            (f"undo-feedback:{first_decision_id}",),
        )["count"] == 0

        second_batch = client.post(
            "/api/recommendations/bulk-feedback",
            json={"ids": [third_id, fourth_id], "action": "save", "run_id": run_id},
        ).json()
        client.post(f"/api/recommendations/{fourth_id}/read", json={"rating": 5})
        status_conflict = client.post(
            "/api/recommendations/bulk-undo",
            json={"decisions": second_batch["decisions"]},
        )
        assert status_conflict.status_code == 409
        third_decision_id = second_batch["decisions"][0]["decision_id"]
        assert row("SELECT status FROM candidates WHERE id=?", (third_id,))["status"] == "saved"
        assert row("SELECT undone_at FROM feedback WHERE id=?", (third_decision_id,))["undone_at"] is None


def test_read_attribution_requires_prior_exposure_and_updates_rating(database):
    recommendations, run_id = tracked_recommendations()
    candidate_id = recommendations[0]["id"]
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source) VALUES(?,?,?,?,?)",
            (recommendations[0]["title"], recommendations[0]["author"], None, "2099-01-01", "test"),
        )
    first = attribute_read_outcomes()
    assert first["outcomes_created"] == 1
    event = row("SELECT * FROM recommendation_events WHERE event_type='read' AND candidate_id=?", (candidate_id,))
    outcome = row("SELECT * FROM recommendation_outcomes WHERE event_id=?", (event["id"],))
    assert event["run_id"] == run_id
    assert outcome["label_kind"] == "completed_unrated"
    assert outcome["confidence"] == 0.4

    with transaction() as con:
        read_id = con.execute(
            "SELECT read_id FROM recommendation_outcomes WHERE event_id=?",
            (event["id"],),
        ).fetchone()[0]
        con.execute("UPDATE reads SET rating=5 WHERE id=?", (read_id,))
    second = attribute_read_outcomes()
    assert second["outcomes_updated"] == 1
    assert row("SELECT COUNT(*) count FROM recommendation_events WHERE event_key LIKE 'read:%'")["count"] == 1
    assert row("SELECT label,label_kind FROM recommendation_outcomes WHERE event_id=?", (event["id"],)) == {
        "label": 1.0,
        "label_kind": "rating_positive",
    }

    with transaction() as con:
        con.execute(
            "INSERT INTO candidates(title,author,source_id,normalized_key) VALUES(?,?,?,?)",
            ("Future exposure", "Writer", 1, "future exposure writer"),
        )
        future_id = con.execute("SELECT id FROM candidates WHERE title='Future exposure'").fetchone()[0]
        con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source) VALUES(?,?,?,?,?)",
            ("Future exposure", "Writer", 1, "2000-01-01", "test"),
        )
    future_run = create_recommendation_run([{"id": future_id, "score": 50}])
    assert attribute_read_outcomes()["reads_attributed"] == 0
    assert row("SELECT COUNT(*) count FROM recommendation_events WHERE event_key LIKE 'read:%'")["count"] == 1
    assert future_run


def test_manual_mark_read_records_completion_time_and_attributes_exposure(database):
    recommendations, _run_id = tracked_recommendations()
    candidate = recommendations[0]

    with TestClient(app, headers=authenticated_headers()) as client:
        response = client.post(
            f"/api/recommendations/{candidate['id']}/read", json={"rating": 5}
        )

    assert response.status_code == 200
    read = row("SELECT id,read_at FROM reads WHERE title=? AND author=?", (
        candidate["title"], candidate["author"]
    ))
    assert read["read_at"]
    event = row(
        "SELECT id,occurred_at FROM recommendation_events "
        "WHERE candidate_id=? AND source='manual_read'",
        (candidate["id"],),
    )
    outcome = row(
        "SELECT read_id,label,label_kind FROM recommendation_outcomes WHERE event_id=?",
        (event["id"],),
    )
    assert event["occurred_at"] == read["read_at"]
    assert outcome == {
        "read_id": read["id"],
        "label": 1.0,
        "label_kind": "rating_positive",
    }


def test_manual_mark_read_does_not_attribute_historical_completion_to_newer_exposure(database):
    recommendations, run_id = tracked_recommendations()
    candidate = recommendations[0]
    with transaction() as con:
        con.execute(
            "UPDATE recommendation_impressions SET presented_at=? WHERE run_id=? AND candidate_id=?",
            ("2099-01-01T12:00:00+00:00", run_id, candidate["id"]),
        )
        con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source) VALUES(?,?,?,?,?)",
            (candidate["title"], candidate["author"], 5, "2001-01-01", "goodreads_csv"),
        )

    with TestClient(app, headers=authenticated_headers()) as client:
        response = client.post(f"/api/recommendations/{candidate['id']}/read", json={})

    assert response.status_code == 200
    event = row(
        "SELECT id,run_id,occurred_at FROM recommendation_events "
        "WHERE candidate_id=? AND source='manual_read'",
        (candidate["id"],),
    )
    assert event["run_id"] is None
    assert event["occurred_at"] == "2001-01-01"
    assert row(
        "SELECT COUNT(*) count FROM recommendation_outcomes WHERE event_id=?",
        (event["id"],),
    )["count"] == 0
    assert attribute_read_outcomes()["reads_attributed"] == 0
    assert row(
        "SELECT COUNT(*) count FROM recommendation_events WHERE event_key LIKE 'read:%'"
    )["count"] == 0


def _set_candidate_exposure_time(candidate_id: int, run_id: str, presented_at: str) -> None:
    with transaction() as con:
        con.execute(
            "UPDATE recommendation_impressions SET presented_at=?,visible_at=NULL "
            "WHERE candidate_id=? AND run_id=?",
            (presented_at, candidate_id, run_id),
        )


@pytest.mark.parametrize("source", ["manual_history", "goodreads_csv"])
@pytest.mark.parametrize("read_at", [None, "not-a-date"], ids=["missing-date", "invalid-date"])
def test_historical_imports_do_not_use_import_time_as_completion_time(database, source, read_at):
    recommendations, run_id = tracked_recommendations()
    candidate = recommendations[0]
    _set_candidate_exposure_time(candidate["id"], run_id, "2025-01-01T12:00:00+00:00")
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source,created_at) "
            "VALUES(?,?,?,?,?,?)",
            (
                candidate["title"],
                candidate["author"],
                5,
                read_at,
                source,
                "2099-01-02T12:00:00+00:00",
            ),
        )

    assert attribute_read_outcomes()["reads_attributed"] == 0
    assert row(
        "SELECT COUNT(*) count FROM recommendation_events "
        "WHERE event_type='read' AND candidate_id=?",
        (candidate["id"],),
    )["count"] == 0


@pytest.mark.parametrize("source", ["manual_history", "goodreads_csv"])
def test_historical_imports_use_an_explicit_valid_completion_date(database, source):
    recommendations, run_id = tracked_recommendations()
    candidate = recommendations[0]
    _set_candidate_exposure_time(candidate["id"], run_id, "2025-01-01T12:00:00+00:00")
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source,created_at) "
            "VALUES(?,?,?,?,?,?)",
            (
                candidate["title"],
                candidate["author"],
                5,
                "2025-01-02",
                source,
                "2099-01-02T12:00:00+00:00",
            ),
        )

    assert attribute_read_outcomes()["reads_attributed"] == 1
    event = row(
        "SELECT occurred_at FROM recommendation_events "
        "WHERE event_type='read' AND candidate_id=?",
        (candidate["id"],),
    )
    assert event["occurred_at"] == "2025-01-02"


def test_current_manual_read_still_uses_created_at_when_read_date_is_missing(database):
    recommendations, run_id = tracked_recommendations()
    candidate = recommendations[0]
    _set_candidate_exposure_time(candidate["id"], run_id, "2099-01-01T12:00:00+00:00")
    created_at = "2099-01-02T12:00:00+00:00"
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source,created_at) "
            "VALUES(?,?,?,?,?,?)",
            (candidate["title"], candidate["author"], 5, None, "manual", created_at),
        )

    assert attribute_read_outcomes()["reads_attributed"] == 1
    event = row(
        "SELECT occurred_at FROM recommendation_events "
        "WHERE event_type='read' AND candidate_id=?",
        (candidate["id"],),
    )
    assert event["occurred_at"] == created_at


def test_goodreads_import_runs_read_attribution(database):
    with transaction() as con:
        source_id = con.execute("SELECT id FROM sources WHERE is_default=1 LIMIT 1").fetchone()[0]
        con.execute(
            "INSERT INTO candidates(title,author,status,source_id,normalized_key) VALUES(?,?,'recommended',?,?)",
            ("Imported later", "A Reader", source_id, "imported later a reader"),
        )
        candidate_id = con.execute("SELECT id FROM candidates WHERE title='Imported later'").fetchone()[0]
    recommendations, run_id = tracked_recommendations()
    assert candidate_id in {item["id"] for item in recommendations}
    payload = b"Title,Author,My Rating,Date Read,Exclusive Shelf\nImported later,A Reader,2,2099/01/02,read\n"
    assert import_goodreads_csv(payload) == 1
    event = row("SELECT * FROM recommendation_events WHERE event_key LIKE 'read:%' AND candidate_id=?", (candidate_id,))
    outcome = row("SELECT * FROM recommendation_outcomes WHERE event_id=?", (event["id"],))
    assert event["run_id"] == run_id
    assert outcome["label"] == 0
    assert outcome["label_kind"] == "rating_negative"


def test_day_precision_does_not_attribute_same_day_exposure(database):
    recommendations, run_id = tracked_recommendations()
    candidate_id = recommendations[0]["id"]
    today = date.today().isoformat()
    with transaction() as con:
        con.execute(
            "UPDATE recommendation_impressions SET presented_at=? WHERE run_id=? AND candidate_id=?",
            (today + "T00:00:00+00:00", run_id, candidate_id),
        )
        con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source) VALUES(?,?,?,?,?)",
            (recommendations[0]["title"], recommendations[0]["author"], 5, today, "test"),
        )
    assert attribute_read_outcomes()["reads_attributed"] == 0
    assert row("SELECT COUNT(*) count FROM recommendation_events WHERE event_type='read'")["count"] == 0


def test_unrated_manual_read_keeps_verified_isbn_for_aliases_imports_and_rescoring(database):
    isbn13 = "9780593418574"
    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE is_default=1 LIMIT 1"
        ).fetchone()[0]
        con.execute("UPDATE candidates SET status='rejected'")
        marked_id = con.execute(
            "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
            "VALUES(?,?,90,'recommended',?,?)",
            ("Unreasonable Hospitality", "Will Guidara", source_id, "marked hospitality"),
        ).lastrowid
        alias_id = con.execute(
            "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
            "VALUES(?,?,89,'recommended',?,?)",
            ("Hospitality: A New Approach", "Catalog Variant", source_id, "hospitality alias"),
        ).lastrowid
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',isbn13=?,"
            "provider='openlibrary',work_id='/works/OL123456W' "
            "WHERE candidate_id IN (?,?)",
            (isbn13, marked_id, alias_id),
        )

    initially_visible_ids = {
        item["id"] for item in recommendation_list(status="recommended", limit=None)
    }
    assert marked_id in initially_visible_ids
    assert alias_id not in initially_visible_ids
    with TestClient(app, headers=authenticated_headers()) as client:
        response = client.post(f"/api/recommendations/{marked_id}/read", json={})
    assert response.status_code == 200
    assert response.json()["rating"] is None
    assert row(
        "SELECT isbn,rating,source,openlibrary_work_id FROM reads WHERE title=? AND author=?",
        ("Unreasonable Hospitality", "Will Guidara"),
    ) == {
        "isbn": isbn13,
        "rating": None,
        "source": "manual",
        "openlibrary_work_id": "/works/OL123456W",
    }
    assert alias_id not in {
        item["id"] for item in recommendation_list(status="recommended", limit=None)
    }

    class FakeEmbedder:
        name, model = "test", "manual-read-isbn-exclusion"

        async def embed(self, texts):
            return [[1.0, 0.0] for _ in texts]

    assert asyncio.run(score_all(embedder=FakeEmbedder())) == 0

    count = import_goodreads_csv(
        b"Title,Author,My Rating,Date Read,ISBN13,Exclusive Shelf\r\n"
        b"Unreasonable Hospitality,Will Guidara,0,2022-08-12,,read\r\n"
    )
    assert count == 1
    assert row(
        "SELECT isbn,rating,source FROM reads WHERE title=? AND author=?",
        ("Unreasonable Hospitality", "Will Guidara"),
    ) == {"isbn": isbn13, "rating": None, "source": "manual"}
    assert alias_id not in {
        item["id"] for item in recommendation_list(status="recommended", limit=None)
    }
    assert asyncio.run(score_all(embedder=FakeEmbedder())) == 0



def test_manual_read_keeps_existing_isbn_rating_and_read_source(database):
    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE is_default=1 LIMIT 1"
        ).fetchone()[0]
        con.execute("UPDATE candidates SET status='rejected'")
        candidate_id = con.execute(
            "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
            "VALUES(?,?,90,'recommended',?,?)",
            ("Existing Work", "A Reader", source_id, "existing work marker"),
        ).lastrowid
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',isbn13=? "
            "WHERE candidate_id=?",
            ("9780593418574", candidate_id),
        )
        con.execute(
            "INSERT INTO reads(title,author,rating,isbn,source) "
            "VALUES('Existing Work','A Reader',3,'9780306406157','goodreads_csv')"
        )

    with TestClient(app, headers=authenticated_headers()) as client:
        response = client.post(f"/api/recommendations/{candidate_id}/read", json={})
    assert response.status_code == 200
    assert response.json()["rating"] == 3
    assert row(
        "SELECT isbn,rating,source FROM reads WHERE title='Existing Work' AND author='A Reader'"
    ) == {"isbn": "9780306406157", "rating": 3.0, "source": "goodreads_csv"}
    assert row(
        "SELECT event_type,value,source FROM recommendation_events "
        "WHERE candidate_id=? AND source='manual_read'",
        (candidate_id,),
    ) == {"event_type": "read", "value": 3.0, "source": "manual_read"}


@pytest.mark.parametrize(
    ("quality_isbn13", "quality_isbn10", "expected_isbn"),
    [
        ("", "0593418573", "9780593418574"),
        ("9780593418575", "", None),
    ],
)
def test_manual_read_canonicalizes_valid_isbn10_and_ignores_invalid_isbn(
    database, quality_isbn13, quality_isbn10, expected_isbn
):
    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE is_default=1 LIMIT 1"
        ).fetchone()[0]
        con.execute("UPDATE candidates SET status='rejected'")
        candidate_id = con.execute(
            "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
            "VALUES(?,?,90,'recommended',?,?)",
            ("Identifier Check", "A Reader", source_id, "identifier check"),
        ).lastrowid
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',isbn13=?,isbn10=? "
            "WHERE candidate_id=?",
            (quality_isbn13, quality_isbn10, candidate_id),
        )

    with TestClient(app, headers=authenticated_headers()) as client:
        response = client.post(f"/api/recommendations/{candidate_id}/read", json={})
    assert response.status_code == 200
    assert row(
        "SELECT isbn,rating FROM reads WHERE title='Identifier Check' AND author='A Reader'"
    ) == {"isbn": expected_isbn, "rating": None}


def test_mark_read_from_shortlist_uses_verified_isbn_persistence(database):
    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE is_default=1 LIMIT 1"
        ).fetchone()[0]
        con.execute("UPDATE candidates SET status='rejected'")
        candidate_id = con.execute(
            "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
            "VALUES(?,?,90,'saved',?,?)",
            ("Finished Work", "A Reader", source_id, "finished work marker"),
        ).lastrowid
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',isbn10=? "
            "WHERE candidate_id=?",
            ("0593418573", candidate_id),
        )

    with TestClient(app, headers=authenticated_headers()) as client:
        response = client.post(f"/api/recommendations/{candidate_id}/read", json={})
    assert response.status_code == 200
    assert response.json()["status"] == "read"
    assert row(
        "SELECT isbn,rating,source FROM reads WHERE title='Finished Work' AND author='A Reader'"
    ) == {"isbn": "9780593418574", "rating": None, "source": "manual"}


def test_overview_logs_at_most_24_recommended_and_excludes_non_discovery_from_exploration(
    database,
):
    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE is_default=1 LIMIT 1"
        ).fetchone()[0]
        con.execute("DELETE FROM candidates")
        for index in range(30):
            cid = con.execute(
                "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
                "VALUES(?,?,?,'recommended',?,?)",
                (
                    f"Discovery Book {index + 1}",
                    f"Author {index + 1}",
                    round(99.0 - index * 0.5, 2),
                    source_id,
                    f"discovery-book-{index + 1}",
                ),
            ).lastrowid
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted' WHERE candidate_id=?",
                (cid,),
            )
        for status, count in (("saved", 3), ("imported", 2), ("new", 2)):
            for idx in range(count):
                cid = con.execute(
                    "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
                    "VALUES(?,?,?,?,?,?)",
                    (
                        f"{status.title()} Book {idx + 1}",
                        f"{status.title()} Author {idx + 1}",
                        75.0 - idx,
                        status,
                        source_id,
                        f"{status}-book-{idx + 1}",
                    ),
                ).lastrowid
                con.execute(
                    "UPDATE candidate_quality SET quality_status='accepted' WHERE candidate_id=?",
                    (cid,),
                )

    prev_enabled = settings.exploration_enabled
    prev_epsilon = settings.exploration_epsilon
    prev_top_k = settings.exploration_stable_top_k
    settings.exploration_enabled = True
    settings.exploration_epsilon = 0.25
    settings.exploration_stable_top_k = 8
    try:
        with TestClient(app, headers=authenticated_headers()) as client:
            response = client.get("/api/overview?recommendation_limit=24")
        assert response.status_code == 200
        overview = response.json()
        assert overview["recommendations_has_more"] is True
        returned_statuses = [item["status"] for item in overview["recommendations"]]
        assert returned_statuses.count("recommended") == 24
        assert "saved" in returned_statuses
        assert "imported" in returned_statuses
        assert "new" in returned_statuses

        run_id = overview["recommendation_run_id"]
        assert run_id
        with connect() as con:
            logged = [
                dict(item)
                for item in con.execute(
                    "SELECT i.rank,i.propensity,c.status "
                    "FROM recommendation_impressions i "
                    "JOIN candidates c ON c.id=i.candidate_id "
                    "WHERE i.run_id=? ORDER BY i.rank",
                    (run_id,),
                ).fetchall()
            ]
        assert len(logged) == 24
        assert [item["rank"] for item in logged] == list(range(1, 25))
        assert all(item["status"] == "recommended" for item in logged)
        # Full discovery pool has 30 recommended books; stable_top_k=8 leaves tail_size=22.
        # Appended saved/imported/new items (7 rows) must not inflate tail_size to 29,
        # and post-slice truncation (24 - 8 = 16) must not shrink tail_size to 16.
        expected_in_place = (1.0 - 0.25) + (0.25 / 22.0)
        expected_displaced = 0.25 / 22.0
        assert all(item["propensity"] == pytest.approx(1.0) for item in logged[:8])
        assert all(
            item["propensity"]
            in (pytest.approx(expected_in_place), pytest.approx(expected_displaced))
            for item in logged[8:]
        )
    finally:
        settings.exploration_enabled = prev_enabled
        settings.exploration_epsilon = prev_epsilon
        settings.exploration_stable_top_k = prev_top_k


def test_paginated_discovery_logs_global_ranks_and_has_more_header(database):
    from afterword_engine.decision_evidence import load_decision_evidence

    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE is_default=1 LIMIT 1"
        ).fetchone()[0]
        con.execute("DELETE FROM candidates")
        for index in range(35):
            cid = con.execute(
                "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
                "VALUES(?,?,?,'recommended',?,?)",
                (
                    f"Paged Book {index + 1}",
                    f"Paged Author {index + 1}",
                    round(99.0 - index * 0.5, 2),
                    source_id,
                    f"paged-book-{index + 1}",
                ),
            ).lastrowid
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted' WHERE candidate_id=?",
                (cid,),
            )
        saved_id = con.execute(
            "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
            "VALUES('Shortlisted Extra','Reader',88.0,'saved',?,?)",
            (source_id, "shortlisted-extra"),
        ).lastrowid
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted' WHERE candidate_id=?",
            (saved_id,),
        )

    prev_enabled = settings.exploration_enabled
    prev_epsilon = settings.exploration_epsilon
    prev_top_k = settings.exploration_stable_top_k
    settings.exploration_enabled = True
    settings.exploration_epsilon = 0.20
    settings.exploration_stable_top_k = 8
    try:
        with TestClient(app, headers=authenticated_headers()) as client:
            page = client.get(
                "/api/recommendations?status=recommended&limit=8&offset=24"
            )
            assert page.status_code == 200
            assert page.headers.get("X-Bookward-Has-More") == "true"
            run_id = page.headers.get("X-Bookward-Recommendation-Run")
            assert run_id
            items = page.json()
            assert len(items) == 8
            assert all(item["recommendation_run_id"] == run_id for item in items)

            tail_page = client.get(
                "/api/recommendations?status=recommended&limit=8&offset=32"
            )
            assert tail_page.status_code == 200
            assert tail_page.headers.get("X-Bookward-Has-More") == "false"
            tail_run_id = tail_page.headers.get("X-Bookward-Recommendation-Run")
            assert tail_run_id
            assert len(tail_page.json()) == 3

        expected_in_place = (1.0 - 0.20) + (0.20 / (35 - 8))
        expected_displaced = 0.20 / (35 - 8)
        with connect() as con:
            impressions = [
                dict(item)
                for item in con.execute(
                    "SELECT rank,propensity FROM recommendation_impressions "
                    "WHERE run_id=? ORDER BY rank",
                    (run_id,),
                ).fetchall()
            ]
            evidence = load_decision_evidence(con, run_id)
            tail_ranks = [
                item["rank"]
                for item in con.execute(
                    "SELECT rank FROM recommendation_impressions "
                    "WHERE run_id=? ORDER BY rank",
                    (tail_run_id,),
                ).fetchall()
            ]
        assert [item["rank"] for item in impressions] == list(range(25, 33))
        assert all(
            item["propensity"]
            in (pytest.approx(expected_in_place), pytest.approx(expected_displaced))
            for item in impressions
        )
        assert [item["rank"] for item in evidence["served_exposures"]] == list(
            range(25, 33)
        )
        assert tail_ranks == [33, 34, 35]
    finally:
        settings.exploration_enabled = prev_enabled
        settings.exploration_epsilon = prev_epsilon
        settings.exploration_stable_top_k = prev_top_k


def test_non_discovery_queries_and_settings_endpoints_insert_zero_runs(database):
    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE is_default=1 LIMIT 1"
        ).fetchone()[0]
        saved_id = con.execute(
            "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
            "VALUES('Saved Item','Author S',85,'saved',?,?)",
            (source_id, "saved-item-author-s"),
        ).lastrowid
        rejected_id = con.execute(
            "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
            "VALUES('Rejected Item','Author R',60,'rejected',?,?)",
            (source_id, "rejected-item-author-r"),
        ).lastrowid
        con.execute(
            "INSERT INTO feedback(candidate_id,action) VALUES(?,'reject')",
            (rejected_id,),
        )
        later_id = con.execute(
            "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
            "VALUES('Later Item','Author L',70,'maybe_later',?,?)",
            (source_id, "later-item-author-l"),
        ).lastrowid
        for cid in (saved_id, rejected_id, later_id):
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted' WHERE candidate_id=?",
                (cid,),
            )

    initial_runs = row("SELECT COUNT(*) count FROM recommendation_runs")["count"]
    with TestClient(app, headers=authenticated_headers()) as client:
        for status in ("saved", "decisions", "rejected", "maybe_later"):
            res = client.get(f"/api/recommendations?status={status}&limit=8&offset=0")
            assert res.status_code == 200
            assert res.headers.get("X-Bookward-Has-More") == "false"
            assert res.headers.get("X-Bookward-Recommendation-Run") is None
            assert all(item["recommendation_run_id"] == "" for item in res.json())

        settings_res = client.get("/api/settings")
        assert settings_res.status_code == 200
        assert "embedding_backend" in settings_res.json()

        sources_res = client.get("/api/sources")
        assert sources_res.status_code == 200
        default_source = next(item for item in sources_res.json() if item["is_default"])
        toggle_res = client.put(f"/api/sources/{default_source['id']}/toggle", json={})
        assert toggle_res.status_code == 200

        put_settings = client.put(
            "/api/settings", json={"librarr_media_type": "ebook"}
        )
        assert put_settings.status_code == 200

        untracked_overview = client.get(
            "/api/overview?recommendation_limit=24&track_impressions=false"
        )
        assert untracked_overview.status_code == 200
        assert untracked_overview.json()["recommendation_run_id"] == ""

    final_runs = row("SELECT COUNT(*) count FROM recommendation_runs")["count"]
    assert final_runs == initial_runs


def test_shortlist_read_attribution_credits_discovery_exposure_over_non_discovery_runs(
    database,
):
    recommendations, discovery_run_id = tracked_recommendations(status="recommended")
    manual_book = recommendations[0]
    imported_book = recommendations[1]

    with TestClient(app, headers=authenticated_headers()) as client:
        for book in (manual_book, imported_book):
            save_res = client.post(
                f"/api/recommendations/{book['id']}/feedback",
                json={"action": "save", "run_id": discovery_run_id},
            )
            assert save_res.status_code == 200

        # Querying shortlist must create zero runs.
        shortlist_res = client.get("/api/recommendations?status=saved&limit=8&offset=0")
        assert shortlist_res.status_code == 200
        assert shortlist_res.headers.get("X-Bookward-Recommendation-Run") is None

        # Simulate a legacy shortlist run with newer presented_at and visible_at timestamps.
        with transaction() as con:
            con.execute(
                "INSERT INTO recommendation_runs(id,policy,policy_version,session_id,candidate_count,metadata,created_at) "
                "VALUES('legacy-saved-run','legacy','v0','',2,'{\"status\":\"saved\"}','2098-06-01T12:00:00+00:00')"
            )
            for idx, book in enumerate((manual_book, imported_book), start=1):
                con.execute(
                    "INSERT INTO recommendation_impressions(run_id,candidate_id,rank,score,propensity,presented_at,visible_at) "
                    "VALUES('legacy-saved-run',?,?,80.0,1.0,'2098-06-01T12:00:00+00:00','2098-06-01T12:05:00+00:00')",
                    (book["id"], idx),
                )
            # Ensure discovery exposures precede the manual read timestamp and legacy run.
            con.execute(
                "UPDATE recommendation_impressions SET presented_at='2025-01-01T00:00:00+00:00', "
                "visible_at='2025-01-01T00:01:00+00:00' WHERE run_id=?",
                (discovery_run_id,),
            )

        read_res = client.post(
            f"/api/recommendations/{manual_book['id']}/read", json={"rating": 5}
        )
        assert read_res.status_code == 200

    manual_outcome = row(
        "SELECT i.run_id,i.rank,o.label,o.label_kind "
        "FROM recommendation_outcomes o "
        "JOIN recommendation_impressions i ON i.id=o.impression_id "
        "JOIN recommendation_events e ON e.id=o.event_id "
        "WHERE e.candidate_id=? AND e.source='manual_read'",
        (manual_book["id"],),
    )
    assert manual_outcome == {
        "run_id": discovery_run_id,
        "rank": 1,
        "label": 1.0,
        "label_kind": "rating_positive",
    }

    csv_payload = (
        "Title,Author,My Rating,Date Read,Exclusive Shelf\n"
        f"{imported_book['title']},{imported_book['author']},5,2099/01/02,read\n"
    ).encode("utf-8")
    assert import_goodreads_csv(csv_payload) == 1
    imported_outcome = row(
        "SELECT i.run_id,i.rank,o.label,o.label_kind "
        "FROM recommendation_outcomes o "
        "JOIN recommendation_impressions i ON i.id=o.impression_id "
        "JOIN recommendation_events e ON e.id=o.event_id "
        "WHERE e.candidate_id=? AND e.source='read_import'",
        (imported_book["id"],),
    )
    assert imported_outcome == {
        "run_id": discovery_run_id,
        "rank": 2,
        "label": 1.0,
        "label_kind": "rating_positive",
    }


def test_paginated_exploration_uses_same_diversified_tail(database, monkeypatch):
    import afterword_engine.decision_evidence as evidence_module
    import afterword_engine.exploration as exploration_module
    import afterword_engine.main as main_module
    from afterword_engine.exploration import exploration_rng

    candidate_ids = []
    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE is_default=1 LIMIT 1"
        ).fetchone()[0]
        con.execute("DELETE FROM candidates")
        for index in range(1, 36):
            author = "Repeated Author" if 24 <= index <= 27 else f"Author {index}"
            candidate_id = con.execute(
                "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
                "VALUES(?,?,?,'recommended',?,?)",
                (f"Book {index}", author, 90 - index * 0.1, source_id, f"book-{index}"),
            ).lastrowid
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted' WHERE candidate_id=?",
                (candidate_id,),
            )
            candidate_ids.append(candidate_id)

    monkeypatch.setattr(settings, "exploration_enabled", True)
    monkeypatch.setattr(settings, "exploration_epsilon", 1.0)
    monkeypatch.setattr(settings, "exploration_stable_top_k", 8)
    monkeypatch.setattr(
        main_module, "exploration_rng", lambda *_: exploration_rng("legacy:session", "0")
    )
    monkeypatch.setattr(exploration_module, "exploration_rng", main_module.exploration_rng)
    slate_sizes = []
    diversify = main_module.diversify_discovery_slate

    def capture_slate_size(*args, **kwargs):
        slate_sizes.append(kwargs["slate_size"])
        return diversify(*args, **kwargs)

    monkeypatch.setattr(main_module, "diversify_discovery_slate", capture_slate_size)

    with TestClient(app, headers=authenticated_headers()) as client:
        overview = client.get("/api/overview?recommendation_limit=24").json()
        seed_run = overview["recommendation_run_id"]
        first = [item["id"] for item in overview["recommendations"] if item["status"] == "recommended"]
        second_response = client.get(
            f"/api/recommendations?status=recommended&limit=8&offset=24&seed_run_id={seed_run}"
        )
        second = [item["id"] for item in second_response.json()]
        third_response = client.get(
            f"/api/recommendations?status=recommended&limit=8&offset=32&seed_run_id={seed_run}"
        )
        third = [item["id"] for item in third_response.json()]

    assert len(first) == 24
    assert len(second) == 8
    assert len(third) == 3
    assert len(set(first + second + third)) == 35
    assert set(first + second + third) == set(candidate_ids)
    assert slate_sizes == [None, None, None]
    with connect() as con:
        evidence = load_decision_evidence(con, seed_run)
    assert evidence is not None
    assert evidence_module.verify_decision_evidence_replay(evidence)["matches_archived"]


@pytest.mark.parametrize(
    ("enabled", "epsilon", "stable_top_k"),
    [(False, 1.0, 2), (True, 0.0, 2), (True, 1.0, 9)],
)
def test_discovery_keeps_bounded_slate_without_tail_shuffle(
    database, monkeypatch, enabled, epsilon, stable_top_k
):
    import afterword_engine.main as main_module

    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE is_default=1 LIMIT 1"
        ).fetchone()[0]
        con.execute("DELETE FROM candidates")
        for index in range(10):
            candidate_id = con.execute(
                "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
                "VALUES(?,?,?,'recommended',?,?)",
                (f"Book {index}", f"Author {index}", 90 - index, source_id, f"book-{index}"),
            ).lastrowid
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted' WHERE candidate_id=?",
                (candidate_id,),
            )

    monkeypatch.setattr(settings, "exploration_enabled", enabled)
    monkeypatch.setattr(settings, "exploration_epsilon", epsilon)
    monkeypatch.setattr(settings, "exploration_stable_top_k", stable_top_k)
    slate_sizes = []
    diversify = main_module.diversify_discovery_slate

    def capture_slate_size(*args, **kwargs):
        slate_sizes.append(kwargs["slate_size"])
        return diversify(*args, **kwargs)

    monkeypatch.setattr(main_module, "diversify_discovery_slate", capture_slate_size)
    items, _, has_more = main_module.tracked_recommendations_page(
        status="recommended", limit=4
    )

    assert len(items) == 4
    assert has_more is True
    assert slate_sizes == [4]


def test_paginated_discovery_forms_stable_exploration_partition_with_exact_propensities(
    database, monkeypatch
):
    import afterword_engine.main as main_module

    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE is_default=1 LIMIT 1"
        ).fetchone()[0]
        con.execute("DELETE FROM candidates")
        for index in range(35):
            cid = con.execute(
                "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
                "VALUES(?,?,?,'recommended',?,?)",
                (
                    f"Partition Book {index + 1}",
                    f"Partition Author {index + 1}",
                    round(99.0 - index * 0.5, 2),
                    source_id,
                    f"partition-book-{index + 1}",
                ),
            ).lastrowid
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted' WHERE candidate_id=?",
                (cid,),
            )

    monkeypatch.setattr(settings, "exploration_enabled", True)
    monkeypatch.setattr(settings, "exploration_epsilon", 1.0)
    monkeypatch.setattr(settings, "exploration_stable_top_k", 8)

    with TestClient(app, headers=authenticated_headers()) as client:
        overview_res = client.get("/api/overview?recommendation_limit=24")
        assert overview_res.status_code == 200
        overview_body = overview_res.json()
        run_0 = overview_body["recommendation_run_id"]
        assert run_0
        page_0_ids = [
            item["id"]
            for item in overview_body["recommendations"]
            if item["status"] == "recommended"
        ]
        assert len(page_0_ids) == 24

        page_1_res = client.get(
            f"/api/recommendations?status=recommended&limit=8&offset=24&seed_run_id={run_0}"
        )
        assert page_1_res.status_code == 200
        assert page_1_res.headers.get("X-Bookward-Has-More") == "true"
        run_24 = page_1_res.headers.get("X-Bookward-Recommendation-Run")
        assert run_24 and run_24 != run_0
        page_1_ids = [item["id"] for item in page_1_res.json()]
        assert len(page_1_ids) == 8

        # Chaining seed_run_id from page 2's run resolves back to the root exploration seed.
        page_2_res = client.get(
            f"/api/recommendations?status=recommended&limit=8&offset=32&seed_run_id={run_24}"
        )
        assert page_2_res.status_code == 200
        assert page_2_res.headers.get("X-Bookward-Has-More") == "false"
        page_2_ids = [item["id"] for item in page_2_res.json()]
        assert len(page_2_ids) == 3

        combined = page_0_ids + page_1_ids + page_2_ids
        assert len(combined) == 35
        assert len(set(combined)) == 35

        # Window-based fallback without seed_run_id also reuses the recent discovery seed.
        window_p1 = client.get(
            "/api/recommendations?status=recommended&limit=8&offset=24"
        ).json()
        window_p2 = client.get(
            "/api/recommendations?status=recommended&limit=8&offset=32"
        ).json()
        assert [item["id"] for item in window_p1] == page_1_ids
        assert [item["id"] for item in window_p2] == page_2_ids

    # Exact marginal propensities at epsilon=1.0: top 8 = 1.0, all 27 tail slots = 1/27.
    expected_tail_propensity = 1.0 / (35 - 8)
    with connect() as con:
        p0_imps = con.execute(
            "SELECT rank,propensity FROM recommendation_impressions WHERE run_id=? ORDER BY rank",
            (run_0,),
        ).fetchall()
        p1_imps = con.execute(
            "SELECT rank,propensity FROM recommendation_impressions WHERE run_id=? ORDER BY rank",
            (run_24,),
        ).fetchall()
    assert [r["rank"] for r in p0_imps] == list(range(1, 25))
    assert all(r["propensity"] == pytest.approx(1.0) for r in p0_imps[:8])
    assert all(
        r["propensity"] == pytest.approx(expected_tail_propensity)
        for r in p0_imps[8:]
    )
    assert [r["rank"] for r in p1_imps] == list(range(25, 33))
    assert all(
        r["propensity"] == pytest.approx(expected_tail_propensity)
        for r in p1_imps
    )

    # Independent offset=0 runs draw fresh exploration permutations across refreshes.
    tail_orders = set()
    for _ in range(6):
        fresh_items, fresh_run = tracked_recommendations(
            status="recommended", limit=35, offset=0
        )
        assert fresh_run
        tail_orders.add(tuple(item["id"] for item in fresh_items[8:]))
    assert len(tail_orders) > 1

    # Personalization failure fallback branch also honors seed_run_id across pages.
    def broken_personalize(*_args, **_kwargs):
        raise RuntimeError("simulated ranking failure")

    monkeypatch.setattr(main_module, "personalize_recommendations", broken_personalize)
    with profile_scope("legacy"), session_scope("sess:fallback0001"):
        fb_p0, fb_seed_run, fb_has_more_0 = main_module.tracked_recommendations_page(
            status="recommended", limit=24, offset=0
        )
        fb_p1, _, fb_has_more_1 = main_module.tracked_recommendations_page(
            status="recommended", limit=8, offset=24, seed_run_id=fb_seed_run
        )
        fb_p2, _, fb_has_more_2 = main_module.tracked_recommendations_page(
            status="recommended", limit=8, offset=32, seed_run_id=fb_seed_run
        )
    assert (fb_has_more_0, fb_has_more_1, fb_has_more_2) == (True, True, False)
    fb_ids = [item["id"] for item in [*fb_p0, *fb_p1, *fb_p2]]
    assert len(fb_ids) == 35
    assert len(set(fb_ids)) == 35


def test_empty_run_id_feedback_falls_back_to_latest_discovery_impression(database):
    first_slate, earlier_discovery_run = tracked_recommendations(status="recommended")
    target = first_slate[0]
    _set_candidate_exposure_time(
        target["id"], earlier_discovery_run, "2026-01-01T10:00:00+00:00"
    )

    second_slate, latest_discovery_run = tracked_recommendations(status="recommended")
    assert latest_discovery_run != earlier_discovery_run
    assert target["id"] in {item["id"] for item in second_slate}
    _set_candidate_exposure_time(
        target["id"], latest_discovery_run, "2026-01-02T10:00:00+00:00"
    )
    latest_rank = next(
        idx for idx, item in enumerate(second_slate, start=1) if item["id"] == target["id"]
    )

    with transaction() as con:
        con.execute(
            "INSERT INTO recommendation_runs(id,policy,policy_version,session_id,candidate_count,metadata,created_at) "
            "VALUES('legacy-saved-newer','legacy','v0','',1,'{\"status\":\"saved\"}','2026-01-03T10:00:00+00:00')"
        )
        con.execute(
            "INSERT INTO recommendation_impressions(run_id,candidate_id,rank,score,propensity,presented_at,visible_at) "
            "VALUES('legacy-saved-newer',?,1,75.0,1.0,'2026-01-03T10:00:00+00:00','2026-01-03T10:01:00+00:00')",
            (target["id"],),
        )

    with connect() as con:
        assert _find_latest_impression(con, target["id"])["run_id"] == latest_discovery_run
        assert _find_latest_impression(con, target["id"], None)["run_id"] == latest_discovery_run
        assert _find_latest_impression(con, target["id"], "")["run_id"] == latest_discovery_run
        assert _find_latest_impression(con, target["id"], "   ")["run_id"] == latest_discovery_run
        assert (
            _find_latest_impression(con, target["id"], earlier_discovery_run)["run_id"]
            == earlier_discovery_run
        )

    with TestClient(app, headers=authenticated_headers()) as client:
        # Explicit earlier Discover run credits that exact slate, not the newer one.
        save_res = client.post(
            f"/api/recommendations/{target['id']}/feedback",
            json={"action": "save", "run_id": earlier_discovery_run},
        )
        assert save_res.status_code == 200
        explicit_decision_id = save_res.json()["decision_id"]

        shortlist_items = client.get(
            "/api/recommendations?status=saved&limit=8&offset=0"
        ).json()
        shortlisted = next(
            item for item in shortlist_items if item["id"] == target["id"]
        )
        assert shortlisted["recommendation_run_id"] == earlier_discovery_run

        explicit_outcome = row(
            "SELECT i.run_id,o.confidence "
            "FROM recommendation_outcomes o "
            "JOIN recommendation_impressions i ON i.id=o.impression_id "
            "JOIN recommendation_events e ON e.id=o.event_id "
            "WHERE e.event_key=?",
            (f"feedback:{explicit_decision_id}",),
        )
        assert explicit_outcome == {"run_id": earlier_discovery_run, "confidence": 0.8}

        # Shortlist/history forms submit recommendation_run_id="" (empty string).
        restore_res = client.post(
            f"/api/recommendations/{target['id']}/feedback",
            json={"action": "restore", "run_id": ""},
        )
        assert restore_res.status_code == 200

        reject_empty_res = client.post(
            f"/api/recommendations/{target['id']}/feedback",
            json={"action": "reject", "run_id": ""},
        )
        assert reject_empty_res.status_code == 200
        reject_empty_decision_id = reject_empty_res.json()["decision_id"]

        empty_event = row(
            "SELECT id,run_id,event_type FROM recommendation_events WHERE event_key=?",
            (f"feedback:{reject_empty_decision_id}",),
        )
        assert empty_event["run_id"] is None
        assert empty_event["event_type"] == "reject"
        empty_outcome = row(
            "SELECT i.run_id,i.rank,o.label,o.label_kind,o.confidence "
            "FROM recommendation_outcomes o "
            "JOIN recommendation_impressions i ON i.id=o.impression_id "
            "WHERE o.event_id=?",
            (empty_event["id"],),
        )
        assert empty_outcome == {
            "run_id": latest_discovery_run,
            "rank": latest_rank,
            "label": 0.0,
            "label_kind": "explicit_feedback",
            "confidence": 0.5,
        }

        # Omitted run_id likewise falls back to the latest Discover impression.
        restore_omitted_res = client.post(
            f"/api/recommendations/{target['id']}/feedback",
            json={"action": "restore"},
        )
        assert restore_omitted_res.status_code == 200

        save_omitted_res = client.post(
            f"/api/recommendations/{target['id']}/feedback",
            json={"action": "save"},
        )
        assert save_omitted_res.status_code == 200
        save_omitted_decision_id = save_omitted_res.json()["decision_id"]

    omitted_event = row(
        "SELECT id,run_id,event_type FROM recommendation_events WHERE event_key=?",
        (f"feedback:{save_omitted_decision_id}",),
    )
    assert omitted_event["run_id"] is None
    assert omitted_event["event_type"] == "save"
    omitted_outcome = row(
        "SELECT i.run_id,i.rank,o.label,o.label_kind,o.confidence "
        "FROM recommendation_outcomes o "
        "JOIN recommendation_impressions i ON i.id=o.impression_id "
        "WHERE o.event_id=?",
        (omitted_event["id"],),
    )
    assert omitted_outcome == {
        "run_id": latest_discovery_run,
        "rank": latest_rank,
        "label": 1.0,
        "label_kind": "explicit_feedback",
        "confidence": 0.5,
    }


def test_create_recommendation_run_guards_and_non_discovery_caller_skip(database):
    from afterword_engine.main import tracked_recommendations_page

    candidate_id = row("SELECT id FROM candidates LIMIT 1")["id"]

    for bad_status in (
        "saved",
        "decisions",
        "rejected",
        "maybe_later",
        "imported",
        "new",
        "read",
    ):
        with pytest.raises(
            ValueError, match="only be created for discovery slates"
        ):
            create_recommendation_run(
                [{"id": candidate_id, "score": 80, "status": "recommended"}],
                status=bad_status,
            )

    for bad_item_status in (
        "saved",
        "imported",
        "rejected",
        "maybe_later",
        "decisions",
        "excluded",
        "read",
    ):
        with pytest.raises(
            ValueError,
            match="may not log shortlist, imported, or archived items",
        ):
            create_recommendation_run(
                [{"id": candidate_id, "score": 80, "status": bad_item_status}],
                status="recommended",
            )

    for bad_offset in (-1, True):
        with pytest.raises(ValueError, match="non-negative integer"):
            create_recommendation_run(
                [{"id": candidate_id, "score": 80, "status": "recommended"}],
                offset=bad_offset,
            )

    before_runs = row("SELECT COUNT(*) count FROM recommendation_runs")["count"]
    for non_discovery in ("saved", "decisions", "rejected", "maybe_later"):
        _items, skipped_run_id, _more = tracked_recommendations_page(
            status=non_discovery, limit=8, offset=0
        )
        assert skipped_run_id == ""
    assert row("SELECT COUNT(*) count FROM recommendation_runs")["count"] == before_runs


def test_legacy_saved_runs_are_excluded_without_discovery_run_and_with_explicit_run_id(
    database,
):
    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE is_default=1 LIMIT 1"
        ).fetchone()[0]
        only_saved_id = con.execute(
            "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
            "VALUES('Legacy Saved Only','Legacy Author',75.0,'saved',?,?)",
            (source_id, "legacy-saved-only"),
        ).lastrowid
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted' WHERE candidate_id=?",
            (only_saved_id,),
        )
        con.execute(
            "INSERT INTO recommendation_runs(id,policy,policy_version,session_id,candidate_count,metadata,created_at) "
            "VALUES('legacy-saved-only','legacy','v0','',1,'{\"status\":\"saved\"}','2025-01-01T00:00:00+00:00')"
        )
        con.execute(
            "INSERT INTO recommendation_impressions(run_id,candidate_id,rank,score,propensity,presented_at,visible_at) "
            "VALUES('legacy-saved-only',?,1,75.0,1.0,'2025-01-01T00:00:00+00:00','2025-01-01T00:01:00+00:00')",
            (only_saved_id,),
        )

    with TestClient(app, headers=authenticated_headers()) as client:
        # Feedback without run_id, with empty run_id, and with explicit legacy run_id
        # must all refuse to attribute an outcome to a non-discovery "saved" run.
        r1 = client.post(
            f"/api/recommendations/{only_saved_id}/feedback",
            json={"action": "reject", "run_id": ""},
        )
        assert r1.status_code == 200
        r2 = client.post(
            f"/api/recommendations/{only_saved_id}/feedback",
            json={"action": "save", "run_id": "legacy-saved-only"},
        )
        assert r2.status_code == 200
        r3 = client.post(
            f"/api/recommendations/{only_saved_id}/read",
            json={"rating": 5},
        )
        assert r3.status_code == 200

    csv_payload = (
        "Title,Author,My Rating,Date Read,Exclusive Shelf\n"
        "Legacy Saved Only,Legacy Author,5,2099/01/02,read\n"
    ).encode("utf-8")
    assert import_goodreads_csv(csv_payload) == 1
    assert (
        row(
            "SELECT COUNT(*) count FROM recommendation_outcomes o "
            "JOIN recommendation_impressions i ON i.id=o.impression_id "
            "WHERE i.candidate_id=?",
            (only_saved_id,),
        )["count"]
        == 0
    )

    # When two Discover runs exist for the same candidate, an explicit missing,
    # mismatched, or legacy non-Discover run ID must return no attributed impression
    # rather than falling through and crediting the wrong Discover slate.
    first_slate, discovery_run_early = tracked_recommendations(status="recommended")
    both_book = first_slate[0]
    other_book = first_slate[1]
    _set_candidate_exposure_time(
        both_book["id"], discovery_run_early, "2026-01-01T10:00:00+00:00"
    )

    second_slate, discovery_run_late = tracked_recommendations(status="recommended")
    assert discovery_run_late != discovery_run_early
    assert both_book["id"] in {item["id"] for item in second_slate}
    _set_candidate_exposure_time(
        both_book["id"], discovery_run_late, "2026-01-02T10:00:00+00:00"
    )

    mismatched_discovery_run = create_recommendation_run(
        [{"id": other_book["id"], "score": 70.0, "status": "recommended"}],
        status="recommended",
    )

    with transaction() as con:
        for legacy_id, raw_meta in (
            ("legacy-saved-both", '{"status":"saved"}'),
            ("legacy-decisions-both", '{"status":"decisions"}'),
            ("legacy-malformed-both", "{not-valid-json"),
        ):
            con.execute(
                "INSERT INTO recommendation_runs(id,policy,policy_version,session_id,candidate_count,metadata,created_at) "
                "VALUES(?,'legacy','v0','',1,?,'2098-01-01T00:00:00+00:00')",
                (legacy_id, raw_meta),
            )
            con.execute(
                "INSERT INTO recommendation_impressions(run_id,candidate_id,rank,score,propensity,presented_at,visible_at) "
                "VALUES(?,?,1,75.0,1.0,'2098-01-01T00:00:00+00:00','2098-01-01T00:01:00+00:00')",
                (legacy_id, both_book["id"]),
            )

    with connect() as con:
        assert _find_latest_impression(con, both_book["id"], "missing-discover-run") is None
        assert _find_latest_impression(con, both_book["id"], mismatched_discovery_run) is None
        assert _find_latest_impression(con, both_book["id"], "legacy-saved-both") is None
        assert _find_latest_impression(con, both_book["id"], "legacy-decisions-both") is None
        assert _find_latest_impression(con, both_book["id"], "legacy-malformed-both") is None
        assert (
            _find_latest_impression(con, both_book["id"])["run_id"]
            == discovery_run_late
        )
        assert (
            _find_latest_impression(con, both_book["id"], "")["run_id"]
            == discovery_run_late
        )
        assert (
            _find_latest_impression(con, both_book["id"], discovery_run_early)["run_id"]
            == discovery_run_early
        )

    with TestClient(app, headers=authenticated_headers()) as client:
        legacy_res = client.post(
            f"/api/recommendations/{both_book['id']}/feedback",
            json={"action": "save", "run_id": "legacy-saved-both"},
        )
        assert legacy_res.status_code == 200
        decision_id = legacy_res.json()["decision_id"]

        missing_res = client.post(
            f"/api/recommendations/{both_book['id']}/feedback",
            json={"action": "reject", "run_id": "missing-discover-run"},
        )
        assert missing_res.status_code == 400

        mismatched_res = client.post(
            f"/api/recommendations/{both_book['id']}/feedback",
            json={"action": "reject", "run_id": mismatched_discovery_run},
        )
        assert mismatched_res.status_code == 400

    legacy_event = row(
        "SELECT id,run_id FROM recommendation_events WHERE event_key=?",
        (f"feedback:{decision_id}",),
    )
    assert legacy_event["run_id"] == "legacy-saved-both"
    assert (
        row(
            "SELECT COUNT(*) count FROM recommendation_outcomes WHERE event_id=?",
            (legacy_event["id"],),
        )["count"]
        == 0
    )
    assert (
        row(
            "SELECT COUNT(*) count FROM recommendation_outcomes o "
            "JOIN recommendation_impressions i ON i.id=o.impression_id "
            "WHERE i.candidate_id=?",
            (both_book["id"],),
        )["count"]
        == 0
    )
    assert (
        row(
            "SELECT COUNT(*) count FROM recommendation_evidence_outcomes "
            "WHERE candidate_id=?",
            (both_book["id"],),
        )["count"]
        == 0
    )


def test_internal_settings_and_sources_endpoints_enforce_auth_and_mask_secrets(
    database, monkeypatch
):
    from afterword_engine.secrets import seal

    with transaction() as con:
        for key, raw in (
            ("librarr_api_key", "super-secret-librarr"),
            ("embedding_api_key", "super-secret-embed"),
            ("nyt_api_key", "super-secret-nyt"),
            ("association_google_books_api_key", "super-secret-gbooks"),
            ("llm_rerank_api_key", "super-secret-llm"),
            ("digest_discord_webhook_url", "https://discord.example/secret-webhook"),
            ("digest_smtp_password", "super-secret-smtp"),
        ):
            con.execute(
                "INSERT INTO settings(key,value,secret) VALUES(?,?,1) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value,secret=1",
                (key, seal(raw)),
            )

    # Unauthenticated requests are rejected with 401.
    with TestClient(app) as unauth_client:
        for path in ("/api/settings", "/api/sources"):
            res = unauth_client.get(path)
            assert res.status_code == 401

    # When service_secret is configured, missing/wrong x-bookward-service is rejected with 403 service_auth_mismatch.
    auth_headers = authenticated_headers()
    monkeypatch.setattr(settings, "service_secret", "shared-engine-secret")
    with TestClient(app, headers=auth_headers) as missing_service_client:
        for path in ("/api/settings", "/api/sources"):
            res = missing_service_client.get(path)
            assert res.status_code == 403
            assert res.json()["code"] == "service_auth_mismatch"

    with TestClient(
        app,
        headers={**auth_headers, "x-bookward-service": "shared-engine-secret"},
    ) as client:
        settings_res = client.get("/api/settings")
        sources_res = client.get("/api/sources")
        overview_res = client.get("/api/overview?track_impressions=false")

    assert settings_res.status_code == 200
    assert sources_res.status_code == 200
    assert "no-store" in settings_res.headers.get("cache-control", "")
    assert "private" in settings_res.headers.get("cache-control", "")
    assert "no-store" in sources_res.headers.get("cache-control", "")
    assert "private" in sources_res.headers.get("cache-control", "")

    settings_payload = settings_res.json()
    serialized = json.dumps(settings_payload)
    assert "super-secret" not in serialized
    assert "secret-webhook" not in serialized
    assert "api_tokens" not in settings_payload
    assert settings_payload["librarr_api_key_set"] is True
    assert settings_payload["embedding_api_key_set"] is True
    assert settings_payload["nyt_api_key_set"] is True
    assert settings_payload["google_books_api_key_set"] is True
    assert settings_payload["llm_rerank"]["api_key_set"] is True
    assert settings_payload["digest"]["discord_webhook_set"] is True
    assert settings_payload["digest"]["smtp_password_set"] is True
    assert sources_res.json() == overview_res.json()["sources"]


def test_read_attribution_matches_subtitles_coauthors_isbns_and_verified_work_ids(database):
    from afterword_engine.identity import read_metadata_identity_hash

    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE is_default=1 LIMIT 1"
        ).fetchone()[0]
        con.execute("UPDATE candidates SET status='rejected'")
        con.execute("DELETE FROM reads")
        cand_subtitle = con.execute(
            "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
            "VALUES('Piranesi','Susanna Clarke',95,'recommended',?,'piranesi-base')",
            (source_id,),
        ).lastrowid
        cand_coauthor = con.execute(
            "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
            "VALUES('Good Omens','Terry Pratchett & Neil Gaiman',94,'recommended',?,'good-omens-co')",
            (source_id,),
        ).lastrowid
        cand_isbn = con.execute(
            "INSERT INTO candidates(title,author,score,status,source_id,isbn13,normalized_key) "
            "VALUES('Hospitality Edition','Catalog Author',93,'recommended',?,'9780593418574','hosp-isbn')",
            (source_id,),
        ).lastrowid
        cand_work = con.execute(
            "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
            "VALUES('The Golden Compass','Philip Pullman',92,'recommended',?,'golden-compass-work')",
            (source_id,),
        ).lastrowid
        cand_quarantined = con.execute(
            "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
            "VALUES('Quarantined Guess','Wrong Author',50,'new',?,'quarantined-guess')",
            (source_id,),
        ).lastrowid
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',provider='openlibrary',"
            "work_id='/works/OL777W' WHERE candidate_id=?",
            (cand_work,),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='quarantine',provider='openlibrary',"
            "work_id='/works/OL888W' WHERE candidate_id=?",
            (cand_quarantined,),
        )

    run_id = create_recommendation_run(
        [
            {"id": cand_subtitle, "score": 95},
            {"id": cand_coauthor, "score": 94},
            {"id": cand_isbn, "score": 93},
            {"id": cand_work, "score": 92},
            {"id": cand_quarantined, "score": 50},
        ]
    )
    for cid in (cand_subtitle, cand_coauthor, cand_isbn, cand_work, cand_quarantined):
        _set_candidate_exposure_time(cid, run_id, "2026-01-05T12:00:00+00:00")

    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source) VALUES(?,?,?,?,?)",
            ("Piranesi: A Novel", "Susanna Clarke", 5, "2026-01-10", "goodreads_csv"),
        )
        con.execute(
            "INSERT INTO reads(title,author,additional_authors,rating,read_at,source) "
            "VALUES(?,?,?,?,?,?)",
            ("Good Omens", "Neil Gaiman", "Terry Pratchett", 4, "2026-01-10", "goodreads_csv"),
        )
        con.execute(
            "INSERT INTO reads(title,author,isbn,rating,read_at,source) VALUES(?,?,?,?,?,?)",
            ("Unreasonable Hospitality", "Will Guidara", "0593418573", 5, "2026-01-10", "goodreads_csv"),
        )
        work_read_id = con.execute(
            "INSERT INTO reads(title,author,isbn,rating,read_at,source) VALUES(?,?,?,?,?,?)",
            ("Northern Lights", "Philip Pullman", "9781407130221", 5, "2026-01-10", "goodreads_csv"),
        ).lastrowid
        work_read = dict(con.execute("SELECT * FROM reads WHERE id=?", (work_read_id,)).fetchone())
        con.execute(
            "INSERT INTO read_metadata(read_id,verified_work_id,identity_provider,"
            "identity_provider_id,identity_hash) VALUES(?,?,?,?,?)",
            (
                work_read_id,
                "/works/OL777W",
                "openlibrary",
                "/works/OL777W",
                read_metadata_identity_hash(work_read),
            ),
        )
        con.execute(
            "INSERT INTO reads(title,author,openlibrary_work_id,rating,read_at,source) "
            "VALUES(?,?,?,?,?,?)",
            ("Other Work", "Other Author", "/works/OL888W", 5, "2026-01-10", "goodreads_csv"),
        )
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf,title,author,added_at) VALUES(?,?,?,?)",
            ("to-read", "Piranesi", "Susanna Clarke", "2026-01-10"),
        )

    summary = attribute_read_outcomes()
    assert summary["outcomes_created"] == 4
    assert summary["reads_attributed"] == 4
    attributed_cids = {
        item["candidate_id"]
        for item in rows(
            "SELECT candidate_id FROM recommendation_events WHERE event_key LIKE 'read:%'"
        )
    }
    assert attributed_cids == {cand_subtitle, cand_coauthor, cand_isbn, cand_work}


def test_read_attribution_preserves_exposed_dune_with_duplicate_and_credits_latest_exposure(
    database, monkeypatch
):
    from contextlib import contextmanager
    import afterword_engine.learning as learning_mod

    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE is_default=1 LIMIT 1"
        ).fetchone()[0]
        con.execute("UPDATE candidates SET status='rejected'")
        con.execute("DELETE FROM reads")
        exposed_dune = con.execute(
            "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
            "VALUES('Dune','Frank Herbert',95,'recommended',?,'dune-primary')",
            (source_id,),
        ).lastrowid
        rejected_audio = con.execute(
            "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
            "VALUES('Dune (Unabridged)','Frank Herbert',80,'rejected',?,'dune-audio-dup')",
            (source_id,),
        ).lastrowid
        deluxe_dune = con.execute(
            "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
            "VALUES('Dune: Deluxe Edition','Frank Herbert',96,'recommended',?,'dune-deluxe')",
            (source_id,),
        ).lastrowid
        post_read_dune = con.execute(
            "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
            "VALUES('Dune (Dune Chronicles, Book One)','Frank Herbert',97,'recommended',?,'dune-post')",
            (source_id,),
        ).lastrowid
        piranesi_base = con.execute(
            "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
            "VALUES('Piranesi','Susanna Clarke',92,'recommended',?,'piranesi-early')",
            (source_id,),
        ).lastrowid
        piranesi_illus = con.execute(
            "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
            "VALUES('Piranesi (Illustrated Edition)','Susanna Clarke',92,'recommended',?,'piranesi-late')",
            (source_id,),
        ).lastrowid
        drawing_sequel = con.execute(
            "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
            "VALUES('The Dark Tower: The Drawing of the Three','Stephen King',90,'recommended',?,'dark-tower-2')",
            (source_id,),
        ).lastrowid
        con.execute(
            "UPDATE candidate_quality SET quality_status='rejected' WHERE candidate_id=?",
            (rejected_audio,),
        )

    early_dune_run = create_recommendation_run([{"id": exposed_dune, "score": 95}])
    _set_candidate_exposure_time(exposed_dune, early_dune_run, "2026-02-01T10:00:00+00:00")
    later_dune_run = create_recommendation_run([{"id": deluxe_dune, "score": 96}])
    _set_candidate_exposure_time(deluxe_dune, later_dune_run, "2026-02-05T10:00:00+00:00")
    after_read_run = create_recommendation_run([{"id": post_read_dune, "score": 97}])
    _set_candidate_exposure_time(post_read_dune, after_read_run, "2026-02-15T10:00:00+00:00")
    early_piranesi_run = create_recommendation_run([{"id": piranesi_base, "score": 92}])
    _set_candidate_exposure_time(piranesi_base, early_piranesi_run, "2026-02-02T10:00:00+00:00")
    later_piranesi_run = create_recommendation_run([{"id": piranesi_illus, "score": 92}])
    _set_candidate_exposure_time(piranesi_illus, later_piranesi_run, "2026-02-06T10:00:00+00:00")
    sequel_run = create_recommendation_run([{"id": drawing_sequel, "score": 90}])
    _set_candidate_exposure_time(drawing_sequel, sequel_run, "2026-02-03T10:00:00+00:00")

    with transaction() as con:
        dune_read_id = con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source) VALUES(?,?,?,?,?)",
            ("Dune", "Frank Herbert", None, "2026-02-10", "goodreads_csv"),
        ).lastrowid
        piranesi_read_id = con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source) VALUES(?,?,?,?,?)",
            ("Piranesi: A Novel", "Susanna Clarke", None, "2026-02-10", "goodreads_csv"),
        ).lastrowid
        con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source) VALUES(?,?,?,?,?)",
            ("The Dark Tower: The Gunslinger", "Stephen King", 5, "2026-02-10", "goodreads_csv"),
        )

    sql_statements: list[str] = []
    real_transaction = learning_mod.transaction

    @contextmanager
    def traced_transaction():
        with real_transaction() as con:
            con.set_trace_callback(sql_statements.append)
            try:
                yield con
            finally:
                con.set_trace_callback(None)

    monkeypatch.setattr(learning_mod, "transaction", traced_transaction)

    # Impressions are fetched via bounded LIMIT 1 indexed lookups, exact-identity 'Dune'
    # beats subtitle variants while remaining unaffected by unexposed 'Dune (Unabridged)',
    # equal-tier subtitle variants ('Piranesi') tie-break by latest prior exposure,
    # and 'The Dark Tower: The Gunslinger' does not falsely attribute to 'The Drawing of the Three'.
    first = attribute_read_outcomes()
    assert first["outcomes_created"] == 2
    assert first["reads_attributed"] == 2
    batch_impression_queries = [
        stmt
        for stmt in sql_statements
        if "FROM recommendation_impressions WHERE candidate_id IN" in stmt
    ]
    per_candidate_queries = [
        stmt
        for stmt in sql_statements
        if "FROM recommendation_impressions WHERE candidate_id=" in stmt
    ]
    assert batch_impression_queries == []
    assert len(per_candidate_queries) == 6
    assert all("LIMIT 1" in stmt for stmt in per_candidate_queries)

    dune_event = row(
        "SELECT id,run_id,candidate_id,value FROM recommendation_events WHERE event_key=?",
        (f"read:{dune_read_id:08d}",),
    )
    assert (dune_event["run_id"], dune_event["candidate_id"], dune_event["value"]) == (
        early_dune_run,
        exposed_dune,
        None,
    )
    piranesi_event = row(
        "SELECT id,run_id,candidate_id,value FROM recommendation_events WHERE event_key=?",
        (f"read:{piranesi_read_id:08d}",),
    )
    assert (piranesi_event["run_id"], piranesi_event["candidate_id"], piranesi_event["value"]) == (
        later_piranesi_run,
        piranesi_illus,
        None,
    )
    assert (
        row(
            "SELECT COUNT(*) count FROM recommendation_events WHERE candidate_id=?",
            (drawing_sequel,),
        )["count"]
        == 0
    )

    # Updating the read's rating updates the existing event/outcome in place without deleting rows.
    with real_transaction() as con:
        con.execute("UPDATE reads SET rating=5 WHERE id=?", (piranesi_read_id,))

    second = attribute_read_outcomes()
    assert second["outcomes_updated"] == 1
    updated_event = row(
        "SELECT id,run_id,candidate_id,value FROM recommendation_events WHERE event_key=?",
        (f"read:{piranesi_read_id:08d}",),
    )
    assert (
        updated_event["run_id"],
        updated_event["candidate_id"],
        updated_event["value"],
    ) == (later_piranesi_run, piranesi_illus, 5.0)
    outcomes = rows(
        "SELECT impression_id,read_id,label_kind FROM recommendation_outcomes WHERE event_id=?",
        (updated_event["id"],),
    )
    assert len(outcomes) == 1
    assert outcomes[0]["read_id"] == piranesi_read_id
    assert outcomes[0]["label_kind"] == "rating_positive"


def _expected_evidence_budget(con) -> int:
    return int(
        con.execute(
            "SELECT COALESCE(SUM(length(payload)),0) total "
            "FROM recommendation_run_evidence WHERE payload IS NOT NULL"
        ).fetchone()["total"]
        + con.execute(
            "SELECT COALESCE(SUM(length(vector)),0) total "
            "FROM recommendation_evidence_vectors"
        ).fetchone()["total"]
        + 96
        * con.execute(
            "SELECT COUNT(*) count FROM recommendation_run_evidence_vectors"
        ).fetchone()["count"]
        + con.execute(
            "SELECT COALESCE(SUM(72+length(identity_hash)),0) total "
            "FROM recommendation_run_evidence_candidates"
        ).fetchone()["total"]
        + con.execute(
            "SELECT COALESCE(SUM(160+length(CAST(candidate_snapshot_json AS BLOB))),0) total "
            "FROM recommendation_evidence_exposures"
        ).fetchone()["total"]
        + con.execute(
            "SELECT COALESCE(SUM(128+length(CAST(event_key AS BLOB)) "
            "+length(CAST(event_type AS BLOB))+length(CAST(source AS BLOB)) "
            "+length(CAST(occurred_at AS BLOB))),0) total "
            "FROM recommendation_evidence_events"
        ).fetchone()["total"]
        + con.execute(
            "SELECT COALESCE(SUM(192+length(CAST(event_key AS BLOB)) "
            "+length(CAST(label_kind AS BLOB))+length(CAST(presented_at AS BLOB)) "
            "+length(CAST(attributed_at AS BLOB)) "
            "+COALESCE(length(CAST(visible_at AS BLOB)),0)),0) total "
            "FROM recommendation_evidence_outcomes"
        ).fetchone()["total"]
    )


def test_manual_read_reconciles_across_goodreads_csv_and_rss_syncs(database, monkeypatch):
    import afterword_engine.ingestion as ingestion_module
    from afterword_engine.ingestion import import_goodreads_rss

    recommendations, run_early = tracked_recommendations()
    candidate = recommendations[0]
    _set_candidate_exposure_time(candidate["id"], run_early, "2025-05-01T10:00:00+00:00")
    _, run_late = tracked_recommendations()
    _set_candidate_exposure_time(candidate["id"], run_late, "2025-05-10T10:00:00+00:00")

    with TestClient(app, headers=authenticated_headers()) as client:
        marked = client.post(f"/api/recommendations/{candidate['id']}/read", json={})
    assert marked.status_code == 200
    read_id = marked.json()["read_id"]
    event_key = f"manual-read:{candidate['id']}:{read_id:08d}"

    initial_event = row("SELECT * FROM recommendation_events WHERE event_key=?", (event_key,))
    assert initial_event["run_id"] == run_late
    assert initial_event["value"] is None
    assert json.loads(initial_event["metadata"]) == {
        "read_source": "manual",
        "time_precision": "timestamp",
    }

    csv_buf = io.StringIO()
    writer = csv.writer(csv_buf)
    writer.writerow(["Title", "Author", "My Rating", "Date Read", "Exclusive Shelf"])
    writer.writerow([candidate["title"], candidate["author"], "5", "2025/05/05", "read"])
    csv_bytes = csv_buf.getvalue().encode("utf-8")

    assert import_goodreads_csv(csv_bytes) == 1
    assert import_goodreads_csv(csv_bytes) == 1

    reconciled = row("SELECT * FROM recommendation_events WHERE event_key=?", (event_key,))
    assert reconciled["run_id"] == run_early
    assert reconciled["value"] == 5.0
    assert json.loads(reconciled["metadata"]) == {
        "read_source": "manual",
        "time_precision": "day",
    }
    assert row("SELECT COUNT(*) count FROM recommendation_events WHERE event_type='read'")["count"] == 1
    assert row("SELECT COUNT(*) count FROM recommendation_outcomes WHERE event_id=?", (reconciled["id"],))["count"] == 1
    outcome = row("SELECT * FROM recommendation_outcomes WHERE event_id=?", (reconciled["id"],))
    assert outcome["label"] == 1.0
    assert outcome["label_kind"] == "rating_positive"
    assert row(
        "SELECT COUNT(*) count FROM recommendation_evidence_events WHERE event_key=?",
        (event_key,),
    )["count"] == 2
    assert row(
        "SELECT COUNT(*) count FROM recommendation_evidence_outcomes WHERE event_key=?",
        (event_key,),
    )["count"] == 2
    with connect() as con:
        assert load_decision_evidence(con, run_late)["outcomes"] == []
        early_outcomes = load_decision_evidence(con, run_early)["outcomes"]
        assert len(early_outcomes) == 1
        assert early_outcomes[0]["event_key"] == event_key
        assert early_outcomes[0]["event_revision"] == 2
        assert early_outcomes[0]["label"] == 1.0
        assert early_outcomes[0]["label_kind"] == "rating_positive"

    async def fake_fetch_bytes(*_args, **_kwargs):
        return b"", "application/rss+xml"

    class HistoricalFeed:
        entries = [
            {
                "title": candidate["title"],
                "author_name": candidate["author"],
                "user_rating": "4",
                "user_read_at": "2020/01/02",
            }
        ]

    monkeypatch.setattr(ingestion_module, "fetch_bytes", fake_fetch_bytes)
    monkeypatch.setattr(ingestion_module.feedparser, "parse", lambda _content: HistoricalFeed())

    assert asyncio.run(
        import_goodreads_rss("https://www.goodreads.com/review/list_rss/reader?shelf=read")
    ) == 1
    assert asyncio.run(
        import_goodreads_rss("https://www.goodreads.com/review/list_rss/reader?shelf=read")
    ) == 1

    cleared = row("SELECT * FROM recommendation_events WHERE event_key=?", (event_key,))
    assert cleared["run_id"] is None
    assert cleared["value"] == 4.0
    assert cleared["occurred_at"] == "2020/01/02"
    assert row("SELECT COUNT(*) count FROM recommendation_outcomes WHERE event_id=?", (cleared["id"],))["count"] == 0
    # Append-only evidence rows remain intact while replay filters to the latest revision.
    assert row(
        "SELECT COUNT(*) count FROM recommendation_evidence_events WHERE event_key=?",
        (event_key,),
    )["count"] == 3
    assert row(
        "SELECT COUNT(*) count FROM recommendation_evidence_outcomes WHERE event_key=?",
        (event_key,),
    )["count"] == 2
    with connect() as con:
        assert load_decision_evidence(con, run_late)["outcomes"] == []
        assert load_decision_evidence(con, run_early)["outcomes"] == []
    with transaction() as con:
        assert (
            con.execute("SELECT used_bytes FROM recommendation_evidence_budget WHERE id=1").fetchone()["used_bytes"]
            == _expected_evidence_budget(con)
        )


def test_goodreads_import_before_manual_read_reuses_read_event_key_and_keeps_browser_events_immutable(database):
    recommendations, run_id = tracked_recommendations()
    candidate = recommendations[0]
    _set_candidate_exposure_time(candidate["id"], run_id, "2025-01-01T10:00:00+00:00")

    csv_buf = io.StringIO()
    writer = csv.writer(csv_buf)
    writer.writerow(["Title", "Author", "My Rating", "Date Read", "Exclusive Shelf"])
    writer.writerow([candidate["title"], candidate["author"], "0", "2025/01/05", "read"])
    assert import_goodreads_csv(csv_buf.getvalue().encode("utf-8")) == 1

    read_row = row("SELECT id FROM reads WHERE title=? AND author=?", (candidate["title"], candidate["author"]))
    expected_key = f"read:{int(read_row['id']):08d}"
    assert row("SELECT COUNT(*) count FROM recommendation_events WHERE event_type='read'")["count"] == 1
    assert row("SELECT event_key,value FROM recommendation_events WHERE event_type='read'") == {
        "event_key": expected_key,
        "value": None,
    }

    with TestClient(app, headers=authenticated_headers()) as client:
        marked = client.post(
            f"/api/recommendations/{candidate['id']}/read",
            json={"rating": 4},
        )
        assert marked.status_code == 200

        accepted = client.post(
            "/api/telemetry/events",
            json={
                "events": [
                    {
                        "event_key": "immutable-browser-001",
                        "candidate_id": candidate["id"],
                        "run_id": run_id,
                        "event_type": "detail_open",
                        "metadata": {"surface": "discover"},
                    }
                ]
            },
        )
        rejected_metadata = client.post(
            "/api/telemetry/events",
            json={
                "events": [
                    {
                        "event_key": "immutable-browser-001",
                        "candidate_id": candidate["id"],
                        "run_id": run_id,
                        "event_type": "detail_open",
                        "metadata": {"surface": "saved"},
                    }
                ]
            },
        )
        rejected_value = client.post(
            "/api/telemetry/events",
            json={
                "events": [
                    {
                        "event_key": "immutable-browser-001",
                        "candidate_id": candidate["id"],
                        "run_id": run_id,
                        "event_type": "detail_open",
                        "value": 1.0,
                        "metadata": {"surface": "discover"},
                    }
                ]
            },
        )

    assert accepted.status_code == 200
    assert rejected_metadata.status_code == 400
    assert rejected_value.status_code == 400
    assert row("SELECT COUNT(*) count FROM recommendation_events WHERE event_type='read'")["count"] == 1
    assert row("SELECT event_key,value FROM recommendation_events WHERE event_type='read'") == {
        "event_key": expected_key,
        "value": 4.0,
    }
    assert row(
        "SELECT label,label_kind FROM recommendation_outcomes WHERE read_id=?",
        (read_row["id"],),
    ) == {"label": 1.0, "label_kind": "rating_positive"}


def test_goodreads_csv_and_rss_roll_back_reads_when_attribution_fails(database, monkeypatch):
    import afterword_engine.ingestion as ingestion_module
    import afterword_engine.learning as learning_module
    from afterword_engine.ingestion import import_goodreads_rss

    def fail_attribution(_con=None):
        raise RuntimeError("attribution failure")

    monkeypatch.setattr(learning_module, "attribute_read_outcomes", fail_attribution)

    with pytest.raises(RuntimeError, match="attribution failure"):
        import_goodreads_csv(
            b"Title,Author,My Rating,Date Read,Exclusive Shelf\nRollback Book,Writer,5,2025/02/01,read\n"
        )
    assert row("SELECT COUNT(*) count FROM reads WHERE title='Rollback Book'")["count"] == 0

    async def fake_fetch_bytes(*_args, **_kwargs):
        return b"", "application/rss+xml"

    class RssFeed:
        entries = [
            {
                "title": "Rollback RSS Book",
                "author_name": "Writer",
                "user_rating": "5",
                "user_read_at": "2025/02/01",
            }
        ]

    monkeypatch.setattr(ingestion_module, "fetch_bytes", fake_fetch_bytes)
    monkeypatch.setattr(ingestion_module.feedparser, "parse", lambda _content: RssFeed())
    with pytest.raises(RuntimeError, match="attribution failure"):
        asyncio.run(
            import_goodreads_rss("https://www.goodreads.com/review/list_rss/reader?shelf=read")
        )
    assert row("SELECT COUNT(*) count FROM reads WHERE title='Rollback RSS Book'")["count"] == 0


def test_read_attribution_matches_canonical_variants_and_tie_breaks_candidates(database):
    from afterword_engine.identity import read_metadata_identity_hash

    with transaction() as con:
        source_id = con.execute("SELECT id FROM sources WHERE is_default=1 LIMIT 1").fetchone()[0]
        con.execute("UPDATE candidates SET status='rejected'")

        def add_cand(
            title,
            author,
            *,
            key,
            status="recommended",
            score=80.0,
            isbn13="",
            work_id="",
            provider="",
        ):
            cand_id = con.execute(
                "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
                "VALUES(?,?,?,?,?,?)",
                (title, author, score, status, source_id, key),
            ).lastrowid
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',isbn13=?,work_id=?,provider=? "
                "WHERE candidate_id=?",
                (isbn13, work_id, provider, cand_id),
            )
            return int(cand_id)

        # 1a. Shown subtitle edition beats unshown exact duplicate; when both are shown, exact identity tie-breaks
        exact_unimpressed = add_cand(
            "Project Hail Mary", "Andy Weir", key="phm-exact", score=60.0
        )
        loose_subtitle_impressed = add_cand(
            "Project Hail Mary: A Novel", "Andy Weir", key="phm-subtitle", score=99.0
        )
        exact_both_impressed = add_cand(
            "Dune", "Frank Herbert", key="dune-exact", score=60.0
        )
        loose_both_impressed = add_cand(
            "Dune: Deluxe Edition", "Frank Herbert", key="dune-subtitle", score=99.0
        )
        # 1b. Unshown exact ISBN beats shown loose work-ID sibling
        isbn_exact_unimpressed = add_cand(
            "Unshown Exact Edition",
            "Edition Author",
            key="isbn-unshown-exact",
            isbn13="9780140449136",
            work_id="/works/OL1111111W",
            provider="openlibrary",
        )
        loose_work_impressed = add_cand(
            "Shown Sibling Edition",
            "Different Translator",
            key="work-shown-loose",
            work_id="/works/OL1111111W",
            provider="openlibrary",
        )
        # 1c. Subtitle variant matches when no exact-identity candidate exists
        subtitle_only_cand = add_cand(
            "The Dispossessed: An Ambiguous Utopia",
            "Ursula K. Le Guin",
            key="dispossessed-subtitle",
            score=82.0,
        )
        # 2. Leading article variant
        article_cand = add_cand(
            "The Left Hand of Darkness", "Ursula K. Le Guin", key="lhod-article"
        )
        # 3. Numeric alias variant
        numeric_cand = add_cand(
            "Slaughterhouse-Five", "Kurt Vonnegut", key="sh5-alias"
        )
        # 4. ISBN variant with distinct catalog title + active/score tie-breaking
        isbn_rejected = add_cand(
            "Edition Rejected",
            "Different Credit",
            key="isbn-rejected",
            status="rejected",
            score=98.0,
            isbn13="9780593418574",
        )
        isbn_lower = add_cand(
            "Edition Active Low",
            "Different Credit",
            key="isbn-low",
            status="recommended",
            score=75.0,
            isbn13="9780593418574",
        )
        isbn_higher = add_cand(
            "Edition Active High",
            "Different Credit",
            key="isbn-high",
            status="recommended",
            score=88.0,
            isbn13="9780593418574",
        )
        # 5. Open Library work variant via projected read_metadata
        work_cand = add_cand(
            "Translated Catalog Title",
            "Catalog Translator",
            key="ol-work-cand",
            work_id="/works/OL7654321W",
            provider="openlibrary",
        )

    impressed_ids = [
        loose_subtitle_impressed,
        exact_both_impressed,
        loose_both_impressed,
        loose_work_impressed,
        subtitle_only_cand,
        article_cand,
        numeric_cand,
        isbn_rejected,
        isbn_lower,
        isbn_higher,
        work_cand,
    ]
    run_id = create_recommendation_run(
        [{"id": cid, "score": 80} for cid in impressed_ids]
    )
    for cid in impressed_ids:
        _set_candidate_exposure_time(cid, run_id, "2025-03-01T12:00:00+00:00")
    assert exact_unimpressed not in impressed_ids
    assert isbn_exact_unimpressed not in impressed_ids

    with transaction() as con:
        con.executemany(
            "INSERT INTO reads(title,author,rating,read_at,isbn,source) VALUES(?,?,?,?,?,?)",
            [
                ("Project Hail Mary", "Andy Weir", 5, "2025-03-05", None, "goodreads_csv"),
                ("Dune", "Frank Herbert", 5, "2025-03-05", None, "goodreads_csv"),
                ("Unrelated Reader Title", "Other Credit", 5, "2025-03-05", "9780140449136", "goodreads_csv"),
                ("The Dispossessed", "Ursula K. Le Guin", 5, "2025-03-05", None, "goodreads_csv"),
                ("Left Hand of Darkness", "Ursula K. Le Guin", 5, "2025-03-05", None, "goodreads_csv"),
                ("Slaughterhouse 5", "Kurt Vonnegut Jr.", 4, "2025-03-05", None, "goodreads_csv"),
                ("Imported ISBN Edition", "Reader Credit", 5, "2025-03-05", "0593418573", "goodreads_csv"),
            ],
        )
        work_read_id = con.execute(
            "INSERT INTO reads(title,author,rating,read_at,isbn,source) VALUES(?,?,?,?,?,?)",
            ("Original Edition Title", "Original Author", 5, "2025-03-05", "9780306406157", "goodreads_csv"),
        ).lastrowid
        work_read = dict(
            con.execute("SELECT * FROM reads WHERE id=?", (work_read_id,)).fetchone()
        )
        con.execute(
            "INSERT INTO read_metadata(read_id,verified_work_id,identity_provider,identity_provider_id,identity_hash) "
            "VALUES(?,?,?,?,?)",
            (
                work_read_id,
                "/works/OL7654321W",
                "openlibrary",
                "/works/OL7654321W",
                read_metadata_identity_hash(work_read),
            ),
        )

    summary = attribute_read_outcomes()
    assert summary["outcomes_created"] == 7
    attributed_candidates = {
        int(item["candidate_id"])
        for item in [
            dict(r)
            for r in __import__("afterword_engine.database", fromlist=["rows"]).rows(
                "SELECT candidate_id FROM recommendation_events WHERE event_type='read'"
            )
        ]
    }
    assert attributed_candidates == {
        loose_subtitle_impressed,
        exact_both_impressed,
        subtitle_only_cand,
        article_cand,
        numeric_cand,
        isbn_higher,
        work_cand,
    }
    assert exact_unimpressed not in attributed_candidates
    assert loose_both_impressed not in attributed_candidates
    assert loose_work_impressed not in attributed_candidates


def test_three_part_read_event_key_cleans_up_on_rematch_and_pre_exposure_date(database):
    with transaction() as con:
        source_id = con.execute("SELECT id FROM sources WHERE is_default=1 LIMIT 1").fetchone()[0]
        cand_a = int(
            con.execute(
                "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
                "VALUES('Candidate Alpha','Writer One',85,'recommended',?,'cand-alpha')",
                (source_id,),
            ).lastrowid
        )
        cand_b = int(
            con.execute(
                "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
                "VALUES('Candidate Beta','Writer Two',85,'recommended',?,'cand-beta')",
                (source_id,),
            ).lastrowid
        )
        for cid in (cand_a, cand_b):
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted' WHERE candidate_id=?",
                (cid,),
            )

    with connect() as con:
        evidence = build_decision_evidence(
            con,
            base_pool=[],
            personalized_pool=[],
            final_pool=[],
            interaction_events=[],
            cached_vectors={},
            ranking_metadata={},
            discovery_slate_metadata={},
            request_context={},
        )
    run_id = create_recommendation_run(
        [{"id": cand_a, "score": 85}, {"id": cand_b, "score": 85}],
        decision_evidence=evidence,
    )
    _set_candidate_exposure_time(cand_a, run_id, "2025-03-01T10:00:00+00:00")
    _set_candidate_exposure_time(cand_b, run_id, "2025-03-01T10:00:00+00:00")

    with transaction() as con:
        read_id = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) "
                "VALUES('Candidate Alpha','Writer One',5,'2025-03-05','goodreads_csv')"
            ).lastrowid
        )
    assert attribute_read_outcomes()["outcomes_created"] == 1
    default_key = f"read:{read_id:08d}"
    three_part_key = f"read:{read_id:08d}:{cand_b}"

    # Switch read to Candidate B -> creates read:NNN:CAND_B and clears Candidate A.
    with transaction() as con:
        con.execute(
            "UPDATE reads SET title='Candidate Beta',author='Writer Two' WHERE id=?",
            (read_id,),
        )
    attribute_read_outcomes()
    assert row("SELECT run_id FROM recommendation_events WHERE event_key=?", (default_key,))["run_id"] is None
    assert row("SELECT run_id FROM recommendation_events WHERE event_key=?", (three_part_key,))["run_id"] == run_id
    assert row("SELECT COUNT(*) count FROM recommendation_outcomes WHERE read_id=?", (read_id,))["count"] == 1

    # Switch back to Candidate A -> 3-part key must be parsed and cleaned up (no double counting).
    with transaction() as con:
        con.execute(
            "UPDATE reads SET title='Candidate Alpha',author='Writer One' WHERE id=?",
            (read_id,),
        )
    attribute_read_outcomes()
    assert row("SELECT run_id FROM recommendation_events WHERE event_key=?", (three_part_key,))["run_id"] is None
    assert row("SELECT run_id FROM recommendation_events WHERE event_key=?", (default_key,))["run_id"] == run_id
    active_outcomes = __import__("afterword_engine.database", fromlist=["rows"]).rows(
        "SELECT i.candidate_id FROM recommendation_outcomes o "
        "JOIN recommendation_impressions i ON i.id=o.impression_id WHERE o.read_id=?",
        (read_id,),
    )
    assert [int(item["candidate_id"]) for item in active_outcomes] == [cand_a]
    with connect() as con:
        replayed = load_decision_evidence(con, run_id)["outcomes"]
        assert [int(item["candidate_id"]) for item in replayed] == [cand_a]

    # Re-match Candidate B, then stop matching any candidate -> 3-part key is cleaned up,
    # and a later re-match to Candidate A does not double-count.
    with transaction() as con:
        con.execute(
            "UPDATE reads SET title='Candidate Beta',author='Writer Two' WHERE id=?",
            (read_id,),
        )
    attribute_read_outcomes()
    assert row("SELECT run_id FROM recommendation_events WHERE event_key=?", (three_part_key,))["run_id"] == run_id
    with transaction() as con:
        con.execute(
            "UPDATE reads SET title='Unmatched Catalog Title',author='Nobody' WHERE id=?",
            (read_id,),
        )
    attribute_read_outcomes()
    assert row("SELECT run_id FROM recommendation_events WHERE event_key=?", (three_part_key,))["run_id"] is None
    assert row("SELECT COUNT(*) count FROM recommendation_outcomes WHERE read_id=?", (read_id,))["count"] == 0
    with connect() as con:
        assert load_decision_evidence(con, run_id)["outcomes"] == []

    with transaction() as con:
        con.execute(
            "UPDATE reads SET title='Candidate Alpha',author='Writer One' WHERE id=?",
            (read_id,),
        )
    attribute_read_outcomes()
    assert row("SELECT COUNT(*) count FROM recommendation_outcomes WHERE read_id=?", (read_id,))["count"] == 1
    with connect() as con:
        assert [int(item["candidate_id"]) for item in load_decision_evidence(con, run_id)["outcomes"]] == [cand_a]

    # Re-match Candidate B then move read_at before all exposures -> 3-part key is cleared too.
    with transaction() as con:
        con.execute(
            "UPDATE reads SET title='Candidate Beta',author='Writer Two' WHERE id=?",
            (read_id,),
        )
    attribute_read_outcomes()
    with transaction() as con:
        con.execute("UPDATE reads SET read_at='2020-01-02' WHERE id=?", (read_id,))
    attribute_read_outcomes()
    assert row("SELECT run_id FROM recommendation_events WHERE event_key=?", (three_part_key,))["run_id"] is None
    assert row("SELECT COUNT(*) count FROM recommendation_outcomes WHERE read_id=?", (read_id,))["count"] == 0
    with connect() as con:
        assert load_decision_evidence(con, run_id)["outcomes"] == []

    from afterword_engine.decision_evidence import purge_recommendation_evidence

    with transaction() as con:
        purged = purge_recommendation_evidence(con, read_ids=[read_id])
        assert purged["runs_removed"] == 1
        assert (
            con.execute(
                "SELECT COUNT(*) count FROM recommendation_evidence_events WHERE event_key IN (?,?)",
                (default_key, three_part_key),
            ).fetchone()["count"]
            == 0
        )
        assert (
            con.execute(
                "SELECT COUNT(*) count FROM recommendation_evidence_outcomes WHERE event_key IN (?,?)",
                (default_key, three_part_key),
            ).fetchone()["count"]
            == 0
        )


def test_undated_reads_and_unlabelled_duplicate_reads_preserve_outcomes_while_unmatched_reads_clean_up(database):
    recommendations, run_id = tracked_recommendations()
    candidate = recommendations[0]
    second_candidate = recommendations[1]
    _set_candidate_exposure_time(candidate["id"], run_id, "2025-05-01T10:00:00+00:00")
    _set_candidate_exposure_time(second_candidate["id"], run_id, "2025-05-01T10:00:00+00:00")

    with transaction() as con:
        read_id = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) VALUES(?,?,?,?,?)",
                (candidate["title"], candidate["author"], 5, "2025-05-05", "goodreads_csv"),
            ).lastrowid
        )
    assert attribute_read_outcomes()["outcomes_created"] == 1
    event_key = f"read:{read_id:08d}"
    event = row("SELECT id,run_id FROM recommendation_events WHERE event_key=?", (event_key,))
    assert event["run_id"] == run_id

    # Dropping read_at on a historical source for a still-matching book must NOT wipe earlier attributed outcomes.
    with transaction() as con:
        con.execute("UPDATE reads SET read_at=NULL WHERE id=?", (read_id,))
    attribute_read_outcomes()
    assert row("SELECT run_id FROM recommendation_events WHERE event_key=?", (event_key,))["run_id"] == run_id
    assert row("SELECT COUNT(*) count FROM recommendation_outcomes WHERE event_id=?", (event["id"],))["count"] == 1
    with connect() as con:
        assert len(load_decision_evidence(con, run_id)["outcomes"]) == 1

    # Recording a duplicate read without a label must preserve all existing outcomes regardless of label_kind.
    with transaction() as con:
        other_imp_id = int(
            con.execute(
                "SELECT id FROM recommendation_impressions WHERE run_id=? AND candidate_id=?",
                (run_id, second_candidate["id"]),
            ).fetchone()["id"]
        )
        con.execute(
            "INSERT INTO recommendation_outcomes(impression_id,event_id,label,label_kind,confidence,attributed_at) "
            "VALUES(?,?,1.0,'explicit_feedback',0.8,'2025-05-06T00:00:00+00:00')",
            (other_imp_id, event["id"]),
        )
        dup_result = record_event_in_connection(
            con,
            event_key=event_key,
            candidate_id=candidate["id"],
            event_type="read",
            value=5.0,
            source="read_import",
            metadata={"read_source": "goodreads_csv", "time_precision": "day"},
        )
        assert dup_result == {"id": event["id"], "duplicate": True, "outcome": "none"}
        assert (
            con.execute(
                "SELECT COUNT(*) count FROM recommendation_outcomes WHERE event_id=?",
                (event["id"],),
            ).fetchone()["count"]
            == 2
        )

    # Becoming unmatched in the catalog cleans up read-derived outcomes while preserving non-read label_kinds.
    with transaction() as con:
        con.execute(
            "UPDATE reads SET title='Unmatched Export Title',read_at='2025-05-05' WHERE id=?",
            (read_id,),
        )
    attribute_read_outcomes()
    assert row("SELECT run_id FROM recommendation_events WHERE event_key=?", (event_key,))["run_id"] is None
    remaining = [
        dict(r)
        for r in __import__("afterword_engine.database", fromlist=["rows"]).rows(
            "SELECT label_kind FROM recommendation_outcomes WHERE event_id=?",
            (event["id"],),
        )
    ]
    assert remaining == [{"label_kind": "explicit_feedback"}]
    assert row(
        "SELECT COUNT(*) count FROM recommendation_evidence_outcomes WHERE event_key=?",
        (event_key,),
    )["count"] == 1
    with connect() as con:
        assert load_decision_evidence(con, run_id)["outcomes"] == []

    # Re-matching to a second candidate mints a 3-part read:NNN:CAND key; dropping read_at preserves it,
    # and becoming unmatched cleans up the 3-part key while preserving non-read label_kinds and evidence history.
    three_part_key = f"read:{read_id:08d}:{second_candidate['id']}"
    with transaction() as con:
        con.execute(
            "UPDATE reads SET title=?,author=?,read_at='2025-05-07' WHERE id=?",
            (second_candidate["title"], second_candidate["author"], read_id),
        )
    assert attribute_read_outcomes()["outcomes_created"] == 1
    three_part_event = row(
        "SELECT id,run_id FROM recommendation_events WHERE event_key=?",
        (three_part_key,),
    )
    assert three_part_event["run_id"] == run_id

    with transaction() as con:
        con.execute("UPDATE reads SET read_at=NULL WHERE id=?", (read_id,))
    attribute_read_outcomes()
    assert row("SELECT run_id FROM recommendation_events WHERE event_key=?", (three_part_key,))["run_id"] == run_id
    assert row(
        "SELECT COUNT(*) count FROM recommendation_outcomes WHERE event_id=?",
        (three_part_event["id"],),
    )["count"] == 1

    with transaction() as con:
        first_imp_id = int(
            con.execute(
                "SELECT id FROM recommendation_impressions WHERE run_id=? AND candidate_id=?",
                (run_id, candidate["id"]),
            ).fetchone()["id"]
        )
        con.execute(
            "INSERT INTO recommendation_outcomes(impression_id,event_id,label,label_kind,confidence,attributed_at) "
            "VALUES(?,?,1.0,'explicit_feedback',0.8,'2025-05-08T00:00:00+00:00')",
            (first_imp_id, three_part_event["id"]),
        )
        con.execute(
            "UPDATE reads SET title='Unmatched Three-Part Export Title',author='Nobody',read_at='2025-05-07' WHERE id=?",
            (read_id,),
        )
    attribute_read_outcomes()
    assert row("SELECT run_id FROM recommendation_events WHERE event_key=?", (three_part_key,))["run_id"] is None
    remaining_three_part = [
        dict(r)
        for r in __import__("afterword_engine.database", fromlist=["rows"]).rows(
            "SELECT label_kind FROM recommendation_outcomes WHERE event_id=?",
            (three_part_event["id"],),
        )
    ]
    assert remaining_three_part == [{"label_kind": "explicit_feedback"}]
    assert row(
        "SELECT COUNT(*) count FROM recommendation_evidence_outcomes WHERE event_key=?",
        (three_part_key,),
    )["count"] == 1
    with connect() as con:
        assert load_decision_evidence(con, run_id)["outcomes"] == []


def test_retracted_explicit_outcomes_append_retraction_evidence_and_unmask_read_outcomes(database):
    from afterword_engine.evaluation import load_rows, signal_diagnostics

    recommendations, run_id = tracked_recommendations()
    first_cand = recommendations[0]
    second_cand = recommendations[1]
    _set_candidate_exposure_time(first_cand["id"], run_id, "2025-04-01T10:00:00+00:00")
    _set_candidate_exposure_time(second_cand["id"], run_id, "2025-04-01T10:00:00+00:00")

    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source) VALUES(?,?,?,?,?)",
            (first_cand["title"], first_cand["author"], None, "2025-04-05", "goodreads_csv"),
        )
    assert attribute_read_outcomes()["outcomes_created"] == 1

    with TestClient(app, headers=authenticated_headers()) as client:
        rejected = client.post(
            f"/api/recommendations/{first_cand['id']}/feedback",
            json={"action": "reject", "run_id": run_id},
        )
        assert rejected.status_code == 200
        run_rows = [item for item in load_rows(database) if item["run_id"] == run_id]
        by_cand = {item["candidate_id"]: item for item in run_rows}
        assert by_cand[first_cand["id"]]["label_kind"] == "completed_unrated"
        assert by_cand[first_cand["id"]]["label"] == 0.75
        assert {
            outcome["label_kind"]
            for outcome in by_cand[first_cand["id"]]["observed_outcomes"]
        } == {"completed_unrated", "explicit_feedback"}
        assert signal_diagnostics(run_rows)["shortlist_intent"]["negative_impressions"] == 1
        with connect() as con:
            assert [
                item["label_kind"]
                for item in load_decision_evidence(con, run_id)["outcomes"]
                if item["candidate_id"] == first_cand["id"]
            ] == ["completed_unrated", "explicit_feedback"]

        deferred = client.post(
            f"/api/recommendations/{first_cand['id']}/feedback",
            json={"action": "maybe_later", "defer_until": "2199-01-01", "run_id": run_id},
        )
        assert deferred.status_code == 200
        run_rows = [item for item in load_rows(database) if item["run_id"] == run_id]
        by_cand = {item["candidate_id"]: item for item in run_rows}
        assert by_cand[first_cand["id"]]["label_kind"] == "completed_unrated"
        assert by_cand[first_cand["id"]]["label"] == 0.75
        assert [
            outcome["label_kind"]
            for outcome in by_cand[first_cand["id"]]["observed_outcomes"]
        ] == ["completed_unrated"]
        assert signal_diagnostics(run_rows)["shortlist_intent"]["labeled_impressions"] == 0
        # Evidence outcomes stay append-only; replay hides retracted explicit feedback.
        assert row(
            "SELECT COUNT(*) count FROM recommendation_evidence_outcomes "
            "WHERE candidate_id=? AND label_kind='explicit_feedback'",
            (first_cand["id"],),
        )["count"] == 1
        with connect() as con:
            assert [
                item["label_kind"]
                for item in load_decision_evidence(con, run_id)["outcomes"]
                if item["candidate_id"] == first_cand["id"]
            ] == ["completed_unrated"]

        saved = client.post(
            f"/api/recommendations/{first_cand['id']}/feedback",
            json={"action": "save", "run_id": run_id},
        ).json()
        assert row(
            "SELECT COUNT(*) count FROM recommendation_evidence_outcomes "
            "WHERE candidate_id=? AND label_kind='explicit_feedback'",
            (first_cand["id"],),
        )["count"] == 2
        undone = client.post(
            f"/api/recommendations/{first_cand['id']}/undo",
            json={"decision_id": saved["decision_id"]},
        )
        assert undone.status_code == 200
        run_rows = [item for item in load_rows(database) if item["run_id"] == run_id]
        by_cand = {item["candidate_id"]: item for item in run_rows}
        assert [
            outcome["label_kind"]
            for outcome in by_cand[first_cand["id"]]["observed_outcomes"]
        ] == ["completed_unrated"]
        assert row(
            "SELECT COUNT(*) count FROM recommendation_evidence_outcomes "
            "WHERE candidate_id=? AND label_kind='explicit_feedback'",
            (first_cand["id"],),
        )["count"] == 2
        with connect() as con:
            assert [
                item["label_kind"]
                for item in load_decision_evidence(con, run_id)["outcomes"]
                if item["candidate_id"] == first_cand["id"]
            ] == ["completed_unrated"]

        saved_second = client.post(
            f"/api/recommendations/{second_cand['id']}/feedback",
            json={"action": "save", "run_id": run_id},
        )
        assert saved_second.status_code == 200
        by_cand = {item["candidate_id"]: item for item in load_rows(database) if item["run_id"] == run_id}
        assert by_cand[second_cand["id"]]["label_kind"] == "explicit_feedback"
        assert by_cand[second_cand["id"]]["label"] == 1.0

        restored = client.post(
            f"/api/recommendations/{second_cand['id']}/feedback",
            json={"action": "restore", "run_id": run_id},
        )
        assert restored.status_code == 200
        by_cand = {item["candidate_id"]: item for item in load_rows(database) if item["run_id"] == run_id}
        assert by_cand[second_cand["id"]]["label_kind"] is None
        assert by_cand[second_cand["id"]]["observed_outcomes"] == []
        assert row(
            "SELECT COUNT(*) count FROM recommendation_outcomes "
            "WHERE label_kind='explicit_feedback' AND event_id IN "
            "(SELECT id FROM recommendation_events WHERE candidate_id=?)",
            (second_cand["id"],),
        )["count"] == 0
        assert row(
            "SELECT COUNT(*) count FROM recommendation_evidence_outcomes "
            "WHERE candidate_id=? AND label_kind='explicit_feedback'",
            (second_cand["id"],),
        )["count"] == 1
        with connect() as con:
            assert [
                item
                for item in load_decision_evidence(con, run_id)["outcomes"]
                if item["candidate_id"] == second_cand["id"]
            ] == []

    with transaction() as con:
        assert (
            con.execute("SELECT used_bytes FROM recommendation_evidence_budget WHERE id=1").fetchone()["used_bytes"]
            == _expected_evidence_budget(con)
        )


def test_bulk_feedback_records_previous_status_and_links_matching_run_impressions(database):
    with transaction() as con:
        source_id = con.execute("SELECT id FROM sources WHERE is_default=1 LIMIT 1").fetchone()[0]
        first_id = con.execute(
            "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
            "VALUES('Bulk Run One','Author One',91,'recommended',?,'bulk run one')",
            (source_id,),
        ).lastrowid
        second_id = con.execute(
            "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
            "VALUES('Bulk Run Two','Author Two',89,'recommended',?,'bulk run two')",
            (source_id,),
        ).lastrowid

    run_one = create_recommendation_run([{"id": first_id, "score": 91}])
    run_two = create_recommendation_run([{"id": second_id, "score": 89}])
    assert run_two != run_one

    with TestClient(app, headers=authenticated_headers()) as client:
        saved = client.post(
            "/api/recommendations/bulk-feedback",
            json={"ids": [first_id, second_id], "action": "save", "run_id": run_one},
        )
        assert saved.status_code == 200
        assert saved.json()["updated"] == 2

        first_feedback = row(
            "SELECT id,previous_status FROM feedback WHERE candidate_id=? ORDER BY id DESC LIMIT 1",
            (first_id,),
        )
        second_feedback = row(
            "SELECT id,previous_status FROM feedback WHERE candidate_id=? ORDER BY id DESC LIMIT 1",
            (second_id,),
        )
        assert first_feedback["previous_status"] == "recommended"
        assert second_feedback["previous_status"] == "recommended"

        first_event = row("SELECT id,run_id FROM recommendation_events WHERE event_key=?", (f"feedback:{first_feedback['id']}",))
        second_event = row("SELECT id,run_id FROM recommendation_events WHERE event_key=?", (f"feedback:{second_feedback['id']}",))
        assert first_event["run_id"] == run_one
        assert second_event["run_id"] is None

        assert row("SELECT confidence FROM recommendation_outcomes WHERE event_id=?", (first_event["id"],))["confidence"] == 0.8
        assert row("SELECT confidence FROM recommendation_outcomes WHERE event_id=?", (second_event["id"],))["confidence"] == 0.5
        assert row(
            "SELECT confidence FROM recommendation_evidence_outcomes WHERE run_id=? AND candidate_id=?",
            (run_one, first_id),
        )["confidence"] == 0.8

        restored = client.post(
            "/api/recommendations/bulk-feedback",
            json={"ids": [first_id], "action": "restore", "run_id": run_one},
        )
        assert restored.status_code == 200
        assert row(
            "SELECT COUNT(*) count FROM recommendation_outcomes WHERE event_id=?",
            (first_event["id"],),
        )["count"] == 0
        assert row(
            "SELECT COUNT(*) count FROM recommendation_evidence_outcomes WHERE candidate_id=?",
            (first_id,),
        )["count"] == 1


@pytest.mark.parametrize(
    "source",
    [
        "goodreads_csv",
        "storygraph_csv",
        "bookwyrm_csv",
        "calibre_csv",
        "openlibrary_csv",
        "openreads_csv",
        "librarything_tsv",
    ],
)
@pytest.mark.parametrize("read_at", [None, "not-a-date"], ids=["missing-date", "invalid-date"])
def test_storygraph_undated_imports_do_not_use_import_time_as_completion_time(
    database, source, read_at
):
    recommendations, run_id = tracked_recommendations()
    candidate = recommendations[0]
    _set_candidate_exposure_time(candidate["id"], run_id, "2025-01-01T12:00:00+00:00")
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source,created_at) "
            "VALUES(?,?,?,?,?,?)",
            (
                candidate["title"],
                candidate["author"],
                4.5,
                read_at,
                source,
                "2099-01-02T12:00:00+00:00",
            ),
        )

    assert attribute_read_outcomes()["reads_attributed"] == 0
    assert row(
        "SELECT COUNT(*) count FROM recommendation_events "
        "WHERE event_type='read' AND candidate_id=?",
        (candidate["id"],),
    )["count"] == 0


def test_storygraph_csv_import_attributes_dated_fractional_rating_outcomes(database):
    from afterword_engine.ingestion import import_csv

    with transaction() as con:
        source_id = con.execute("SELECT id FROM sources WHERE is_default=1 LIMIT 1").fetchone()[0]
        con.execute(
            "INSERT INTO candidates(title,author,status,source_id,normalized_key) VALUES(?,?,'recommended',?,?)",
            ("StoryGraph Pick", "Primary Writer", source_id, "storygraph pick primary writer"),
        )
        candidate_id = con.execute(
            "SELECT id FROM candidates WHERE title='StoryGraph Pick'"
        ).fetchone()[0]
    recommendations, run_id = tracked_recommendations()
    assert candidate_id in {item["id"] for item in recommendations}

    payload = (
        "Title,Authors,Read Status,Last Date Read,Dates Read,Star Rating\n"
        '"StoryGraph Pick","Primary Writer, Coauthor",read,,2099/01/02-2099/01/10,4.25\n'
    ).encode("utf-8")
    assert import_csv(payload) == {"imported": 1, "source": "storygraph_csv"}

    event = row(
        "SELECT * FROM recommendation_events WHERE event_key LIKE 'read:%' AND candidate_id=?",
        (candidate_id,),
    )
    outcome = row("SELECT * FROM recommendation_outcomes WHERE event_id=?", (event["id"],))
    assert event["run_id"] == run_id
    assert event["value"] == 4.25
    assert event["occurred_at"] == "2099/01/10"
    assert outcome["label"] == 1.0
    assert outcome["label_kind"] == "rating_positive"


def test_authenticated_http_discovery_isolates_exploration_seed_per_session(
    database, monkeypatch
):
    monkeypatch.setattr(settings, "exploration_enabled", True)
    monkeypatch.setattr(settings, "exploration_epsilon", 1.0)
    monkeypatch.setattr(settings, "exploration_stable_top_k", 3)

    headers_a = authenticated_headers()
    headers_b = authenticated_headers()
    assert headers_a["x-bookward-session"] != headers_b["x-bookward-session"]

    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE is_default=1 LIMIT 1"
        ).fetchone()[0]
        con.execute("DELETE FROM candidates")
        for index in range(40):
            cid = con.execute(
                "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
                "VALUES(?,?,?,'recommended',?,?)",
                (
                    f"Session Pool {index + 1}",
                    f"Author {index + 1}",
                    round(100.0 - index, 2),
                    source_id,
                    f"session pool {index + 1}",
                ),
            ).lastrowid
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted' WHERE candidate_id=?",
                (cid,),
            )

    with TestClient(app) as client:
        token = client.post(
            "/api/settings/api-tokens",
            headers=headers_a,
            json={"name": "Session Isolation CLI"},
        ).json()["token"]
        v1_headers = {"Authorization": f"Bearer {token}"}

        ov_a = client.get(
            "/api/overview?recommendation_limit=24&decision_limit=24",
            headers=headers_a,
        )
        assert ov_a.status_code == 200
        run_a0 = ov_a.json()["recommendation_run_id"]
        ids_a0 = [
            item["id"]
            for item in ov_a.json()["recommendations"]
            if item["status"] == "recommended"
        ]
        assert run_a0

        ov_b = client.get(
            "/api/overview?recommendation_limit=24&decision_limit=24",
            headers=headers_b,
        )
        assert ov_b.status_code == 200
        run_b0 = ov_b.json()["recommendation_run_id"]
        ids_b0 = [
            item["id"]
            for item in ov_b.json()["recommendations"]
            if item["status"] == "recommended"
        ]
        assert run_b0
        assert run_b0 != run_a0

        # Session B acted more recently than Session A; an unseeded offset=24
        # request from Session A must reuse Session A's own seed (run_a0), not
        # Session B's more recent run_b0, and return a disjoint tail slice.
        page_a = client.get(
            "/api/recommendations?status=recommended&limit=8&offset=24",
            headers=headers_a,
        )
        assert page_a.status_code == 200
        run_a1 = page_a.headers["X-Bookward-Recommendation-Run"]
        ids_a1 = [item["id"] for item in page_a.json()]
        assert set(ids_a0).isdisjoint(ids_a1)

        page_b = client.get(
            "/api/recommendations?status=recommended&limit=8&offset=24",
            headers=headers_b,
        )
        assert page_b.status_code == 200
        run_b1 = page_b.headers["X-Bookward-Recommendation-Run"]
        ids_b1 = [item["id"] for item in page_b.json()]
        assert set(ids_b0).isdisjoint(ids_b1)

        # An API token caller gets its own api-token:* session_id rather than
        # inheriting either browser session's recent seed.
        v1_root = client.get(
            "/api/v1/recommendations?status=recommended&limit=24&offset=0",
            headers=v1_headers,
        )
        assert v1_root.status_code == 200
        run_v1_0 = v1_root.headers["X-Bookward-Recommendation-Run"]
        ids_v1_0 = [item["id"] for item in v1_root.json()]

        # When an API token explicitly passes seed_run_id for browser Session A's run,
        # exact-session ownership rejects cross-session seed reuse and keeps the
        # API token caller's own session_id and recent seed.
        v1_cross = client.get(
            f"/api/v1/recommendations?status=recommended&limit=8&offset=24&seed_run_id={run_a0}",
            headers=v1_headers,
        )
        assert v1_cross.status_code == 200
        run_v1_cross = v1_cross.headers["X-Bookward-Recommendation-Run"]

        # When the API token passes its own seed_run_id, exact-session reuse succeeds
        # and returns a disjoint continuation slice.
        v1_seeded = client.get(
            f"/api/v1/recommendations?status=recommended&limit=8&offset=24&seed_run_id={run_v1_0}",
            headers=v1_headers,
        )
        assert v1_seeded.status_code == 200
        ids_v1_1 = [item["id"] for item in v1_seeded.json()]
        assert set(ids_v1_0).isdisjoint(ids_v1_1)
        run_v1_seeded = v1_seeded.headers["X-Bookward-Recommendation-Run"]

    runs_by_id = {
        item["id"]: item
        for item in rows(
            "SELECT id, session_id, metadata FROM recommendation_runs WHERE id IN (?, ?, ?, ?, ?, ?, ?)",
            (run_a0, run_b0, run_a1, run_b1, run_v1_0, run_v1_cross, run_v1_seeded),
        )
    }
    assert runs_by_id[run_a0]["session_id"].startswith("sess:")
    assert runs_by_id[run_b0]["session_id"].startswith("sess:")
    assert runs_by_id[run_a0]["session_id"] != runs_by_id[run_b0]["session_id"]
    assert runs_by_id[run_a1]["session_id"] == runs_by_id[run_a0]["session_id"]
    assert runs_by_id[run_b1]["session_id"] == runs_by_id[run_b0]["session_id"]
    assert runs_by_id[run_v1_0]["session_id"].startswith("api-token:")
    assert runs_by_id[run_v1_cross]["session_id"] == runs_by_id[run_v1_0]["session_id"]
    assert runs_by_id[run_v1_seeded]["session_id"] == runs_by_id[run_v1_0]["session_id"]

    meta_a1 = json.loads(runs_by_id[run_a1]["metadata"])
    meta_b1 = json.loads(runs_by_id[run_b1]["metadata"])
    meta_v1_0 = json.loads(runs_by_id[run_v1_0]["metadata"])
    meta_v1_cross = json.loads(runs_by_id[run_v1_cross]["metadata"])
    meta_v1_seeded = json.loads(runs_by_id[run_v1_seeded]["metadata"])
    assert meta_a1["exploration_seed"] == run_a0
    assert meta_b1["exploration_seed"] == run_b0
    assert meta_v1_0["exploration_seed"] == run_v1_0
    assert meta_v1_cross["exploration_seed"] == run_v1_cross
    assert meta_v1_cross["exploration_seed"] != run_a0
    assert meta_v1_seeded["exploration_seed"] == run_v1_0


def test_mixed_pages_exclude_new_and_non_discovery_items_from_impressions_exposures_and_run_ids(
    database,
):
    from afterword_engine.decision_evidence import archive_served_exposures
    from afterword_engine.main import _slice_discovery_pool

    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE is_default=1 LIMIT 1"
        ).fetchone()[0]
        con.execute("DELETE FROM candidates")
        specs = [
            ("Saved Top", "saved", 99.0),
            ("New Unscored", "new", 97.0),
            ("Recommended A", "recommended", 95.0),
            ("Imported Mid", "imported", 93.0),
            ("Recommended B", "recommended", 91.0),
            ("Saved Tail", "saved", 89.0),
        ]
        ids_by_title: dict[str, int] = {}
        for index, (title, status_val, score) in enumerate(specs, start=1):
            cid = con.execute(
                "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
                "VALUES(?,?,?,?,?,?)",
                (title, f"Author {index}", score, status_val, source_id, f"mix-{index}"),
            ).lastrowid
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted' WHERE candidate_id=?",
                (cid,),
            )
            ids_by_title[title] = int(cid)

    # Direct slice helper check when non-recommended rows precede recommended rows:
    recs_mid, disc_mid, has_more_mid, exposure_offset_mid, cap_mid = (
        _slice_discovery_pool(
            recommended=[
                {"id": 3, "status": "recommended"},
                {"id": 5, "status": "recommended"},
            ],
            non_recommended=[
                {"id": 1, "status": "saved"},
                {"id": 2, "status": "new"},
                {"id": 4, "status": "imported"},
            ],
            status="all",
            limit=2,
            offset=1,
            recommended_limit=None,
        )
    )
    assert [item["id"] for item in recs_mid] == [5, 1]
    assert [item["id"] for item in disc_mid] == [5]
    assert exposure_offset_mid == 1
    assert has_more_mid is True
    assert cap_mid == 2

    headers = authenticated_headers()
    with TestClient(app, headers=headers) as client:
        # Pool order for status=all: [Recommended A, Recommended B, Saved Top, New Unscored, Imported Mid, Saved Tail]
        # Page 1 (limit=1, offset=0): [Recommended A] -> rank 1
        p1 = client.get("/api/recommendations?status=all&limit=1&offset=0")
        assert p1.status_code == 200
        assert p1.headers.get("X-Bookward-Has-More") == "true"
        run_1 = p1.headers["X-Bookward-Recommendation-Run"]
        p1_items = p1.json()
        assert [item["status"] for item in p1_items] == ["recommended"]
        assert [item["recommendation_run_id"] for item in p1_items] == [run_1]

        # Page 2 (limit=3, offset=1): mixed page [Recommended B, Saved Top, New Unscored] -> 1 eligible exposure at rank 2!
        p2 = client.get(
            f"/api/recommendations?status=all&limit=3&offset=1&seed_run_id={run_1}"
        )
        assert p2.status_code == 200
        assert p2.headers.get("X-Bookward-Has-More") == "true"
        run_2 = p2.headers["X-Bookward-Recommendation-Run"]
        p2_items = p2.json()
        assert [item["status"] for item in p2_items] == ["recommended", "saved", "new"]
        assert [item["recommendation_run_id"] for item in p2_items] == [run_2, "", ""]

        # Page 3 (limit=2, offset=4): [Imported Mid, Saved Tail] -> zero eligible exposures, terminal exact limit=2!
        runs_before_tail = row("SELECT COUNT(*) count FROM recommendation_runs")["count"]
        p3 = client.get(
            f"/api/recommendations?status=all&limit=2&offset=4&seed_run_id={run_1}"
        )
        assert p3.status_code == 200
        assert p3.headers.get("X-Bookward-Has-More") == "false"
        assert "X-Bookward-Recommendation-Run" not in p3.headers
        p3_items = p3.json()
        assert [item["status"] for item in p3_items] == ["imported", "saved"]
        assert [item["recommendation_run_id"] for item in p3_items] == ["", ""]
        assert (
            row("SELECT COUNT(*) count FROM recommendation_runs")["count"]
            == runs_before_tail
        )

    p1_imps = rows(
        "SELECT candidate_id, rank FROM recommendation_impressions WHERE run_id=?",
        (run_1,),
    )
    p2_imps = rows(
        "SELECT candidate_id, rank FROM recommendation_impressions WHERE run_id=?",
        (run_2,),
    )
    assert [(r["candidate_id"], r["rank"]) for r in p1_imps] == [
        (ids_by_title["Recommended A"], 1)
    ]
    assert [(r["candidate_id"], r["rank"]) for r in p2_imps] == [
        (ids_by_title["Recommended B"], 2)
    ]

    p1_exps = rows(
        "SELECT candidate_id, rank FROM recommendation_evidence_exposures WHERE run_id=?",
        (run_1,),
    )
    p2_exps = rows(
        "SELECT candidate_id, rank FROM recommendation_evidence_exposures WHERE run_id=?",
        (run_2,),
    )
    assert [(r["candidate_id"], r["rank"]) for r in p1_exps] == [
        (ids_by_title["Recommended A"], 1)
    ]
    assert [(r["candidate_id"], r["rank"]) for r in p2_exps] == [
        (ids_by_title["Recommended B"], 2)
    ]

    for bad_status in ("new", "saved", "imported", "rejected", "maybe_later", "read", None):
        with pytest.raises(
            ValueError,
            match="may not log shortlist, imported, or archived items",
        ):
            create_recommendation_run(
                [{"id": ids_by_title["Recommended A"], "status": bad_status}],
                status="recommended",
            )
    with transaction() as con:
        con.execute(
            "INSERT INTO recommendation_runs(id,created_at,policy,policy_version,candidate_count,metadata,session_id) "
            "VALUES('run-filter-test','2026-04-01T00:00:00+00:00','rating-neighborhood','v1',1,?,?)",
            (json.dumps({"status": "recommended", "offset": 0}), "sess:filter"),
        )
        archive_served_exposures(
            con,
            run_id="run-filter-test",
            presented_at="2026-04-01T00:00:00+00:00",
            recommendations=[
                {"id": ids_by_title["Saved Top"], "status": "saved"},
                {"id": ids_by_title["New Unscored"], "status": "new"},
                {"id": ids_by_title["Recommended A"], "status": "recommended"},
            ],
            offset=0,
        )
    filtered_exps = rows(
        "SELECT candidate_id, rank FROM recommendation_evidence_exposures WHERE run_id='run-filter-test'"
    )
    assert [(r["candidate_id"], r["rank"]) for r in filtered_exps] == [
        (ids_by_title["Recommended A"], 1)
    ]


def test_legacy_saved_only_and_mixed_new_impressions_never_receive_attribution_or_evaluation(
    database,
):
    from afterword_engine.evaluation import load_rows
    from afterword_engine.learning import sync_read_rating_in_connection

    slate, valid_run_id = tracked_recommendations(status="recommended", limit=2, offset=0)
    disc_cand_id = int(slate[0]["id"])
    legacy_cand_id = int(slate[1]["id"])
    valid_imp_id = int(
        row(
            "SELECT id FROM recommendation_impressions WHERE run_id=? AND candidate_id=?",
            (valid_run_id, legacy_cand_id),
        )["id"]
    )

    with transaction() as con:
        con.execute(
            "INSERT INTO recommendation_runs(id,created_at,policy,policy_version,candidate_count,metadata,session_id) "
            "VALUES('legacy-mixed-new','2099-01-01T00:00:00+00:00','rating-neighborhood','v1',2,?,?)",
            (json.dumps({"status": "all"}), "sess:legacy"),
        )
        legacy_imp_id = int(
            con.execute(
                "INSERT INTO recommendation_impressions(run_id,candidate_id,rank,score,propensity,presented_at) "
                "VALUES('legacy-mixed-new',?,1,95.0,1.0,'2099-01-01T00:00:00+00:00')",
                (legacy_cand_id,),
            ).lastrowid
        )
        con.execute(
            "INSERT INTO recommendation_evidence_exposures("
            "run_id,candidate_id,identity_hash,rank,score,propensity,presented_at,"
            "candidate_snapshot_json,snapshot_status) VALUES('legacy-mixed-new',?,'hash-legacy',1,95.0,1.0,'2099-01-01T00:00:00+00:00',?,'complete')",
            (
                legacy_cand_id,
                json.dumps({"id": legacy_cand_id, "status": "new"}),
            ),
        )
        # Visible event against a non-discovery impression records the event without
        # mutating visible_at on the non-discovery impression.
        record_event_in_connection(
            con,
            event_key="visible:legacy-mixed-new",
            candidate_id=legacy_cand_id,
            event_type="visible",
            source="ui",
            run_id="legacy-mixed-new",
        )
        visible_at = con.execute(
            "SELECT visible_at FROM recommendation_impressions WHERE id=?",
            (legacy_imp_id,),
        ).fetchone()["visible_at"]
        assert visible_at is None

        # Unscoped feedback falls back to valid_run_id rather than newer legacy-mixed-new.
        matched = _find_latest_impression(con, legacy_cand_id)
        assert matched is not None
        assert matched["run_id"] == valid_run_id

        # Read outcome attribution ignores legacy-mixed-new and attributes to valid_run_id.
        read_id = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source,created_at) "
                "SELECT title, author, 5.0, '2099-02-01', 'manual_read', '2099-02-01T00:00:00+00:00' "
                "FROM candidates WHERE id=?",
                (legacy_cand_id,),
            ).lastrowid
        )

    attributed = attribute_read_outcomes()
    assert attributed["outcomes_created"] >= 1
    assert (
        row(
            "SELECT COUNT(*) count FROM recommendation_outcomes WHERE impression_id=?",
            (legacy_imp_id,),
        )["count"]
        == 0
    )
    valid_outcome = row(
        "SELECT * FROM recommendation_outcomes WHERE impression_id=? AND read_id=?",
        (valid_imp_id, read_id),
    )
    assert valid_outcome is not None
    assert valid_outcome["label"] == pytest.approx(1.0)

    with transaction() as con:
        con.execute("UPDATE reads SET rating=2.0 WHERE id=?", (read_id,))
        updated_read = dict(
            con.execute("SELECT * FROM reads WHERE id=?", (read_id,)).fetchone()
        )
        sync_read_rating_in_connection(con, updated_read)

    assert (
        row(
            "SELECT COUNT(*) count FROM recommendation_outcomes WHERE impression_id=?",
            (legacy_imp_id,),
        )["count"]
        == 0
    )
    assert row(
        "SELECT label FROM recommendation_outcomes WHERE impression_id=? AND read_id=?",
        (valid_imp_id, read_id),
    )["label"] == pytest.approx(0.0)

    eval_rows = load_rows(Path(settings.db))
    assert all(r["run_id"] != "legacy-mixed-new" for r in eval_rows)
    assert any(
        r["run_id"] == valid_run_id and r["candidate_id"] == disc_cand_id
        for r in eval_rows
    )


def test_discovery_seed_reuse_requires_caller_profile_and_exact_session(
    database, monkeypatch
):
    from afterword_engine import profiles

    monkeypatch.setattr(settings, "exploration_enabled", True)
    monkeypatch.setattr(settings, "exploration_epsilon", 1.0)
    monkeypatch.setattr(settings, "exploration_stable_top_k", 3)

    # Two distinct sessions for the SAME legacy profile:
    headers_p1_s1 = authenticated_headers()
    headers_p1_s2 = authenticated_headers()
    assert headers_p1_s1["x-bookward-session"] != headers_p1_s2["x-bookward-session"]

    # Separate account + profile + session:
    second_account = profiles.create_account(
        "seed-profile-two", "test-password-with-sufficient-length", role="user"
    )
    profiles.update_password(
        second_account["id"], "test-password-with-sufficient-length"
    )
    second_profile_id = str(second_account["profile_id"])
    second_session, _ = profiles.create_session(second_account["id"])
    headers_p2_s1 = {"x-bookward-session": second_session}

    with TestClient(app) as client:
        # Ensure second profile DB is initialized before seeding candidates.
        assert client.get("/api/settings", headers=headers_p2_s1).status_code == 200

        for pid in ("legacy", second_profile_id):
            with profile_scope(pid):
                initialize()
                with transaction() as con:
                    source_id = con.execute(
                        "SELECT id FROM sources WHERE is_default=1 LIMIT 1"
                    ).fetchone()[0]
                    con.execute("DELETE FROM candidates")
                    for idx in range(20):
                        cid = con.execute(
                            "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
                            "VALUES(?,?,?,'recommended',?,?)",
                            (
                                f"Seed Book {idx + 1}",
                                f"Author {idx + 1}",
                                round(95.0 - idx * 0.1, 2),
                                source_id,
                                f"seed-book-{idx + 1}",
                            ),
                        ).lastrowid
                        con.execute(
                            "UPDATE candidate_quality SET quality_status='accepted' WHERE candidate_id=?",
                            (cid,),
                        )

        r0 = client.get(
            "/api/recommendations?status=recommended&limit=8&offset=0",
            headers=headers_p1_s1,
        )
        assert r0.status_code == 200
        seed_p1_s1 = r0.headers["X-Bookward-Recommendation-Run"]
        ids_r0 = [item["id"] for item in r0.json()]

        # 1. Exact same profile + session reuses explicit seed_run_id.
        same_ok = client.get(
            f"/api/recommendations?status=recommended&limit=8&offset=8&seed_run_id={seed_p1_s1}",
            headers=headers_p1_s1,
        )
        assert same_ok.status_code == 200
        run_same_ok = same_ok.headers["X-Bookward-Recommendation-Run"]
        assert set(ids_r0).isdisjoint(item["id"] for item in same_ok.json())

        # 2. Same profile, DIFFERENT browser session rejects explicit seed_run_id.
        diff_sess = client.get(
            f"/api/recommendations?status=recommended&limit=8&offset=8&seed_run_id={seed_p1_s1}",
            headers=headers_p1_s2,
        )
        assert diff_sess.status_code == 200
        run_diff_sess = diff_sess.headers["X-Bookward-Recommendation-Run"]

        # 3. Different profile rejects explicit seed_run_id.
        diff_prof = client.get(
            f"/api/recommendations?status=recommended&limit=8&offset=8&seed_run_id={seed_p1_s1}",
            headers=headers_p2_s1,
        )
        assert diff_prof.status_code == 200
        run_diff_prof = diff_prof.headers["X-Bookward-Recommendation-Run"]

    with profile_scope("legacy"):
        meta_same = json.loads(
            row("SELECT metadata FROM recommendation_runs WHERE id=?", (run_same_ok,))[
                "metadata"
            ]
        )
        meta_diff_sess = json.loads(
            row(
                "SELECT metadata FROM recommendation_runs WHERE id=?",
                (run_diff_sess,),
            )["metadata"]
        )
        assert meta_same["exploration_seed"] == seed_p1_s1
        assert meta_same["profile_id"] == "legacy"
        assert meta_diff_sess["exploration_seed"] == run_diff_sess
        assert meta_diff_sess["exploration_seed"] != seed_p1_s1

        # 4a. Sessionless direct Python call inside profile_scope never reuses explicit or recent seeds.
        sessless_items, sessless_run, _ = tracked_recommendations_page(
            status="recommended", limit=8, offset=8, seed_run_id=seed_p1_s1
        )
        assert len(sessless_items) == 8
        meta_sessless = json.loads(
            row("SELECT metadata FROM recommendation_runs WHERE id=?", (sessless_run,))[
                "metadata"
            ]
        )
        assert meta_sessless["exploration_seed"] == sessless_run
        assert meta_sessless["exploration_seed"] != seed_p1_s1
        assert meta_sessless["profile_id"] == "legacy"

    # 4b. Unauthenticated / unscoped direct Python call also never reuses seeds and records empty profile_id.
    unauth_items, unauth_run, _ = tracked_recommendations_page(
        status="recommended", limit=8, offset=8, seed_run_id=seed_p1_s1
    )
    assert len(unauth_items) == 8
    meta_unauth = json.loads(
        row("SELECT metadata FROM recommendation_runs WHERE id=?", (unauth_run,))[
            "metadata"
        ]
    )
    assert meta_unauth["exploration_seed"] == unauth_run
    assert meta_unauth["exploration_seed"] != seed_p1_s1
    assert "profile_id" not in meta_unauth

    with profile_scope(second_profile_id):
        meta_diff_prof = json.loads(
            row(
                "SELECT metadata FROM recommendation_runs WHERE id=?",
                (run_diff_prof,),
            )["metadata"]
        )
        assert meta_diff_prof["exploration_seed"] == run_diff_prof
        assert meta_diff_prof["exploration_seed"] != seed_p1_s1
        assert meta_diff_prof["profile_id"] == second_profile_id


def test_reconciled_ssr_continuation_mixed_empty_and_exact_limit_terminal_pages(
    database, monkeypatch
):
    monkeypatch.setattr(settings, "exploration_enabled", True)
    monkeypatch.setattr(settings, "exploration_epsilon", 1.0)
    monkeypatch.setattr(settings, "exploration_stable_top_k", 4)
    headers = authenticated_headers()

    with TestClient(app, headers=headers) as client:
        with transaction() as con:
            source_id = con.execute(
                "SELECT id FROM sources WHERE is_default=1 LIMIT 1"
            ).fetchone()[0]
            con.execute("DELETE FROM feedback")
            con.execute("DELETE FROM candidates")
            # 32 recommended books (24 initial SSR + 8 exact-limit terminal continuation page),
            # plus 2 saved, 1 new, and 24 decisions (exact-limit terminal decision page).
            for idx in range(32):
                cid = con.execute(
                    "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
                    "VALUES(?,?,?,'recommended',?,?)",
                    (
                        f"Discover Exact {idx + 1}",
                        f"Author {idx + 1}",
                        round(98.0 - idx * 0.2, 2),
                        source_id,
                        f"discover-exact-{idx + 1}",
                    ),
                ).lastrowid
                con.execute(
                    "UPDATE candidate_quality SET quality_status='accepted' WHERE candidate_id=?",
                    (cid,),
                )
            for idx in range(2):
                cid = con.execute(
                    "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
                    "VALUES(?,?,?,'saved',?,?)",
                    (
                        f"Shortlist Book {idx + 1}",
                        f"Saved Author {idx + 1}",
                        99.5 - idx * 0.1,
                        source_id,
                        f"saved-book-{idx + 1}",
                    ),
                ).lastrowid
                con.execute(
                    "UPDATE candidate_quality SET quality_status='accepted' WHERE candidate_id=?",
                    (cid,),
                )
            new_cid = con.execute(
                "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
                "VALUES('Unscored New','New Author',99.9,'new',?,'new-book-1')",
                (source_id,),
            ).lastrowid
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted' WHERE candidate_id=?",
                (new_cid,),
            )
            for idx in range(24):
                dec_status = "rejected" if idx % 2 == 0 else "maybe_later"
                dec_action = "reject" if dec_status == "rejected" else "maybe_later"
                cid = con.execute(
                    "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
                    "VALUES(?,?,?,?,?,?)",
                    (
                        f"Decision Exact {idx + 1}",
                        f"Decision Author {idx + 1}",
                        round(70.0 - idx * 0.1, 2),
                        dec_status,
                        source_id,
                        f"decision-exact-{idx + 1}",
                    ),
                ).lastrowid
                con.execute(
                    "UPDATE candidate_quality SET quality_status='accepted' WHERE candidate_id=?",
                    (cid,),
                )
                con.execute(
                    "INSERT INTO feedback(candidate_id, action) VALUES(?, ?)",
                    (cid, dec_action),
                )

        # 1. Initial SSR via /api/overview: 24 recommended + 2 saved, decisions=24 exact terminal!
        ov = client.get("/api/overview?recommendation_limit=24&decision_limit=24")
        assert ov.status_code == 200
        ov_json = ov.json()
        ssr_run_id = ov_json["recommendation_run_id"]
        assert ssr_run_id
        assert ov_json["recommendations_has_more"] is True
        assert ov_json["decisions_has_more"] is False
        assert len(ov_json["decisions"]) == 24
        assert all(item["recommendation_run_id"] == "" for item in ov_json["decisions"])

        ssr_recommended = [
            item
            for item in ov_json["recommendations"]
            if item["status"] == "recommended"
        ]
        ssr_non_recommended = [
            item
            for item in ov_json["recommendations"]
            if item["status"] != "recommended"
        ]
        assert len(ssr_recommended) == 24
        assert len(ssr_non_recommended) == 3
        assert all(
            item["recommendation_run_id"] == ssr_run_id for item in ssr_recommended
        )
        assert all(
            item["recommendation_run_id"] == "" for item in ssr_non_recommended
        )

        # 2. Client continuation carrying caller-scoped seed_run_id:
        #    offset=24, limit=8 on a 32-book pool -> terminal page that EXACTLY fills limit=8!
        cont = client.get(
            f"/api/recommendations?status=recommended&limit=8&offset=24&seed_run_id={ssr_run_id}"
        )
        assert cont.status_code == 200
        assert cont.headers.get("X-Bookward-Has-More") == "false"
        cont_run_id = cont.headers["X-Bookward-Recommendation-Run"]
        cont_items = cont.json()
        assert len(cont_items) == 8
        assert all(
            item["recommendation_run_id"] == cont_run_id for item in cont_items
        )
        combined_ids = [item["id"] for item in ssr_recommended] + [
            item["id"] for item in cont_items
        ]
        assert len(combined_ids) == 32
        assert len(set(combined_ids)) == 32

        # 3. Past-the-end page without eligible exposures: zero runs created, no run header.
        runs_before_empty = row("SELECT COUNT(*) count FROM recommendation_runs")[
            "count"
        ]
        empty_tail = client.get(
            f"/api/recommendations?status=recommended&limit=8&offset=32&seed_run_id={ssr_run_id}"
        )
        assert empty_tail.status_code == 200
        assert empty_tail.headers.get("X-Bookward-Has-More") == "false"
        assert "X-Bookward-Recommendation-Run" not in empty_tail.headers
        assert empty_tail.json() == []

        # 4. Non-personalized terminal page that EXACTLY fills limit=24:
        decisions_page = client.get(
            "/api/recommendations?status=decisions&limit=24&offset=0"
        )
        assert decisions_page.status_code == 200
        assert decisions_page.headers.get("X-Bookward-Has-More") == "false"
        assert "X-Bookward-Recommendation-Run" not in decisions_page.headers
        assert len(decisions_page.json()) == 24
        assert all(
            item["recommendation_run_id"] == "" for item in decisions_page.json()
        )

        # 5. Non-Discover SSR overview (track_impressions=false) creates zero runs:
        shortlist_ov = client.get(
            "/api/overview?recommendation_limit=24&decision_limit=24&track_impressions=false"
        )
        assert shortlist_ov.status_code == 200
        assert shortlist_ov.json()["recommendation_run_id"] == ""
        assert all(
            item["recommendation_run_id"] == ""
            for item in shortlist_ov.json()["recommendations"]
        )
        assert (
            row("SELECT COUNT(*) count FROM recommendation_runs")["count"]
            == runs_before_empty
        )

    ssr_meta = json.loads(
        row("SELECT metadata FROM recommendation_runs WHERE id=?", (ssr_run_id,))[
            "metadata"
        ]
    )
    cont_meta = json.loads(
        row("SELECT metadata FROM recommendation_runs WHERE id=?", (cont_run_id,))[
            "metadata"
        ]
    )
    assert ssr_meta["exploration_seed"] == ssr_run_id
    assert cont_meta["exploration_seed"] == ssr_run_id
    assert ssr_meta["profile_id"] == cont_meta["profile_id"] == "legacy"
    ssr_imp_ranks = [
        r["rank"]
        for r in rows(
            "SELECT rank FROM recommendation_impressions WHERE run_id=? ORDER BY rank",
            (ssr_run_id,),
        )
    ]
    ssr_exp_ranks = [
        r["rank"]
        for r in rows(
            "SELECT rank FROM recommendation_evidence_exposures WHERE run_id=? ORDER BY rank",
            (ssr_run_id,),
        )
    ]
    cont_ranks = [
        r["rank"]
        for r in rows(
            "SELECT rank FROM recommendation_impressions WHERE run_id=? ORDER BY rank",
            (cont_run_id,),
        )
    ]
    cont_exp_ranks = [
        r["rank"]
        for r in rows(
            "SELECT rank FROM recommendation_evidence_exposures WHERE run_id=? ORDER BY rank",
            (cont_run_id,),
        )
    ]
    assert ssr_imp_ranks == list(range(1, 25))
    assert ssr_exp_ranks == list(range(1, 25))
    assert cont_ranks == list(range(25, 33))
    assert cont_exp_ranks == list(range(25, 33))


def test_latest_preceding_impression_uses_composite_expression_index_and_bounds_300k_rows(
    database, monkeypatch
):
    import tracemalloc
    from contextlib import contextmanager
    import afterword_engine.learning as learning_mod
    from afterword_engine.database import (
        connect,
    )

    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE is_default=1 LIMIT 1"
        ).fetchone()[0]
        con.execute("DELETE FROM reads")
        primary_id = con.execute(
            "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
            "VALUES('Scale Target','Scale Author',94,'recommended',?,'scale-target-primary')",
            (source_id,),
        ).lastrowid
        secondary_id = con.execute(
            "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
            "VALUES('Scale Target: Deluxe Edition','Scale Author',95,'recommended',?,'scale-target-deluxe')",
            (source_id,),
        ).lastrowid

        captured_preceding_sql: list[str] = []
        captured_latest_sql: list[str] = []
        con.set_trace_callback(captured_preceding_sql.append)
        try:
            learning_mod._latest_preceding_impression_before_cutoff(
                con, primary_id, 1_800_000_000_000_000
            )
        finally:
            con.set_trace_callback(None)
        con.set_trace_callback(captured_latest_sql.append)
        try:
            learning_mod._find_latest_impression(con, primary_id)
        finally:
            con.set_trace_callback(None)

        plan_preceding = [
            " ".join(str(part) for part in item)
            for item in con.execute(
                f"EXPLAIN QUERY PLAN {captured_preceding_sql[0]}"
            ).fetchall()
        ]
        plan_latest = [
            " ".join(str(part) for part in item)
            for item in con.execute(
                f"EXPLAIN QUERY PLAN {captured_latest_sql[0]}"
            ).fetchall()
        ]
        search_preceding = [
            line for line in plan_preceding if "recommendation_impressions" in line
        ]
        assert len(search_preceding) == 2
        assert all(
            "SEARCH recommendation_impressions USING INDEX idx_recommendation_impressions_effective_time"
            in line
            for line in search_preceding
        )
        assert not any("TEMP B-TREE" in line for line in plan_preceding)
        assert any(
            "SEARCH recommendation_impressions USING INDEX idx_recommendation_impressions_effective_time"
            in line
            for line in plan_latest
        )
        assert not any("TEMP B-TREE" in line for line in plan_latest)

        # Populate 300,000 recommendation_impressions rows across runs before, on,
        # and after the read date using bulk SQLite CTEs so setup stays fast.
        con.execute(
            """
            WITH RECURSIVE seq(n) AS (
                SELECT 1
                UNION ALL
                SELECT n + 1 FROM seq WHERE n < 300000
            )
            INSERT INTO recommendation_runs(
                id,
                policy,
                policy_version,
                candidate_count,
                created_at
            )
            SELECT
                printf('bulk-run-%06d', n),
                'ranked_diverse_slate',
                '1',
                2,
                '2025-01-01T00:00:00Z'
            FROM seq
            """
        )
        con.execute(
            """
            WITH RECURSIVE seq(n) AS (
                SELECT 1
                UNION ALL
                SELECT n + 1 FROM seq WHERE n < 300000
            )
            INSERT INTO recommendation_impressions(
                run_id,
                candidate_id,
                rank,
                score,
                propensity,
                presented_at,
                visible_at
            )
            SELECT
                printf('bulk-run-%06d', n),
                CASE WHEN n % 2 = 1 THEN ?1 ELSE ?2 END,
                1,
                90.0,
                1.0,
                CASE
                    WHEN n <= 200000 THEN strftime('%Y-%m-%dT%H:%M:%SZ', 1735689600 + n, 'unixepoch')
                    WHEN n <= 250000 THEN '2026-03-15T12:00:00+00:00'
                    ELSE strftime('%Y-%m-%d %H:%M:%S', 1775001600 + (n - 250000), 'unixepoch')
                END,
                CASE
                    WHEN n = 199999 THEN '2026-03-14T23:59:59.750000+00:00'
                    WHEN n = 200000 THEN '2026-03-14T23:59:59.500000Z'
                    ELSE NULL
                END
            FROM seq
            """,
            (primary_id, secondary_id),
        )

        total_impressions = con.execute(
            "SELECT COUNT(*) FROM recommendation_impressions"
        ).fetchone()[0]
        assert total_impressions >= 300_000

        read_id = con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source) VALUES(?,?,?,?,?)",
            ("Scale Target", "Scale Author", 5.0, "2026-03-15", "goodreads_csv"),
        ).lastrowid

    sql_statements: list[str] = []
    real_transaction = learning_mod.transaction

    @contextmanager
    def traced_transaction():
        with real_transaction() as con:
            con.set_trace_callback(sql_statements.append)
            try:
                yield con
            finally:
                con.set_trace_callback(None)

    monkeypatch.setattr(learning_mod, "transaction", traced_transaction)

    tracemalloc.start()
    try:
        summary = attribute_read_outcomes()
        _, peak_bytes = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    assert summary["reads_attributed"] == 1
    assert summary["outcomes_created"] == 1
    # Peak memory during attribution stays well below the 135.72 MiB baseline from buffering 300k rows.
    assert peak_bytes < 10 * 1024 * 1024

    batch_queries = [
        stmt
        for stmt in sql_statements
        if "FROM recommendation_impressions WHERE candidate_id IN" in stmt
    ]
    limit_queries = [
        stmt
        for stmt in sql_statements
        if "FROM recommendation_impressions WHERE candidate_id=" in stmt
    ]
    assert batch_queries == []
    assert len(limit_queries) == 2
    assert all("LIMIT 1" in stmt for stmt in limit_queries)

    with connect() as con:
        event = con.execute(
            "SELECT id,run_id,candidate_id,value FROM recommendation_events WHERE event_key=?",
            (f"read:{read_id:08d}",),
        ).fetchone()
    assert (event["run_id"], event["candidate_id"], event["value"]) == (
        "bulk-run-199999",
        primary_id,
        5.0,
    )


def test_indexed_impression_lookup_preserves_day_strictness_microseconds_offsets_and_stale_clearing(
    database,
):
    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE is_default=1 LIMIT 1"
        ).fetchone()[0]
        con.execute("DELETE FROM reads")
        cand_a = con.execute(
            "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
            "VALUES('Chrono Novel: Collector Edition','Chrono Author',88,'recommended',?,'chrono-a')",
            (source_id,),
        ).lastrowid
        cand_b = con.execute(
            "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
            "VALUES('Chrono Novel: Annotated Edition','Chrono Author',88,'recommended',?,'chrono-b')",
            (source_id,),
        ).lastrowid
        micro_cand = con.execute(
            "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
            "VALUES('Microsecond Book','Chrono Author',91,'recommended',?,'micro-book')",
            (source_id,),
        ).lastrowid

    # +02:00 at 01:30 local on 2026-03-10 is 2026-03-09T23:30:00Z (strictly before 2026-03-10 UTC),
    # whereas 2026-03-10T02:00:00+02:00 is 2026-03-10T00:00:00Z (same day, strictly excluded).
    run_prev_utc = create_recommendation_run([{"id": cand_a, "score": 88}])
    _set_candidate_exposure_time(cand_a, run_prev_utc, "2026-03-10T01:30:00+02:00")
    run_visible_later = create_recommendation_run([{"id": cand_b, "score": 88}])
    with transaction() as con:
        con.execute(
            "UPDATE recommendation_impressions SET presented_at=?, visible_at=? "
            "WHERE run_id=? AND candidate_id=?",
            (
                "2026-03-09 20:00:00",
                "2026-03-09T23:45:00Z",
                run_visible_later,
                cand_b,
            ),
        )
    run_same_day = create_recommendation_run([{"id": cand_a, "score": 88}])
    _set_candidate_exposure_time(cand_a, run_same_day, "2026-03-10T02:00:00+02:00")

    # Microsecond precision: .123455 precedes .123456 while .123456 does not.
    run_micro_before = create_recommendation_run([{"id": micro_cand, "score": 91}])
    _set_candidate_exposure_time(
        micro_cand, run_micro_before, "2026-03-10T12:00:00.123455+00:00"
    )
    run_micro_equal = create_recommendation_run([{"id": micro_cand, "score": 91}])
    _set_candidate_exposure_time(
        micro_cand, run_micro_equal, "2026-03-10T12:00:00.123456Z"
    )

    with transaction() as con:
        chrono_read_id = con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source) VALUES(?,?,?,?,?)",
            ("Chrono Novel", "Chrono Author", 4.0, "2026/03/10", "goodreads_csv"),
        ).lastrowid
        micro_read_id = con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source) VALUES(?,?,?,?,?)",
            (
                "Microsecond Book",
                "Chrono Author",
                5.0,
                "2026-03-10T12:00:00.123456+00:00",
                "goodreads_rss",
            ),
        ).lastrowid

    result = attribute_read_outcomes()
    assert result["reads_attributed"] == 2

    # cand_b wins tie-break over cand_a via later visible_at (23:45Z > 23:30Z), while same-day exposure is excluded.
    chrono_event = row(
        "SELECT id,event_key,run_id,candidate_id FROM recommendation_events WHERE event_key=?",
        (f"read:{chrono_read_id:08d}",),
    )
    assert (chrono_event["run_id"], chrono_event["candidate_id"]) == (
        run_visible_later,
        cand_b,
    )

    micro_event = row(
        "SELECT id,event_key,run_id,candidate_id FROM recommendation_events WHERE event_key=?",
        (f"read:{micro_read_id:08d}",),
    )
    assert (micro_event["run_id"], micro_event["candidate_id"]) == (
        run_micro_before,
        micro_cand,
    )

    # Moving read_at earlier than all exposures clears stale outcomes while preserving the event row.
    with transaction() as con:
        con.execute(
            "UPDATE reads SET read_at='2026-03-09' WHERE id=?",
            (chrono_read_id,),
        )
    attribute_read_outcomes()
    cleared_event = row(
        "SELECT id,run_id FROM recommendation_events WHERE event_key=?",
        (f"read:{chrono_read_id:08d}",),
    )
    assert cleared_event["run_id"] is None
    assert (
        row(
            "SELECT COUNT(*) count FROM recommendation_outcomes WHERE event_id=?",
            (cleared_event["id"],),
        )["count"]
        == 0
    )


def test_bulk_feedback_per_item_run_ids_and_fallback_evidence_archiving(database):
    with transaction() as con:
        source_id = con.execute("SELECT id FROM sources WHERE is_default=1 LIMIT 1").fetchone()[0]
        cand_a = con.execute(
            "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
            "VALUES('Mixed Batch A','Author A',94,'recommended',?,'mixed batch a')",
            (source_id,),
        ).lastrowid
        cand_b = con.execute(
            "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
            "VALUES('Mixed Batch B','Author B',89,'recommended',?,'mixed batch b')",
            (source_id,),
        ).lastrowid
        cand_fallback = con.execute(
            "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
            "VALUES('Mixed Batch Fallback','Author C',85,'recommended',?,'mixed batch fallback')",
            (source_id,),
        ).lastrowid
        cand_unimpressed = con.execute(
            "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
            "VALUES('Mixed Batch Unimpressed','Author D',81,'recommended',?,'mixed batch unimpressed')",
            (source_id,),
        ).lastrowid

    run_a = create_recommendation_run([{"id": cand_a, "score": 94}])
    run_b = create_recommendation_run([{"id": cand_b, "score": 89}])
    run_fallback = create_recommendation_run([{"id": cand_fallback, "score": 85}])

    with TestClient(app, headers=authenticated_headers()) as client:
        saved = client.post(
            "/api/recommendations/bulk-feedback",
            json={
                "ids": [cand_a, cand_b, cand_fallback, cand_unimpressed],
                "action": "save",
                "run_ids": {str(cand_a): run_a, str(cand_b): run_b},
            },
        )
        assert saved.status_code == 200
        assert saved.json()["updated"] == 4

    for cid, expected_run in ((cand_a, run_a), (cand_b, run_b)):
        ev = row(
            "SELECT id, run_id, source FROM recommendation_events WHERE candidate_id=? ORDER BY id DESC LIMIT 1",
            (cid,),
        )
        assert ev["run_id"] == expected_run
        assert ev["source"] == "ui"
        live_out = row("SELECT label, confidence FROM recommendation_outcomes WHERE event_id=?", (ev["id"],))
        arch_out = row(
            "SELECT label, confidence FROM recommendation_evidence_outcomes WHERE run_id=? AND candidate_id=?",
            (expected_run, cid),
        )
        assert live_out == {"label": 1.0, "confidence": 0.8}
        assert arch_out == {"label": 1.0, "confidence": 0.8}

    fb_ev = row(
        "SELECT id, run_id FROM recommendation_events WHERE candidate_id=? ORDER BY id DESC LIMIT 1",
        (cand_fallback,),
    )
    assert fb_ev["run_id"] is None
    assert row(
        "SELECT i.run_id, o.label, o.confidence FROM recommendation_outcomes o "
        "JOIN recommendation_impressions i ON i.id=o.impression_id "
        "WHERE o.event_id=?",
        (fb_ev["id"],),
    ) == {"run_id": run_fallback, "label": 1.0, "confidence": 0.5}
    assert row(
        "SELECT COUNT(*) count FROM recommendation_evidence_outcomes WHERE run_id=? AND candidate_id=?",
        (run_fallback, cand_fallback),
    )["count"] == 0

    unimpressed_ev = row(
        "SELECT id FROM recommendation_events WHERE candidate_id=? ORDER BY id DESC LIMIT 1",
        (cand_unimpressed,),
    )
    assert row(
        "SELECT COUNT(*) count FROM recommendation_outcomes WHERE event_id=?",
        (unimpressed_ev["id"],),
    )["count"] == 0


def test_api_v1_feedback_and_undo_record_api_v1_provenance(database):
    recs, run_id = tracked_recommendations()
    first_id = recs[0]["id"]
    second_id = recs[1]["id"]
    third_id = recs[2]["id"]

    with TestClient(app, headers=authenticated_headers()) as client:
        token = client.post(
            "/api/settings/api-tokens",
            json={"name": "External Client", "scope": "read_write"},
        ).json()["token"]
        v1_headers = {"Authorization": f"Bearer {token}"}

        single = client.post(
            f"/api/v1/recommendations/{first_id}/feedback",
            headers=v1_headers,
            json={"action": "save", "run_id": run_id},
        )
        assert single.status_code == 200
        single_decision_id = single.json()["decision_id"]

        single_undo = client.post(
            f"/api/v1/recommendations/{first_id}/undo",
            headers=v1_headers,
            json={"decision_id": single_decision_id},
        )
        assert single_undo.status_code == 200

        bulk = client.post(
            "/api/v1/recommendations/bulk-feedback",
            headers=v1_headers,
            json={
                "ids": [second_id, third_id],
                "action": "save",
                "run_ids": {str(second_id): run_id, str(third_id): run_id},
            },
        )
        assert bulk.status_code == 200
        bulk_decisions = bulk.json()["decisions"]

        second_restore = client.post(
            f"/api/v1/recommendations/{second_id}/feedback",
            headers=v1_headers,
            json={"action": "restore"},
        )
        assert second_restore.status_code == 200
        second_restore_decision = {
            "id": second_id,
            "decision_id": second_restore.json()["decision_id"],
        }

        # Submit older save decision before newer restore decision on second_id
        # to verify per-candidate LIFO ordering in bulk-undo (#400 coordination).
        all_bulk_decisions = [*bulk_decisions, second_restore_decision]
        bulk_undo = client.post(
            "/api/v1/recommendations/bulk-undo",
            headers=v1_headers,
            json={"decisions": all_bulk_decisions},
        )
        assert bulk_undo.status_code == 200
        assert bulk_undo.json()["undone"] == 3

    assert row("SELECT status FROM candidates WHERE id=?", (second_id,))["status"] == "recommended"
    assert row("SELECT status FROM candidates WHERE id=?", (third_id,))["status"] == "recommended"
    assert row(
        "SELECT source FROM recommendation_events WHERE event_key=?",
        (f"feedback:{single_decision_id}",),
    )["source"] == "api_v1"
    assert row(
        "SELECT source FROM recommendation_events WHERE event_key=?",
        (f"undo-feedback:{single_decision_id}",),
    )["source"] == "api_v1_undo"
    assert row(
        "SELECT source FROM recommendation_evidence_events WHERE event_key=? ORDER BY revision ASC LIMIT 1",
        (f"feedback:{single_decision_id}",),
    )["source"] == "api_v1"
    assert row(
        "SELECT source FROM recommendation_evidence_events WHERE event_key=? ORDER BY revision DESC LIMIT 1",
        (f"feedback:{single_decision_id}",),
    )["source"] == "api_v1_undo"

    for item in all_bulk_decisions:
        dec_id = item["decision_id"]
        assert row(
            "SELECT source FROM recommendation_events WHERE event_key=?",
            (f"feedback:{dec_id}",),
        )["source"] == "api_v1"
        assert row(
            "SELECT source FROM recommendation_events WHERE event_key=?",
            (f"undo-feedback:{dec_id}",),
        )["source"] == "api_v1_undo"


def test_unrated_rss_and_csv_syncs_preserve_attributed_rating_outcomes(database, monkeypatch):
    import afterword_engine.ingestion as ingestion_module
    from afterword_engine.ingestion import import_csv, import_goodreads_rss

    recommendations, run_id = tracked_recommendations()
    rated_candidate = recommendations[0]
    unrated_candidate = recommendations[1]
    _set_candidate_exposure_time(rated_candidate["id"], run_id, "2025-05-01T10:00:00+00:00")
    _set_candidate_exposure_time(unrated_candidate["id"], run_id, "2025-05-01T10:00:00+00:00")

    storygraph_buf = io.StringIO()
    sg_writer = csv.writer(storygraph_buf)
    sg_writer.writerow(["Title", "Authors", "Read Status", "Last Date Read", "Star Rating"])
    sg_writer.writerow(
        [rated_candidate["title"], rated_candidate["author"], "read", "2025/05/10", "4.5"]
    )
    assert import_csv(storygraph_buf.getvalue().encode("utf-8")) == {
        "imported": 1,
        "source": "storygraph_csv",
    }

    rated_read = row(
        "SELECT id, rating FROM reads WHERE title=? AND author=?",
        (rated_candidate["title"], rated_candidate["author"]),
    )
    assert rated_read["rating"] == pytest.approx(4.5)

    async def fake_fetch_bytes(*_args, **_kwargs):
        return b"", "application/rss+xml"

    class UnratedSyncFeed:
        entries = [
            {
                "title": rated_candidate["title"],
                "author_name": rated_candidate["author"],
                "user_rating": "0",
                "user_read_at": "2025/05/10",
            },
            {
                "title": unrated_candidate["title"],
                "author_name": unrated_candidate["author"],
                "user_rating": "0",
                "user_read_at": "2025/05/12",
            },
        ]

    monkeypatch.setattr(ingestion_module, "fetch_bytes", fake_fetch_bytes)
    monkeypatch.setattr(ingestion_module.feedparser, "parse", lambda _content: UnratedSyncFeed())

    assert (
        asyncio.run(
            import_goodreads_rss("https://www.goodreads.com/review/list_rss/reader?shelf=read")
        )
        == 2
    )

    unrated_csv_buf = io.StringIO()
    gr_writer = csv.writer(unrated_csv_buf)
    gr_writer.writerow(["Title", "Author", "My Rating", "Date Read", "Exclusive Shelf"])
    gr_writer.writerow(
        [rated_candidate["title"], rated_candidate["author"], "0", "2025/05/10", "read"]
    )
    assert import_goodreads_csv(unrated_csv_buf.getvalue().encode("utf-8")) == 1

    preserved_read = row("SELECT rating FROM reads WHERE id=?", (rated_read["id"],))
    assert preserved_read["rating"] == pytest.approx(4.5)
    preserved_event = row(
        "SELECT id, value FROM recommendation_events WHERE event_key=?",
        (f"read:{int(rated_read['id']):08d}",),
    )
    assert preserved_event["value"] == pytest.approx(4.5)
    preserved_outcome = row(
        "SELECT label, label_kind, confidence FROM recommendation_outcomes WHERE event_id=?",
        (preserved_event["id"],),
    )
    assert preserved_outcome == {
        "label": pytest.approx(1.0),
        "label_kind": "rating_positive",
        "confidence": pytest.approx(1.0),
    }

    unrated_read = row(
        "SELECT id, rating FROM reads WHERE title=? AND author=?",
        (unrated_candidate["title"], unrated_candidate["author"]),
    )
    assert unrated_read["rating"] is None
    unrated_event = row(
        "SELECT id, value FROM recommendation_events WHERE event_key=?",
        (f"read:{int(unrated_read['id']):08d}",),
    )
    assert unrated_event["value"] is None
    unrated_outcome = row(
        "SELECT label, label_kind, confidence FROM recommendation_outcomes WHERE event_id=?",
        (unrated_event["id"],),
    )
    assert unrated_outcome == {
        "label": pytest.approx(0.75),
        "label_kind": "completed_unrated",
        "confidence": pytest.approx(0.4),
    }


def test_zero_ratings_are_guarded_across_learning_personalization_and_llm_reranker():
    from afterword_engine.interaction_personalization import _event_label
    from afterword_engine.learning import _read_label
    from afterword_engine.llm_reranker import build_rerank_prompt

    assert _read_label({"rating": 0.0}) == (0.75, "completed_unrated", 0.4)
    assert _read_label({"rating": -1.0}) == (0.75, "completed_unrated", 0.4)
    assert _read_label({"rating": float("nan")}) == (0.75, "completed_unrated", 0.4)
    assert _read_label({"rating": 0.25}) == (0.0, "rating_negative", 1.0)
    assert _read_label({"rating": 2.0}) == (0.0, "rating_negative", 1.0)
    assert _read_label({"rating": 3.0}) == (0.5, "rating_neutral", 0.25)

    assert _event_label({"event_type": "read", "value": 0.0}) == (None, 0.0)
    assert _event_label({"event_type": "read", "value": -1.0}) == (None, 0.0)
    assert _event_label({"event_type": "read", "value": 0.25}) == (0.0, 1.0)
    assert _event_label({"event_type": "read", "value": 2.0}) == (0.0, 0.85)

    messages = build_rerank_prompt(
        reads=[
            {"title": "Zero RSS Book", "author": "Author Z", "rating": 0.0},
            {"title": "Quarter Star Disliked", "author": "Author Q", "rating": 0.25},
            {"title": "Loved Book", "author": "Author L", "rating": 4.5},
        ],
        candidates=[
            {"id": 10, "title": "Candidate A", "author": "Writer A", "genres": ["Sci-Fi"], "score": 80.0},
        ],
        interaction_events=[
            {
                "candidate_id": 500,
                "title": "Zero Event Book",
                "author": "Author E",
                "event_type": "read",
                "value": 0.0,
            },
            {
                "candidate_id": 501,
                "title": "One Star Event Book",
                "author": "Author O",
                "event_type": "read",
                "value": 1.0,
            },
        ],
    )
    payload = json.loads(messages[1]["content"])
    liked_titles = {item["title"] for item in payload["rated_reads_liked"]}
    disliked_titles = {item["title"] for item in payload["rated_reads_disliked"]}
    assert liked_titles == {"Loved Book"}
    assert disliked_titles == {"Quarter Star Disliked", "One Star Event Book"}


def test_fractional_midband_ratings_map_outside_three_stars_while_whole_stars_stay_unchanged():
    import json
    from afterword_engine.evaluation import ips_auc, ips_grade_concordance, ips_ndcg_at_k
    from afterword_engine.interaction_personalization import _event_label
    from afterword_engine.learning import _read_label
    from afterword_engine.llm_reranker import build_rerank_prompt

    # Whole-star outputs stay 100% unchanged across learning, personalization, and reranking.
    assert _read_label({"rating": 1}) == (0.0, "rating_negative", 1.0)
    assert _read_label({"rating": 2}) == (0.0, "rating_negative", 1.0)
    assert _read_label({"rating": 3}) == (0.5, "rating_neutral", 0.25)
    assert _read_label({"rating": 4}) == (1.0, "rating_positive", 1.0)
    assert _read_label({"rating": 5}) == (1.0, "rating_positive", 1.0)

    assert _event_label({"event_type": "read", "value": 1}) == (0.0, 1.0)
    assert _event_label({"event_type": "read", "value": 2}) == (0.0, 0.85)
    assert _event_label({"event_type": "read", "value": 3}) == (None, 0.0)
    assert _event_label({"event_type": "read", "value": 4}) == (1.0, 0.85)
    assert _event_label({"event_type": "read", "value": 5}) == (1.0, 1.0)

    # All 6 non-3.0 fractional tiers in (2.0, 4.0) carry graded labels != 0.5 and polar kinds at >=3.5 / <=2.5.
    mid_tiers = [2.25, 2.5, 2.75, 3.25, 3.5, 3.75]
    labels_and_kinds = [_read_label({"rating": r}) for r in mid_tiers]
    assert [kind for _, kind, _ in labels_and_kinds] == [
        "rating_negative",
        "rating_negative",
        "rating_neutral",
        "rating_neutral",
        "rating_positive",
        "rating_positive",
    ]
    graded_labels = [lbl for lbl, _, _ in labels_and_kinds]
    assert all(lbl != 0.5 for lbl in graded_labels)
    assert graded_labels == sorted(graded_labels)
    assert len(set(graded_labels)) == 6

    # Evaluation includes all 6 fractional tiers instead of dropping or zeroing them.
    eval_rows = [
        {
            "run_id": "run-fractional-1",
            "rank": len(mid_tiers) - idx,
            "candidate_id": idx + 1,
            "score": float(10 * (idx + 1)),
            "propensity": 1.0,
            "label": _read_label({"rating": r})[0],
            "label_kind": _read_label({"rating": r})[1],
            "confidence": _read_label({"rating": r})[2],
        }
        for idx, r in enumerate(mid_tiers)
    ]
    assert ips_auc(eval_rows) == 1.0
    assert ips_grade_concordance(eval_rows) == 1.0
    assert ips_ndcg_at_k(eval_rows, k=10) == 1.0

    # Personalization and LLM reranker map >= 3.5 to positive/liked and 0 < rating <= 2.5 to negative/disliked.
    assert _event_label({"event_type": "read", "value": 3.5})[0] == 1.0
    assert _event_label({"event_type": "read", "value": 3.75})[0] == 1.0
    assert _event_label({"event_type": "read", "value": 2.5})[0] == 0.0
    assert _event_label({"event_type": "read", "value": 2.25})[0] == 0.0
    assert _event_label({"event_type": "read", "value": 0.5}) == (0.0, 1.0)
    assert _event_label({"event_type": "read", "value": 3.0}) == (None, 0.0)

    prompt = build_rerank_prompt(
        [
            {"title": "Warmly Liked", "author": "Author A", "rating": 3.5},
            {"title": "Almost Four", "author": "Author B", "rating": 3.75},
            {"title": "True Three", "author": "Author C", "rating": 3.0},
            {"title": "Mild Dislike", "author": "Author D", "rating": 2.5},
            {"title": "Strong Dislike", "author": "Author E", "rating": 0.5},
        ],
        [{"id": 99, "title": "Candidate", "author": "Other", "score": 60.0}],
    )
    payload = json.loads(prompt[1]["content"])
    assert {b["title"] for b in payload["rated_reads_liked"]} == {"Warmly Liked", "Almost Four"}
    assert {b["title"] for b in payload["rated_reads_disliked"]} == {"Mild Dislike", "Strong Dislike"}


def test_sql_impression_timestamp_us_matches_python_read_time_across_formats_and_invalid_inputs():
    import sqlite3
    from afterword_engine.database import sql_impression_timestamp_us
    from afterword_engine.learning import _impression_cutoff_us, _read_time

    samples = [
        None,
        "",
        "   ",
        "2026-03-10",
        "2026/03/10",
        "  2026/03/10  ",
        "2026-03-10 12:34:56",
        "2026-03-10T12:34:56",
        "2026-03-10t12:34:56",
        "2026-03-10t12:34:56z",
        "2026-03-10T12:34:56Z",
        "2026-03-10 12:34:56Z",
        "2026-03-10T12:34:56+00:00",
        "2026-03-10T12:34:56-05:00",
        "2026-03-10T12:34:56+05:30",
        "2026-03-10T12:34:56+0530",
        "2026-03-10T12:34:56-0500",
        "2026-03-10T12:34:56+02",
        "2026-03-10T12:34:56-07",
        "2026-03-10T12:34:56+05:30:00",
        "2026-03-10T12:34",
        "2026-03-10 12:34",
        "2026-03-10T12:34Z",
        "2026-03-10t12:34z",
        "2026-03-10T12:34+02:00",
        "2026-03-10T12:34+0200",
        "2026-03-10T12:34+02",
        "2026-03-10T12:34+05:30:00",
        "2026-03-10T12:34:56.5Z",
        "2026-03-10T12:34:56.12Z",
        "2026-03-10T12:34:56.123Z",
        "2026-03-10T12:34:56.123456Z",
        "2026-03-10T12:34:56.123456789Z",
        "2026-03-10T12:34:56.123456+02:00",
        "2026-03-10T12:34:56.123456-0400",
        "2026-03-10T12:34:56.123456+02",
        "2026-03-10T12:34:56.123456+05:30:00",
        "2026-03-10T12:34:56,123456Z",
        "2026-03-10t12:34:56,5z",
        "2026/03/10 12:34:56.654321Z",
        "2026/03/10T12:34:56.654321+02:00",
        "1969-12-31",
        "1969-12-31T23:59:59.250000Z",
        "1970-01-01T00:30:00.250000+01:00",
        "2024-02-29T12:00:00Z",
        "2026-02-29T12:00:00Z",
        "2026-04-31T00:00:00Z",
        "2026-03-10T24:00:00Z",
        "2026-03-10T12:34:56+24:00",
        "2026-03-10T12:34:56+00:60",
        "2026-03-10T12:34:56+05:30:15",
        "2026-03-10T12:34:56.Z",
        "2026-03-10T12:34:56.",
        "2026-03-10T12:34:56.123xyz",
        "2026-03-10_12:34:56Z",
        "2026-03-10T12Z",
        "20260310",
        "2026-W11-2",
        "not-a-date",
        "2026-13-45T99:99:99Z",
    ]
    expr = sql_impression_timestamp_us("?1")
    with sqlite3.connect(":memory:") as con:
        for sample in samples:
            sql_us = con.execute(f"SELECT {expr}", (sample,)).fetchone()[0]
            parsed_dt, _ = _read_time(sample)
            expected_us = (
                None
                if parsed_dt is None
                else _impression_cutoff_us(parsed_dt, False)
            )
            assert sql_us == expected_us, (
                f"Mismatch for {sample!r}: sql={sql_us!r}, python={expected_us!r}"
            )


def test_impression_tie_breaking_straddling_visible_at_and_manual_read_endpoints(
    database,
):
    from afterword_engine.learning import (
        _find_latest_impression,
        _latest_preceding_impression,
        _read_time,
    )

    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE is_default=1 LIMIT 1"
        ).fetchone()[0]
        con.execute("DELETE FROM reads")
        tie_cand = con.execute(
            "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
            "VALUES('Tie Break Book','Tie Author',90,'recommended',?,'tie-break-book')",
            (source_id,),
        ).lastrowid
        straddle_cand = con.execute(
            "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
            "VALUES('Straddle Book','Tie Author',92,'recommended',?,'straddle-book')",
            (source_id,),
        ).lastrowid
        sibling_a = con.execute(
            "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
            "VALUES('Sibling Saga: Collector Edition','Tie Author',85,'recommended',?,'sibling-one')",
            (source_id,),
        ).lastrowid
        sibling_b = con.execute(
            "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
            "VALUES('Sibling Saga: Annotated Edition','Tie Author',85,'recommended',?,'sibling-two')",
            (source_id,),
        ).lastrowid

    # 1. Same-microsecond tie-breaking across distinct ISO/offset formats must pick id DESC.
    tie_run_1 = create_recommendation_run([{"id": tie_cand, "score": 90}])
    tie_run_2 = create_recommendation_run([{"id": tie_cand, "score": 90}])
    with transaction() as con:
        con.execute(
            "UPDATE recommendation_impressions SET presented_at=?, visible_at=? "
            "WHERE run_id=? AND candidate_id=?",
            ("2026-03-09T20:00:00.500000+00:00", None, tie_run_1, tie_cand),
        )
        con.execute(
            "UPDATE recommendation_impressions SET presented_at=?, visible_at=? "
            "WHERE run_id=? AND candidate_id=?",
            ("2026-03-09 22:00:00.5+0200", "   ", tie_run_2, tie_cand),
        )
        latest_any = _find_latest_impression(con, tie_cand)
        cutoff_dt, day_prec = _read_time("2026-03-10")
        latest_prior = _latest_preceding_impression(con, tie_cand, cutoff_dt, day_prec)
        assert latest_any["run_id"] == tie_run_2
        assert latest_prior["run_id"] == tie_run_2

    # 2. Straddling visible_at: presented_at < cutoff <= visible_at still precedes the read
    # and outranks earlier exposures, while presented_at >= cutoff with clock-skewed
    # visible_at < cutoff is strictly excluded.
    straddle_older = create_recommendation_run([{"id": straddle_cand, "score": 92}])
    straddle_winner = create_recommendation_run([{"id": straddle_cand, "score": 92}])
    straddle_future_presented = create_recommendation_run(
        [{"id": straddle_cand, "score": 92}]
    )
    with transaction() as con:
        con.execute(
            "UPDATE recommendation_impressions SET presented_at=?, visible_at=? "
            "WHERE run_id=? AND candidate_id=?",
            (
                "2026-03-08T10:00:00Z",
                "2026-03-08T10:05:00Z",
                straddle_older,
                straddle_cand,
            ),
        )
        con.execute(
            "UPDATE recommendation_impressions SET presented_at=?, visible_at=? "
            "WHERE run_id=? AND candidate_id=?",
            (
                "2026-03-09T10:00:00Z",
                "2026-03-12T09:00:00Z",
                straddle_winner,
                straddle_cand,
            ),
        )
        con.execute(
            "UPDATE recommendation_impressions SET presented_at=?, visible_at=? "
            "WHERE run_id=? AND candidate_id=?",
            (
                "2026-03-11T10:00:00Z",
                "2026-03-09T09:00:00Z",
                straddle_future_presented,
                straddle_cand,
            ),
        )

    with TestClient(app, headers=authenticated_headers()) as client:
        marked = client.post(
            f"/api/recommendations/{straddle_cand}/read",
            json={"rating": 5.0, "read_at": "2026-03-10"},
        )
        assert marked.status_code == 200

    manual_event = row(
        "SELECT id,run_id,candidate_id,value FROM recommendation_events "
        "WHERE candidate_id=? AND event_type='read'",
        (straddle_cand,),
    )
    assert manual_event["run_id"] == straddle_winner

    # 3. Candidate-level _candidate_rank_key tie-breaking: equal tier, status, score,
    # and effective microsecond timestamp tie-breaks by higher impression id (and whitespace
    # visible_at falls back to presented_at identically in SQL and Python).
    sib_run_a = create_recommendation_run([{"id": sibling_a, "score": 85}])
    sib_run_b = create_recommendation_run([{"id": sibling_b, "score": 85}])
    with transaction() as con:
        con.execute(
            "UPDATE recommendation_impressions SET presented_at=?, visible_at=? "
            "WHERE run_id=? AND candidate_id=?",
            ("2026-03-09T18:00:00.250000Z", "malformed-visible-at", sib_run_a, sibling_a),
        )
        con.execute(
            "UPDATE recommendation_impressions SET presented_at=?, visible_at=? "
            "WHERE run_id=? AND candidate_id=?",
            ("2026-03-09 19:00:00.25+01:00", None, sib_run_b, sibling_b),
        )
        sib_read_id = con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source) VALUES(?,?,?,?,?)",
            ("Sibling Saga", "Tie Author", 4.5, "2026-03-10", "goodreads_csv"),
        ).lastrowid

    summary = attribute_read_outcomes()
    assert summary["reads_attributed"] >= 1
    sib_event = row(
        "SELECT run_id,candidate_id FROM recommendation_events WHERE event_key=?",
        (f"read:{sib_read_id:08d}",),
    )
    assert (sib_event["run_id"], sib_event["candidate_id"]) == (sib_run_b, sibling_b)


@pytest.mark.parametrize(
    ("base_version", "pre_analyze", "insert_sibling_37"),
    [
        (5, False, False),
        (20, True, False),
        (36, False, False),
        (36, True, False),
        (36, True, True),
    ],
)
def test_existing_profile_migration_upgrades_and_query_plans(
    tmp_path,
    monkeypatch,
    base_version: int,
    pre_analyze: bool,
    insert_sibling_37: bool,
):
    import sqlite3
    import afterword_engine.database as db_mod
    import afterword_engine.learning as learning_mod
    from afterword_engine.config import settings
    from afterword_engine.database import (
        IMPRESSION_EFFECTIVE_TIME_INDEX_MIGRATION_VERSION,
        MIGRATIONS,
        _execute_migration_script,
        connect,
        initialize,
    )

    profile_db = tmp_path / f"existing_v{base_version}_{int(pre_analyze)}_{int(insert_sibling_37)}.sqlite3"
    monkeypatch.setattr(settings, "db", str(profile_db))

    raw_con = sqlite3.connect(profile_db)
    try:
        raw_con.execute(
            "CREATE TABLE schema_migrations ("
            "version INTEGER PRIMARY KEY, "
            "applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
        )
        for version, script in MIGRATIONS:
            if version > base_version:
                break
            _execute_migration_script(raw_con, script)
            raw_con.execute(
                "INSERT INTO schema_migrations(version) VALUES(?)", (version,)
            )

        source_id = raw_con.execute(
            "INSERT INTO sources(name, url, kind, enabled) "
            "VALUES('Legacy Feed', 'https://example.com/legacy.xml', 'rss', 1) RETURNING id"
        ).fetchone()[0]
        cand_ids: list[int] = []
        for idx in range(1, 21):
            cid = raw_con.execute(
                "INSERT INTO candidates(source_id, title, author, status, score, normalized_key) "
                "VALUES(?, ?, ?, 'recommended', ?, ?) RETURNING id",
                (
                    source_id,
                    f"Legacy Candidate {idx}",
                    f"Legacy Author {idx}",
                    80.0 + idx * 0.5,
                    f"legacy-candidate-{idx}",
                ),
            ).fetchone()[0]
            cand_ids.append(int(cid))

        for run_idx in range(1, 81):
            run_id = f"legacy-run-{run_idx:04d}"
            raw_con.execute(
                "INSERT INTO recommendation_runs(id, policy, policy_version, candidate_count, created_at) "
                "VALUES(?, 'ranked_diverse_slate', '1', 3, '2026-02-01T00:00:00Z')",
                (run_id,),
            )
            for offset in range(3):
                cid = cand_ids[(run_idx + offset) % len(cand_ids)]
                pres = (
                    f"2026-02-{(run_idx % 28) + 1:02d}T12:00:00.{run_idx:06d}+00:00"
                    if run_idx % 2 == 0
                    else f"2026/02/{(run_idx % 28) + 1:02d} 14:00:00.{run_idx:06d}+0200"
                )
                vis = (
                    f"2026-02-{(run_idx % 28) + 1:02d}t12:10:00,{run_idx:06d}z"
                    if run_idx % 4 == 0
                    else None
                )
                raw_con.execute(
                    "INSERT INTO recommendation_impressions("
                    "run_id, candidate_id, rank, score, propensity, presented_at, visible_at"
                    ") VALUES(?, ?, ?, 88.0, 1.0, ?, ?)",
                    (run_id, cid, offset + 1, pres, vis),
                )

        target_cand = cand_ids[0]
        raw_con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source) VALUES(?, ?, 5.0, '2026-03-01', 'goodreads_csv')",
            ("Legacy Candidate 1", "Legacy Author 1"),
        )
        if pre_analyze:
            raw_con.execute(
                "CREATE INDEX IF NOT EXISTS idx_recommendation_impressions_effective_time "
                "ON recommendation_impressions(candidate_id, presented_at DESC, id DESC)"
            )
            raw_con.execute("ANALYZE")
        raw_con.commit()
    finally:
        raw_con.close()

    expected_versions = [version for version, _ in MIGRATIONS]
    if insert_sibling_37:
        index_sql = dict(MIGRATIONS)[IMPRESSION_EFFECTIVE_TIME_INDEX_MIGRATION_VERSION]
        prefix = [
            item
            for item in MIGRATIONS
            if item[0] < IMPRESSION_EFFECTIVE_TIME_INDEX_MIGRATION_VERSION
        ]
        expected_index_version = IMPRESSION_EFFECTIVE_TIME_INDEX_MIGRATION_VERSION + 1
        patched_migrations = [
            *prefix,
            (
                IMPRESSION_EFFECTIVE_TIME_INDEX_MIGRATION_VERSION,
                "CREATE INDEX IF NOT EXISTS idx_sibling_probe_noop ON reads(source);",
            ),
            (expected_index_version, index_sql),
            *[
                (version + 1, script)
                for version, script in MIGRATIONS
                if version > IMPRESSION_EFFECTIVE_TIME_INDEX_MIGRATION_VERSION
            ],
        ]
        expected_versions = [version for version, _ in patched_migrations]
        monkeypatch.setattr(
            db_mod,
            "MIGRATIONS",
            patched_migrations,
        )

    initialize(seed_demo=False)

    with connect() as con:
        applied_versions = [
            int(item[0])
            for item in con.execute(
                "SELECT version FROM schema_migrations ORDER BY version"
            ).fetchall()
        ]
        assert applied_versions == expected_versions

        index_sql_row = con.execute(
            "SELECT sql FROM sqlite_master "
            "WHERE type='index' AND name='idx_recommendation_impressions_effective_time'"
        ).fetchone()
        assert index_sql_row is not None
        assert "COALESCE(" in index_sql_row[0]

        stat_rows = con.execute(
            "SELECT idx, stat FROM sqlite_stat1 "
            "WHERE tbl='recommendation_impressions' AND idx='idx_recommendation_impressions_effective_time'"
        ).fetchall()
        assert len(stat_rows) == 1

        captured_preceding: list[str] = []
        captured_latest: list[str] = []
        con.set_trace_callback(captured_preceding.append)
        try:
            learning_mod._latest_preceding_impression_before_cutoff(
                con, target_cand, 1_800_000_000_000_000
            )
        finally:
            con.set_trace_callback(None)
        con.set_trace_callback(captured_latest.append)
        try:
            learning_mod._find_latest_impression(con, target_cand)
        finally:
            con.set_trace_callback(None)

        plan_preceding = [
            " ".join(str(part) for part in item)
            for item in con.execute(
                f"EXPLAIN QUERY PLAN {captured_preceding[0]}"
            ).fetchall()
        ]
        plan_latest = [
            " ".join(str(part) for part in item)
            for item in con.execute(
                f"EXPLAIN QUERY PLAN {captured_latest[0]}"
            ).fetchall()
        ]
        for plan in (plan_preceding, plan_latest):
            imp_steps = [line for line in plan if "recommendation_impressions" in line]
            assert imp_steps
            assert all(
                "SEARCH recommendation_impressions USING INDEX idx_recommendation_impressions_effective_time"
                in line
                for line in imp_steps
            )
            assert not any("TEMP B-TREE" in line for line in plan)
            assert not any(
                "idx_recommendation_impressions_candidate_time" in line
                for line in plan
            )

    summary = attribute_read_outcomes()
    assert summary["reads_attributed"] == 1
    assert summary["outcomes_created"] == 1


def test_lifespan_upgrades_existing_legacy_and_secondary_profiles_with_indexed_query_plans(
    tmp_path,
    monkeypatch,
):
    import sqlite3
    import afterword_engine.learning as learning_mod
    from afterword_engine import profiles
    from afterword_engine.config import settings
    from afterword_engine.database import (
        IMPRESSION_EFFECTIVE_TIME_INDEX_MIGRATION_VERSION,
        MIGRATIONS,
        _execute_migration_script,
        connect,
        profile_database_path,
    )
    from afterword_engine.tenancy import profile_scope

    legacy_db = tmp_path / "data" / "afterword.db"
    legacy_db.parent.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(settings, "db", str(legacy_db))
    monkeypatch.setattr(settings, "backup_dir", str(tmp_path / "backups"))
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)

    profiles.initialize_auth()
    admin = profiles.create_first_admin("owner", "correct-horse-battery-staple-1")
    reader = profiles.create_account("reader", "correct-horse-battery-staple-2")
    assert admin["profile_id"] == "legacy"
    secondary_profile_id = reader["profile_id"]
    assert secondary_profile_id != "legacy"

    pre_upgrade_version = IMPRESSION_EFFECTIVE_TIME_INDEX_MIGRATION_VERSION - 1

    def _seed_pre_upgrade_profile(db_file, label: str) -> tuple[int, str]:
        db_file.parent.mkdir(parents=True, exist_ok=True)
        raw_con = sqlite3.connect(db_file)
        try:
            raw_con.execute("DROP TABLE IF EXISTS schema_migrations")
            raw_con.execute(
                "CREATE TABLE schema_migrations ("
                "version INTEGER PRIMARY KEY, "
                "applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
            )
            for version, script in MIGRATIONS:
                if version > pre_upgrade_version:
                    break
                _execute_migration_script(raw_con, script)
                raw_con.execute(
                    "INSERT INTO schema_migrations(version) VALUES(?)", (version,)
                )
            source_id = raw_con.execute(
                "INSERT INTO sources(name, url, kind, enabled) "
                "VALUES(?, ?, 'rss', 1) RETURNING id",
                (f"{label} Feed", f"https://example.com/{label}.xml"),
            ).fetchone()[0]
            cand_id = int(
                raw_con.execute(
                    "INSERT INTO candidates(source_id, title, author, status, score, normalized_key) "
                    "VALUES(?, ?, ?, 'recommended', 91.0, ?) RETURNING id",
                    (source_id, f"{label} Book", f"{label} Author", f"{label}-book"),
                ).fetchone()[0]
            )
            raw_con.execute(
                "INSERT OR REPLACE INTO candidate_quality(candidate_id, quality_status, quality_score) "
                "VALUES(?, 'accepted', 1.0)",
                (cand_id,),
            )
            winner_run = ""
            for idx in range(1, 41):
                run_id = f"{label}-run-{idx:03d}"
                raw_con.execute(
                    "INSERT INTO recommendation_runs(id, policy, policy_version, candidate_count, created_at) "
                    "VALUES(?, 'ranked_diverse_slate', '1', 1, '2026-02-01T00:00:00Z')",
                    (run_id,),
                )
                day_num = ((idx - 1) % 28) + 1
                presented_at = f"2026-02-{day_num:02d}T10:00:00.{idx:06d}+00:00"
                visible_at = (
                    f"2026/02/{day_num:02d} 12:15:00.{idx:06d}+0200"
                    if idx == 28
                    else None
                )
                if idx == 28:
                    winner_run = run_id
                raw_con.execute(
                    "INSERT INTO recommendation_impressions("
                    "run_id, candidate_id, rank, score, propensity, presented_at, visible_at"
                    ") VALUES(?, ?, 1, 91.0, 1.0, ?, ?)",
                    (run_id, cand_id, presented_at, visible_at),
                )
            raw_con.execute(
                "INSERT INTO reads(title, author, rating, read_at, source) "
                "VALUES(?, ?, 5.0, '2026-03-05', 'goodreads_csv')",
                (f"{label} Book", f"{label} Author"),
            )
            raw_con.execute("ANALYZE")
            raw_con.commit()
            return cand_id, winner_run
        finally:
            raw_con.close()

    expected_by_profile = {
        "legacy": _seed_pre_upgrade_profile(legacy_db, "legacy"),
        secondary_profile_id: _seed_pre_upgrade_profile(
            profile_database_path(secondary_profile_id), "secondary"
        ),
    }

    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200

    for pid, (target_cand, winner_run) in expected_by_profile.items():
        with profile_scope(pid):
            with connect() as con:
                versions = [
                    int(item[0])
                    for item in con.execute(
                        "SELECT version FROM schema_migrations ORDER BY version"
                    ).fetchall()
                ]
                assert versions == list(range(1, len(MIGRATIONS) + 1))
                stat = con.execute(
                    "SELECT stat FROM sqlite_stat1 "
                    "WHERE tbl='recommendation_impressions' "
                    "AND idx='idx_recommendation_impressions_effective_time'"
                ).fetchone()
                assert stat is not None

                captured: list[str] = []
                con.set_trace_callback(captured.append)
                try:
                    found = learning_mod._latest_preceding_impression_before_cutoff(
                        con, target_cand, 1_800_000_000_000_000
                    )
                finally:
                    con.set_trace_callback(None)
                assert found is not None
                assert found["run_id"] == winner_run

                plan = [
                    " ".join(str(part) for part in item)
                    for item in con.execute(
                        f"EXPLAIN QUERY PLAN {captured[0]}"
                    ).fetchall()
                ]
                imp_steps = [
                    line for line in plan if "recommendation_impressions" in line
                ]
                assert imp_steps
                assert all(
                    "SEARCH recommendation_impressions USING INDEX idx_recommendation_impressions_effective_time"
                    in line
                    for line in imp_steps
                )
                assert not any("TEMP B-TREE" in line for line in plan)

            summary = attribute_read_outcomes()
            assert summary["reads_attributed"] == 1
            assert summary["outcomes_created"] == 1
            attributed_event = row(
                "SELECT run_id, candidate_id FROM recommendation_events WHERE event_type='read'"
            )
            assert (attributed_event["run_id"], attributed_event["candidate_id"]) == (
                winner_run,
                target_cand,
            )

def test_undone_legacy_and_event_feedback_excluded_across_personalization_scoring_maintenance_and_reranker(
    database,
):
    import asyncio
    import json
    import sqlite3
    from afterword_engine.llm_reranker import build_rerank_prompt
    from afterword_engine.maintenance import prune_stale_and_dismissed_embeddings
    from afterword_engine.scoring import score_all

    recommendations, run_id = tracked_recommendations()
    undone_save_cid = recommendations[0]["id"]
    undone_reject_cid = recommendations[1]["id"]
    legacy_undone_save_cid = recommendations[2]["id"]
    legacy_undone_reject_cid = recommendations[3]["id"]

    with TestClient(app, headers=authenticated_headers()) as client:
        s_dec = client.post(
            f"/api/recommendations/{undone_save_cid}/feedback",
            json={"action": "save", "run_id": run_id},
        ).json()
        assert client.post(
            f"/api/recommendations/{undone_save_cid}/undo",
            json={"decision_id": s_dec["decision_id"]},
        ).status_code == 200

        r_dec = client.post(
            f"/api/recommendations/{undone_reject_cid}/feedback",
            json={"action": "reject", "run_id": run_id},
        ).json()
        assert client.post(
            f"/api/recommendations/{undone_reject_cid}/undo",
            json={"decision_id": r_dec["decision_id"]},
        ).status_code == 200

    with transaction() as con:
        # Legacy undone feedback rows without corresponding recommendation_events rows;
        # mark legacy_undone_reject_cid as 'rejected' (e.g. system quality rejection) so
        # score_all only embeds it if interaction_candidates selects it.
        con.execute(
            "INSERT INTO feedback(candidate_id, action, previous_status, undone_at) "
            "VALUES(?, 'save', 'recommended', CURRENT_TIMESTAMP)",
            (legacy_undone_save_cid,),
        )
        con.execute(
            "INSERT INTO feedback(candidate_id, action, previous_status, undone_at) "
            "VALUES(?, 'reject', 'recommended', CURRENT_TIMESTAMP)",
            (legacy_undone_reject_cid,),
        )
        con.execute(
            "UPDATE candidates SET status='rejected' WHERE id=?",
            (legacy_undone_reject_cid,),
        )
        con.execute(
            "DELETE FROM embeddings WHERE entity_type='candidate' AND entity_id=?",
            (legacy_undone_reject_cid,),
        )

    events = load_interaction_events()
    assert not (
        {item["candidate_id"] for item in events}
        & {legacy_undone_save_cid, legacy_undone_reject_cid}
    )
    assert {
        (item["event_key"], item["event_type"])
        for item in events
        if item["candidate_id"] in {undone_save_cid, undone_reject_cid}
    } == {
        (f"undo-feedback:{s_dec['decision_id']}", "restore"),
        (f"undo-feedback:{r_dec['decision_id']}", "restore"),
    }

    _, learning = personalize_recommendations([], events)
    assert learning["observed_books"] == 0
    _, post_undo_run_id = tracked_recommendations()
    assert verify_decision_evidence_replay_clean(post_undo_run_id)

    prompt_messages = build_rerank_prompt(
        [],
        [{"id": 999999, "title": "Probe Candidate", "author": "Probe Author", "score": 80.0}],
        interaction_events=events,
        top_k=10,
    )
    prompt_payload = json.loads(prompt_messages[1]["content"])
    assert prompt_payload["recent_discovery_saved_books"] == []
    assert prompt_payload["recent_discovery_rejected_books"] == []

    # score_all must not select legacy_undone_reject_cid as an active interaction candidate
    asyncio.run(score_all())
    assert (
        row(
            "SELECT COUNT(*) count FROM embeddings WHERE entity_type='candidate' AND entity_id=?",
            (legacy_undone_reject_cid,),
        )["count"]
        == 0
    )

    # maintenance.prune_stale_and_dismissed_embeddings must not retain an embedding solely due to undone feedback
    with transaction() as con:
        con.execute(
            "INSERT INTO embeddings(entity_type, entity_id, backend, model, dimensions, content_hash, vector) "
            "SELECT 'candidate', ?, backend, model, dimensions, content_hash, vector FROM embeddings LIMIT 1",
            (legacy_undone_reject_cid,),
        )
    pruned = prune_stale_and_dismissed_embeddings()
    assert pruned["removed_dismissed"] >= 1
    assert (
        row(
            "SELECT COUNT(*) count FROM embeddings WHERE entity_type='candidate' AND entity_id=?",
            (legacy_undone_reject_cid,),
        )["count"]
        == 0
    )

    # Verify compatibility with audit_production_pipeline.py's minimal recommendation_events schema (no source column)
    audit_con = sqlite3.connect(":memory:")
    audit_con.row_factory = sqlite3.Row
    try:
        audit_con.executescript(
            """
            CREATE TABLE candidates (
                id INTEGER PRIMARY KEY,
                title TEXT,
                author TEXT,
                genres TEXT,
                description TEXT,
                release_date TEXT
            );
            CREATE TABLE feedback (
                id INTEGER PRIMARY KEY,
                candidate_id INTEGER,
                action TEXT,
                created_at TEXT,
                previous_status TEXT,
                undone_at TEXT
            );
            CREATE TABLE recommendation_events (
                id INTEGER PRIMARY KEY,
                event_key TEXT,
                candidate_id INTEGER,
                event_type TEXT,
                value REAL,
                occurred_at TEXT,
                metadata TEXT
            );
            INSERT INTO candidates VALUES (1, 'Undone Legacy', 'Author A', '["Sci-Fi"]', 'Desc', '2026-01-01');
            INSERT INTO candidates VALUES (2, 'Active Legacy', 'Author B', '["Sci-Fi"]', 'Desc', '2026-01-01');
            INSERT INTO candidates VALUES (3, 'Empty Undone Legacy', 'Author C', '["Sci-Fi"]', 'Desc', '2026-01-01');
            INSERT INTO feedback VALUES (10, 1, 'save', '2026-10-01T00:00:00Z', 'recommended', '2026-10-01T00:05:00Z');
            INSERT INTO feedback VALUES (11, 2, 'reject', '2026-10-02T00:00:00Z', 'recommended', NULL);
            INSERT INTO feedback VALUES (12, 3, 'save', '2026-10-03T00:00:00Z', 'recommended', '');
            """
        )
        audit_events = load_interaction_events(audit_con)
        assert [(item["candidate_id"], item["event_type"]) for item in audit_events] == [
            (3, "save"),
            (2, "reject"),
        ]
    finally:
        audit_con.close()

def verify_decision_evidence_replay_clean(target_run_id: str) -> bool:
    from afterword_engine.decision_evidence import verify_decision_evidence_replay

    with connect() as con:
        archived = load_decision_evidence(con, target_run_id)
    assert archived is not None
    report = verify_decision_evidence_replay(archived)
    return bool(report["matches_archived"])

def test_consecutive_actions_on_one_book_lifo_undo_reconciles_all_consumers(database):
    from afterword_engine.digest import digest_preview
    from afterword_engine.evaluation import load_rows
    from afterword_engine.impression_fatigue import load_unacted_visible_impression_counts
    from afterword_engine.llm_reranker import build_rerank_prompt
    from afterword_engine.maintenance import prune_stale_and_dismissed_embeddings

    recommendations, run_id = tracked_recommendations()
    target = recommendations[0]
    cid = target["id"]
    bulk_cid = recommendations[1]["id"]
    superseded_cid = recommendations[2]["id"]

    # Seed two visible exposure days on target so fatigue restoration is verified end-to-end.
    with transaction() as con:
        con.execute(
            "UPDATE recommendation_impressions SET visible_at='2026-11-10T10:00:00+00:00' "
            "WHERE run_id=? AND candidate_id=?",
            (run_id, cid),
        )
        prior_run = "prior-visible-run"
        con.execute(
            "INSERT INTO recommendation_runs(id, policy, policy_version, candidate_count, created_at) "
            "VALUES(?, 'default', '1', 1, '2026-11-09T10:00:00+00:00')",
            (prior_run,),
        )
        con.execute(
            "INSERT INTO recommendation_impressions(run_id, candidate_id, rank, score, propensity, presented_at, visible_at) "
            "VALUES(?, ?, 1, 85.0, 1.0, '2026-11-09T10:00:00+00:00', '2026-11-09T10:00:00+00:00')",
            (prior_run, cid),
        )

    fatigue_now = "2026-11-15T12:00:00+00:00"
    from datetime import datetime

    parsed_now = datetime.fromisoformat(fatigue_now)

    with TestClient(app, headers=authenticated_headers()) as client:
        # Step 1: Consecutive actions on one book: save -> reject
        save_dec = client.post(
            f"/api/recommendations/{cid}/feedback",
            json={"action": "save", "run_id": run_id},
        ).json()
        reject_dec = client.post(
            f"/api/recommendations/{cid}/feedback",
            json={"action": "reject", "run_id": run_id},
        ).json()
        assert save_dec["status"] == "saved"
        assert reject_dec["status"] == "rejected"

        # Out-of-order undo of the older save decision must fail with 409.
        out_of_order = client.post(
            f"/api/recommendations/{cid}/undo",
            json={"decision_id": save_dec["decision_id"]},
        )
        assert out_of_order.status_code == 409
        assert row("SELECT status FROM candidates WHERE id=?", (cid,))["status"] == "rejected"

        # Step 2: LIFO undo #1 (undo reject -> back to saved)
        undo_reject = client.post(
            f"/api/recommendations/{cid}/undo",
            json={"decision_id": reject_dec["decision_id"]},
        )
        assert undo_reject.status_code == 200
        assert undo_reject.json()["status"] == "saved"

        # Outcome must revert to displaced explicit save (label=1.0), not stay 0.0 or vanish.
        eval_after_first_undo = [
            item
            for item in load_rows(database)
            if item["run_id"] == run_id and item["candidate_id"] == cid
        ]
        assert len(eval_after_first_undo) == 1
        assert eval_after_first_undo[0]["label"] == pytest.approx(1.0)
        assert eval_after_first_undo[0]["label_kind"] == "explicit_feedback"

        # Passed archive must no longer include cid while decision_candidates reflects active save (1).
        overview_mid = client.get("/api/overview").json()
        assert cid not in {item["id"] for item in overview_mid["decisions"]}
        assert overview_mid["counts"]["decision_candidates"] == 1
        assert cid not in {item["id"] for item in digest_preview({"max_recommendations": 20})["items"]}

        # Personalization and LLM reranker must reflect active save (not undone reject).
        events_mid = load_interaction_events()
        _, learning_mid = personalize_recommendations([], events_mid)
        assert learning_mid["observed_books"] == 1
        rerank_mid = json.loads(
            build_rerank_prompt(
                [],
                [{"id": 999999, "title": "Probe", "author": "Probe Author", "score": 80.0}],
                interaction_events=events_mid,
            )[1]["content"]
        )
        assert [b["title"] for b in rerank_mid["recent_discovery_saved_books"]] == [target["title"]]
        assert rerank_mid["recent_discovery_rejected_books"] == []
        with connect() as con:
            assert cid not in load_unacted_visible_impression_counts(
                con, window_days=21, now=parsed_now
            )

        # Step 3: LIFO undo #2 (undo save -> back to recommended)
        undo_save = client.post(
            f"/api/recommendations/{cid}/undo",
            json={"decision_id": save_dec["decision_id"]},
        )
        assert undo_save.status_code == 200
        assert undo_save.json()["status"] == "recommended"

        eval_after_second_undo = [
            item
            for item in load_rows(database)
            if item["run_id"] == run_id and item["candidate_id"] == cid
        ]
        assert len(eval_after_second_undo) == 1
        assert eval_after_second_undo[0]["label"] is None
        assert client.get("/api/overview").json()["counts"]["decision_candidates"] == 0

        assert cid in {item["id"] for item in digest_preview({"max_recommendations": 20})["items"]}
        events_end = load_interaction_events()
        _, learning_end = personalize_recommendations([], events_end)
        assert learning_end["observed_books"] == 0
        rerank_end = json.loads(
            build_rerank_prompt(
                [],
                [{"id": 999999, "title": "Probe", "author": "Probe Author", "score": 80.0}],
                interaction_events=events_end,
            )[1]["content"]
        )
        assert rerank_end["recent_discovery_saved_books"] == []
        assert rerank_end["recent_discovery_rejected_books"] == []
        with connect() as con:
            assert (
                load_unacted_visible_impression_counts(con, window_days=21, now=parsed_now).get(cid)
                == 2
            )

        # Step 4: bulk-undo on consecutive decisions for the same book succeeds in LIFO order
        # even when caller passes decision IDs oldest-first.
        b1 = client.post(
            f"/api/recommendations/{bulk_cid}/feedback",
            json={"action": "save", "run_id": run_id},
        ).json()
        b2 = client.post(
            f"/api/recommendations/{bulk_cid}/feedback",
            json={"action": "maybe_later", "defer_until": "2199-01-01", "run_id": run_id},
        ).json()
        bulk_resp = client.post(
            "/api/recommendations/bulk-undo",
            json={
                "decisions": [
                    {"id": bulk_cid, "decision_id": b1["decision_id"]},
                    {"id": bulk_cid, "decision_id": b2["decision_id"]},
                ]
            },
        )
        assert bulk_resp.status_code == 200
        assert bulk_resp.json()["undone"] == 2
        assert row("SELECT status FROM candidates WHERE id=?", (bulk_cid,))["status"] == "recommended"

        # Step 5: An older undo-feedback:* 'save' compensation superseded by a later undo
        # + catalog quality dismissal does not pin candidate embeddings forever.
        sup_save = client.post(
            f"/api/recommendations/{superseded_cid}/feedback",
            json={"action": "save"},
        ).json()
        asyncio.run(score_all())
        assert (
            row(
                "SELECT COUNT(*) count FROM embeddings WHERE entity_type='candidate' AND entity_id=?",
                (superseded_cid,),
            )["count"]
            == 1
        )
        sup_rej1 = client.post(
            f"/api/recommendations/{superseded_cid}/feedback",
            json={"action": "reject"},
        ).json()
        assert client.post(
            f"/api/recommendations/{superseded_cid}/undo",
            json={"decision_id": sup_rej1["decision_id"]},
        ).status_code == 200
        # Undo the original save too, then dismiss candidate via catalog quality:
        # undo-feedback:{sup_rej1} ('save') was superseded by undo-feedback:{sup_save} ('restore').
        assert client.post(
            f"/api/recommendations/{superseded_cid}/undo",
            json={"decision_id": sup_save["decision_id"]},
        ).status_code == 200

    with transaction() as con:
        con.execute(
            "UPDATE candidates SET status='rejected' WHERE id=?",
            (superseded_cid,),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='rejected' WHERE candidate_id=?",
            (superseded_cid,),
        )

    pruned = prune_stale_and_dismissed_embeddings()
    assert pruned["removed_dismissed"] >= 1
    assert (
        row(
            "SELECT COUNT(*) count FROM embeddings WHERE entity_type='candidate' AND entity_id=?",
            (superseded_cid,),
        )["count"]
        == 0
    )
    _, final_run_id = tracked_recommendations()
    assert verify_decision_evidence_replay_clean(final_run_id)

def test_undo_compensation_events_have_lowest_per_work_precedence_in_personalization_and_reranker():
    from afterword_engine.interaction_personalization import _latest_observations
    from afterword_engine.llm_reranker import build_rerank_prompt

    synthetic_events = [
        # Work 1: 1-star read followed by a newer synthetic undo-feedback save on the same work
        {
            "id": 10,
            "event_key": "read:00000001",
            "candidate_id": 101,
            "title": "Disliked Work",
            "author": "Author One",
            "event_type": "read",
            "value": 1.0,
            "occurred_at": "2026-10-01T10:00:00Z",
        },
        {
            "id": 25,
            "event_key": "undo-feedback:99",
            "candidate_id": 101,
            "title": "Disliked Work",
            "author": "Author One",
            "event_type": "save",
            "value": None,
            "occurred_at": "2026-10-05T10:00:00Z",
        },
        # Work 2: Edition A active reject followed by a newer synthetic undo-feedback save on Edition B
        {
            "id": 12,
            "event_key": "feedback:50",
            "candidate_id": 201,
            "title": "Multi Edition Novel",
            "author": "Author Two",
            "event_type": "reject",
            "value": None,
            "occurred_at": "2026-10-02T10:00:00Z",
        },
        {
            "id": 30,
            "event_key": "undo-feedback:88",
            "candidate_id": 202,
            "title": "Multi Edition Novel",
            "author": "Author Two",
            "event_type": "save",
            "value": None,
            "occurred_at": "2026-10-06T10:00:00Z",
        },
    ]

    from datetime import UTC, datetime

    observations = {
        obs["candidate_id"]: obs["label"]
        for obs in _latest_observations(
            synthetic_events, now=datetime(2026, 10, 10, tzinfo=UTC)
        )
    }
    assert observations == {
        101: 0.0,
        201: 0.0,
    }

    rerank_payload = json.loads(
        build_rerank_prompt(
            [],
            [{"id": 999, "title": "Candidate", "author": "Writer", "score": 80.0}],
            interaction_events=synthetic_events,
        )[1]["content"]
    )
    assert [b["title"] for b in rerank_payload["rated_reads_disliked"]] == ["Disliked Work"]
    assert [b["title"] for b in rerank_payload["recent_discovery_rejected_books"]] == [
        "Multi Edition Novel"
    ]
    assert rerank_payload["recent_discovery_saved_books"] == []

def test_single_and_bulk_undo_of_restore_and_maybe_later_restore_outcomes_and_evaluation_rows(
    database,
):
    from afterword_engine.evaluation import load_rows

    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE is_default=1 LIMIT 1"
        ).fetchone()[0]
        extra_id = con.execute(
            "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
            "VALUES('Extra Undo Book','Extra Undo Author',88.0,'recommended',?,'extra-undo-book')",
            (source_id,),
        ).lastrowid
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',metadata_confidence=0.9 "
            "WHERE candidate_id=?",
            (extra_id,),
        )

    recommendations, run_id = tracked_recommendations()
    cand_save_restore = recommendations[0]["id"]
    cand_reject_defer = recommendations[1]["id"]
    cand_bulk_save = recommendations[2]["id"]
    cand_bulk_reject = recommendations[3]["id"]
    cand_unlinked = recommendations[4]["id"]

    with TestClient(app, headers=authenticated_headers()) as client:
        # Initial explicit feedback decisions (4 run-linked at 0.8 confidence, 1 unlinked at 0.5 confidence)
        client.post(
            f"/api/recommendations/{cand_save_restore}/feedback",
            json={"action": "save", "run_id": run_id},
        )
        client.post(
            f"/api/recommendations/{cand_reject_defer}/feedback",
            json={"action": "reject", "run_id": run_id},
        )
        client.post(
            "/api/recommendations/bulk-feedback",
            json={"ids": [cand_bulk_save], "action": "save", "run_id": run_id},
        )
        client.post(
            "/api/recommendations/bulk-feedback",
            json={"ids": [cand_bulk_reject], "action": "reject", "run_id": run_id},
        )
        client.post(
            f"/api/recommendations/{cand_unlinked}/feedback",
            json={"action": "save"},
        )

        # Displace all 5 explicit outcomes via single and bulk restore / maybe_later
        single_restore = client.post(
            f"/api/recommendations/{cand_save_restore}/feedback",
            json={"action": "restore"},
        ).json()
        single_defer = client.post(
            f"/api/recommendations/{cand_reject_defer}/feedback",
            json={"action": "maybe_later", "defer_until": "2199-01-01"},
        ).json()
        bulk_restore = client.post(
            "/api/recommendations/bulk-feedback",
            json={"ids": [cand_bulk_save, cand_unlinked], "action": "restore"},
        )
        assert bulk_restore.status_code == 200
        bulk_restore_data = bulk_restore.json()
        defer_for_bulk_undo = client.post(
            f"/api/recommendations/{cand_bulk_reject}/feedback",
            json={"action": "maybe_later", "defer_until": "2199-01-01"},
        )
        assert defer_for_bulk_undo.status_code == 200
        defer_for_bulk_undo_data = defer_for_bulk_undo.json()

        eval_cleared = {
            item["candidate_id"]: item
            for item in load_rows(database)
            if item["run_id"] == run_id
        }
        for cid in (
            cand_save_restore,
            cand_reject_defer,
            cand_bulk_save,
            cand_bulk_reject,
            cand_unlinked,
        ):
            assert eval_cleared[cid]["label"] is None

        # Undo all 5 via single undo and bulk-undo
        assert (
            client.post(
                f"/api/recommendations/{cand_save_restore}/undo",
                json={"decision_id": single_restore["decision_id"]},
            ).status_code
            == 200
        )
        assert (
            client.post(
                f"/api/recommendations/{cand_reject_defer}/undo",
                json={"decision_id": single_defer["decision_id"]},
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/api/recommendations/bulk-undo",
                json={
                    "decisions": [
                        *bulk_restore_data["decisions"],
                        {
                            "id": cand_bulk_reject,
                            "decision_id": defer_for_bulk_undo_data["decision_id"],
                        },
                    ]
                },
            ).status_code
            == 200
        )

        # Multi-step check: rejecting cand_save_restore and immediately undoing does not duplicate its restored outcome.
        transient_reject = client.post(
            f"/api/recommendations/{cand_save_restore}/feedback",
            json={"action": "reject", "run_id": run_id},
        ).json()
        assert (
            client.post(
                f"/api/recommendations/{cand_save_restore}/undo",
                json={"decision_id": transient_reject["decision_id"]},
            ).status_code
            == 200
        )

    assert (
        row(
            "SELECT COUNT(*) count FROM recommendation_outcomes "
            "WHERE label_kind='explicit_feedback' AND event_id IN ("
            "SELECT id FROM recommendation_events WHERE candidate_id=?)",
            (cand_save_restore,),
        )["count"]
        == 1
    )

    eval_restored = {
        item["candidate_id"]: item
        for item in load_rows(database)
        if item["run_id"] == run_id
    }
    assert eval_restored[cand_save_restore]["label"] == 1.0
    assert eval_restored[cand_save_restore]["confidence"] == 0.8
    assert eval_restored[cand_save_restore]["label_kind"] == "explicit_feedback"
    assert eval_restored[cand_reject_defer]["label"] == 0.0
    assert eval_restored[cand_reject_defer]["confidence"] == 0.8
    assert eval_restored[cand_bulk_save]["label"] == 1.0
    assert eval_restored[cand_bulk_save]["confidence"] == 0.8
    assert eval_restored[cand_bulk_reject]["label"] == 0.0
    assert eval_restored[cand_bulk_reject]["confidence"] == 0.8
    assert eval_restored[cand_unlinked]["label"] == 1.0
    assert eval_restored[cand_unlinked]["confidence"] == 0.5

    with connect() as con:
        evidence = load_decision_evidence(con, run_id)
        outcomes_by_cid = {
            item["candidate_id"]: item for item in evidence["outcomes"]
        }
        assert set(outcomes_by_cid) == {
            cand_save_restore,
            cand_reject_defer,
            cand_bulk_save,
            cand_bulk_reject,
        }
        assert outcomes_by_cid[cand_save_restore]["label"] == 1.0
        assert outcomes_by_cid[cand_save_restore]["confidence"] == 0.8
        assert outcomes_by_cid[cand_reject_defer]["label"] == 0.0
        assert outcomes_by_cid[cand_reject_defer]["confidence"] == 0.8
        assert (
            con.execute(
                "SELECT used_bytes FROM recommendation_evidence_budget WHERE id=1"
            ).fetchone()["used_bytes"]
            == _expected_evidence_budget(con)
        )

def test_undo_on_imported_and_rated_shortlist_cards_preserves_acquisition_weight_decay_and_visibility(
    database,
):
    from datetime import UTC, datetime, timedelta
    from afterword_engine.interaction_personalization import _latest_observations

    now_ref = datetime(2026, 11, 20, 12, tzinfo=UTC)
    two_years_ago = (now_ref - timedelta(days=730)).isoformat()

    recommendations, run_id = tracked_recommendations()
    cand_imported = recommendations[0]
    cand_legacy_imported = recommendations[1]
    cand_rated_one = recommendations[2]
    cand_rated_five = recommendations[3]

    with transaction() as con:
        con.execute(
            "UPDATE candidates SET status='imported', genres=? WHERE id IN (?,?)",
            (json.dumps(["Space opera"]), cand_imported["id"], cand_legacy_imported["id"]),
        )
        con.execute(
            "UPDATE candidates SET genres=? WHERE id=?",
            (json.dumps(["Noir"]), cand_rated_one["id"]),
        )
        con.execute(
            "UPDATE candidates SET genres=? WHERE id=?",
            (json.dumps(["Solarpunk"]), cand_rated_five["id"]),
        )
        con.execute(
            "UPDATE recommendation_impressions SET presented_at='2024-01-01T00:00:00+00:00' "
            "WHERE run_id=?",
            (run_id,),
        )
        record_event_in_connection(
            con,
            event_key=f"librarr-import:{cand_imported['id']}",
            candidate_id=cand_imported["id"],
            event_type="librarr_import",
            run_id=run_id,
            source="librarr",
            occurred_at=two_years_ago,
            label=1.0,
            label_kind="librarr_import",
            confidence=0.7,
        )

    with TestClient(app, headers=authenticated_headers()) as client:
        # Shortlist cand_rated_one and cand_rated_five, then record 1-star and 5-star attributed reads
        client.post(
            f"/api/recommendations/{cand_rated_one['id']}/feedback",
            json={"action": "save", "run_id": run_id},
        )
        client.post(
            f"/api/recommendations/{cand_rated_five['id']}/feedback",
            json={"action": "save", "run_id": run_id},
        )
        with transaction() as con:
            con.execute(
                "UPDATE recommendation_events SET occurred_at='2026-09-01T00:00:00+00:00' "
                "WHERE candidate_id IN (?,?) AND event_type='save'",
                (cand_rated_one["id"], cand_rated_five["id"]),
            )
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) VALUES(?,?,?,?,?)",
                (cand_rated_one["title"], cand_rated_one["author"], 1, "2026-10-01", "goodreads_csv"),
            )
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) VALUES(?,?,?,?,?)",
                (cand_rated_five["title"], cand_rated_five["author"], 5, "2026-10-02", "goodreads_csv"),
            )
        assert attribute_read_outcomes()["reads_attributed"] >= 2

        # Accidental pass on imported + legacy_imported, and accidental pass/restore on rated shortlist cards
        imp_pass = client.post(
            f"/api/recommendations/{cand_imported['id']}/feedback",
            json={"action": "reject", "run_id": run_id},
        ).json()
        legacy_imp_pass = client.post(
            f"/api/recommendations/{cand_legacy_imported['id']}/feedback",
            json={"action": "reject"},
        ).json()
        rated_bulk = client.post(
            "/api/recommendations/bulk-feedback",
            json={"ids": [cand_rated_one["id"], cand_rated_five["id"]], "action": "reject", "run_id": run_id},
        ).json()

        assert (
            client.post(
                f"/api/recommendations/{cand_imported['id']}/undo",
                json={"decision_id": imp_pass["decision_id"]},
            ).status_code
            == 200
        )
        assert (
            client.post(
                f"/api/recommendations/{cand_legacy_imported['id']}/undo",
                json={"decision_id": legacy_imp_pass["decision_id"]},
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/api/recommendations/bulk-undo",
                json={"decisions": rated_bulk["decisions"]},
            ).status_code
            == 200
        )

    assert row("SELECT status FROM candidates WHERE id=?", (cand_imported["id"],))["status"] == "imported"
    assert row("SELECT status FROM candidates WHERE id=?", (cand_legacy_imported["id"],))["status"] == "imported"
    assert row("SELECT status FROM candidates WHERE id=?", (cand_rated_one["id"],))["status"] == "saved"
    assert row("SELECT status FROM candidates WHERE id=?", (cand_rated_five["id"],))["status"] == "saved"
    assert (
        row(
            "SELECT COUNT(*) count FROM recommendation_outcomes "
            "WHERE label_kind='explicit_feedback' AND event_id IN ("
            "SELECT id FROM recommendation_events WHERE candidate_id IN (?,?))",
            (cand_imported["id"], cand_legacy_imported["id"]),
        )["count"]
        == 0
    )
    imported_outcomes = rows(
        "SELECT label,label_kind,confidence FROM recommendation_outcomes "
        "WHERE event_id IN (SELECT id FROM recommendation_events WHERE candidate_id=?)",
        (cand_imported["id"],),
    )
    assert imported_outcomes == [
        {"label": 1.0, "label_kind": "librarr_import", "confidence": 0.7}
    ]

    shortlist_ids = {item["id"] for item in recommendation_list(status="saved", limit=None)}
    assert {
        cand_imported["id"],
        cand_legacy_imported["id"],
    } <= shortlist_ids
    assert {
        cand_rated_one["id"],
        cand_rated_five["id"],
    }.isdisjoint(shortlist_ids)

    obs_by_cid = {
        item["candidate_id"]: item
        for item in _latest_observations(load_interaction_events(), now=now_ref)
    }
    assert obs_by_cid[cand_imported["id"]]["reliability"] == 0.70
    assert abs(obs_by_cid[cand_imported["id"]]["weight"] - 0.35) < 1e-6
    assert obs_by_cid[cand_legacy_imported["id"]]["reliability"] == 0.70
    assert obs_by_cid[cand_rated_one["id"]]["label"] == 0.0
    assert obs_by_cid[cand_rated_one["id"]]["reliability"] == 1.0
    assert obs_by_cid[cand_rated_five["id"]]["label"] == 1.0
    assert obs_by_cid[cand_rated_five["id"]]["reliability"] == 1.0

def test_successive_decisions_enforce_lifo_undo_order_bulk_sorting_and_profile_isolation(database):
    from datetime import UTC, datetime
    from afterword_engine import profiles
    from afterword_engine.evaluation import load_rows
    from afterword_engine.interaction_personalization import _latest_observations
    from afterword_engine.tenancy import profile_scope

    now_ref = datetime(2026, 11, 1, tzinfo=UTC)
    recommendations, run_id = tracked_recommendations()
    cand_chain = recommendations[0]["id"]
    cand_bulk_a = recommendations[1]["id"]
    cand_bulk_b = recommendations[2]["id"]

    with TestClient(app, headers=authenticated_headers()) as client:
        # 4-step successive decision chain on one book:
        # recommended -> save (0.8) -> reject (0.5) -> maybe_later -> restore
        d1 = client.post(
            f"/api/recommendations/{cand_chain}/feedback",
            json={"action": "save", "run_id": run_id},
        ).json()["decision_id"]
        d2 = client.post(
            f"/api/recommendations/{cand_chain}/feedback",
            json={"action": "reject"},
        ).json()["decision_id"]
        d3 = client.post(
            f"/api/recommendations/{cand_chain}/feedback",
            json={"action": "maybe_later", "defer_until": "2199-01-01"},
        ).json()["decision_id"]
        d4 = client.post(
            f"/api/recommendations/{cand_chain}/feedback",
            json={"action": "restore"},
        ).json()["decision_id"]

        # Out-of-order single undos must be rejected with 409 without mutating state.
        for stale_id in (d1, d2, d3):
            resp = client.post(
                f"/api/recommendations/{cand_chain}/undo",
                json={"decision_id": stale_id},
            )
            assert resp.status_code == 409

        # Unwind d4 (restore -> maybe_later): neutral observation, zero shortlist outcomes.
        u4 = client.post(
            f"/api/recommendations/{cand_chain}/undo",
            json={"decision_id": d4},
        )
        assert u4.status_code == 200
        assert u4.json()["status"] == "maybe_later"
        # Duplicate undo of d4 must fail with 409.
        assert (
            client.post(
                f"/api/recommendations/{cand_chain}/undo",
                json={"decision_id": d4},
            ).status_code
            == 409
        )
        assert (
            row(
                "SELECT COUNT(*) count FROM recommendation_outcomes "
                "WHERE event_id IN (SELECT id FROM recommendation_events WHERE candidate_id=?)",
                (cand_chain,),
            )["count"]
            == 0
        )

        # Unwind d3 (maybe_later -> rejected): restores d2's unlinked 0.5 explicit_feedback outcome.
        u3 = client.post(
            f"/api/recommendations/{cand_chain}/undo",
            json={"decision_id": d3},
        )
        assert u3.status_code == 200
        assert u3.json()["status"] == "rejected"
        assert rows(
            "SELECT label,label_kind,confidence FROM recommendation_outcomes "
            "WHERE event_id IN (SELECT id FROM recommendation_events WHERE candidate_id=?)",
            (cand_chain,),
        ) == [{"label": 0.0, "label_kind": "explicit_feedback", "confidence": 0.5}]
        obs_after_u3 = {
            item["candidate_id"]: item
            for item in _latest_observations(load_interaction_events(), now=now_ref)
        }
        assert obs_after_u3[cand_chain]["label"] == 0.0

        # Unwind d2 (reject -> saved): clears 0.5 reject outcome and restores d1's run-linked 0.8 save outcome.
        u2 = client.post(
            f"/api/recommendations/{cand_chain}/undo",
            json={"decision_id": d2},
        )
        assert u2.status_code == 200
        assert u2.json()["status"] == "saved"
        assert rows(
            "SELECT label,label_kind,confidence FROM recommendation_outcomes "
            "WHERE event_id IN (SELECT id FROM recommendation_events WHERE candidate_id=?)",
            (cand_chain,),
        ) == [{"label": 1.0, "label_kind": "explicit_feedback", "confidence": 0.8}]
        obs_after_u2 = {
            item["candidate_id"]: item
            for item in _latest_observations(load_interaction_events(), now=now_ref)
        }
        assert obs_after_u2[cand_chain]["label"] == 1.0

        # New decision after partial unwind (saved -> maybe_later), then LIFO unwind maybe_later and d1!
        d5 = client.post(
            f"/api/recommendations/{cand_chain}/feedback",
            json={"action": "maybe_later", "defer_until": "2199-01-01"},
        ).json()["decision_id"]
        assert (
            client.post(
                f"/api/recommendations/{cand_chain}/undo",
                json={"decision_id": d1},
            ).status_code
            == 409
        )
        assert (
            client.post(
                f"/api/recommendations/{cand_chain}/undo",
                json={"decision_id": d5},
            ).status_code
            == 200
        )
        u1 = client.post(
            f"/api/recommendations/{cand_chain}/undo",
            json={"decision_id": d1},
        )
        assert u1.status_code == 200
        assert u1.json()["status"] == "recommended"
        assert (
            row(
                "SELECT COUNT(*) count FROM recommendation_outcomes "
                "WHERE event_id IN (SELECT id FROM recommendation_events WHERE candidate_id=?)",
                (cand_chain,),
            )["count"]
            == 0
        )
        obs_after_u1 = {
            item["candidate_id"]: item
            for item in _latest_observations(load_interaction_events(), now=now_ref)
        }
        assert cand_chain not in obs_after_u1
        assert all(r["candidate_id"] != cand_chain or r["label"] is None for r in load_rows(database))

        # Bulk-undo with oldest-first caller order across two multi-step books unwinds LIFO per book.
        client.post(
            f"/api/recommendations/{cand_bulk_a}/feedback",
            json={"action": "save", "run_id": run_id},
        ).json()["decision_id"]
        ba2 = client.post(
            f"/api/recommendations/{cand_bulk_a}/feedback",
            json={"action": "reject"},
        ).json()["decision_id"]
        ba3 = client.post(
            f"/api/recommendations/{cand_bulk_a}/feedback",
            json={"action": "maybe_later", "defer_until": "2199-01-01"},
        ).json()["decision_id"]
        bb1 = client.post(
            f"/api/recommendations/{cand_bulk_b}/feedback",
            json={"action": "reject", "run_id": run_id},
        ).json()["decision_id"]
        bb2 = client.post(
            f"/api/recommendations/{cand_bulk_b}/feedback",
            json={"action": "restore"},
        ).json()["decision_id"]

        # Supply oldest-first for cand_bulk_a (ba2, ba3) while keeping ba1 active -> unwinds back to saved!
        bulk_resp = client.post(
            "/api/recommendations/bulk-undo",
            json={
                "decisions": [
                    {"id": cand_bulk_a, "decision_id": ba2},
                    {"id": cand_bulk_b, "decision_id": bb1},
                    {"id": cand_bulk_a, "decision_id": ba3},
                    {"id": cand_bulk_b, "decision_id": bb2},
                ]
            },
        )
        assert bulk_resp.status_code == 200
        assert row("SELECT status FROM candidates WHERE id=?", (cand_bulk_a,))["status"] == "saved"
        assert row("SELECT status FROM candidates WHERE id=?", (cand_bulk_b,))["status"] == "recommended"
        assert rows(
            "SELECT label,confidence FROM recommendation_outcomes "
            "WHERE event_id IN (SELECT id FROM recommendation_events WHERE candidate_id=?)",
            (cand_bulk_a,),
        ) == [{"label": 1.0, "confidence": 0.8}]

    # Profile-local isolation: overlapping candidate/decision IDs on a second profile never interfere.
    second_account = profiles.create_account(
        "second-reader", "test-password-with-sufficient-length", role="user"
    )
    profiles.update_password(second_account["id"], "test-password-with-sufficient-length")
    second_session, _ = profiles.create_session(second_account["id"])
    second_headers = {"x-bookward-session": second_session}
    with profile_scope(second_account["profile_id"]):
        initialize()
        with transaction() as con2:
            src2 = con2.execute("SELECT id FROM sources LIMIT 1").fetchone()[0]
            p2_cand = con2.execute(
                "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
                "VALUES('Profile Two Book','Profile Two Author',88,'recommended',?,'p2-book')",
                (src2,),
            ).lastrowid
            con2.execute(
                "UPDATE candidate_quality SET quality_status='accepted' WHERE candidate_id=?",
                (p2_cand,),
            )

    with TestClient(app, headers=second_headers) as client2:
        p2_save = client2.post(
            f"/api/recommendations/{p2_cand}/feedback",
            json={"action": "save"},
        ).json()["decision_id"]
        p2_reject = client2.post(
            f"/api/recommendations/{p2_cand}/feedback",
            json={"action": "reject"},
        ).json()["decision_id"]
        assert (
            client2.post(
                f"/api/recommendations/{p2_cand}/undo",
                json={"decision_id": p2_reject},
            ).status_code
            == 200
        )
        assert (
            client2.post(
                f"/api/recommendations/{p2_cand}/undo",
                json={"decision_id": p2_save},
            ).status_code
            == 200
        )

    # Profile 1's cand_bulk_a remains untouched in 'saved' state.
    assert row("SELECT status FROM candidates WHERE id=?", (cand_bulk_a,))["status"] == "saved"

def test_later_outcome_updates_and_later_reads_keep_outcomes_and_evidence_consistent(database):
    import numpy as np
    from afterword_engine.evaluation import load_rows, signal_diagnostics
    from afterword_engine.main import _record_librarr_import_in_connection

    vec = np.asarray([0.8, 0.2], dtype=np.float32)
    with transaction() as con:
        source_id = con.execute("SELECT id FROM sources WHERE is_default=1 LIMIT 1").fetchone()[0]
        con.execute("UPDATE candidates SET status='excluded'")
        cands = []
        for idx, title in enumerate(
            ("Save Then Reject", "Reject Then Save", "Imported Lifecycle", "Reject Then Import"),
            start=1,
        ):
            cid = con.execute(
                "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
                "VALUES(?,?,?,'recommended',?,?)",
                (title, f"Author {idx}", 95.0 - idx, source_id, f"later-outcome-{idx}"),
            ).lastrowid
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted' WHERE candidate_id=?",
                (cid,),
            )
            item = dict(con.execute("SELECT * FROM candidates WHERE id=?", (cid,)).fetchone())
            cands.append(item)
        evidence = build_decision_evidence(
            con,
            base_pool=cands,
            personalized_pool=cands,
            final_pool=cands,
            interaction_events=[],
            cached_vectors={item["id"]: vec for item in cands},
            ranking_metadata={"applied": False},
            discovery_slate_metadata={"applied": False},
            request_context={"status": "recommended", "limit": 10, "offset": 0},
        )
    run_id = create_recommendation_run(cands, decision_evidence=evidence)
    for item in cands:
        _set_candidate_exposure_time(item["id"], run_id, "2026-03-01T10:00:00+00:00")

    c_save_reject, c_reject_save, c_imported, c_reject_import = [item["id"] for item in cands]

    with TestClient(app, headers=authenticated_headers()) as client:
        # 1. save (run-linked 0.8) -> later reject (unlinked 0.5): superseded 1.0 @ 0.8 must not mask 0.0 @ 0.5!
        client.post(
            f"/api/recommendations/{c_save_reject}/feedback",
            json={"action": "save", "run_id": run_id},
        )
        flip_to_reject = client.post(
            f"/api/recommendations/{c_save_reject}/feedback",
            json={"action": "reject"},
        ).json()["decision_id"]

        # 2. reject (run-linked 0.8) -> later save (unlinked 0.5): superseded 0.0 @ 0.8 must not tie/mask 1.0 @ 0.5!
        client.post(
            f"/api/recommendations/{c_reject_save}/feedback",
            json={"action": "reject", "run_id": run_id},
        )
        flip_to_save = client.post(
            f"/api/recommendations/{c_reject_save}/feedback",
            json={"action": "save"},
        ).json()["decision_id"]

        # 3. imported (0.7) -> reject (0.5) -> maybe_later -> undo -> undo
        with transaction() as con:
            con.execute("UPDATE candidates SET status='imported' WHERE id=?", (c_imported,))
            _record_librarr_import_in_connection(con, c_imported, run_id=run_id)
        imp_reject = client.post(
            f"/api/recommendations/{c_imported}/feedback",
            json={"action": "reject"},
        ).json()["decision_id"]

        # 4. reject (0.8) -> librarr_import (0.7): clears negative explicit_feedback outcome
        client.post(
            f"/api/recommendations/{c_reject_import}/feedback",
            json={"action": "reject", "run_id": run_id},
        )
        with transaction() as con:
            con.execute("UPDATE candidates SET status='imported' WHERE id=?", (c_reject_import,))
            _record_librarr_import_in_connection(con, c_reject_import, run_id=run_id)

        eval_rows = load_rows(database)
        by_cid = {r["candidate_id"]: r for r in eval_rows}
        diag = signal_diagnostics(eval_rows)
        with connect() as con:
            archived = load_decision_evidence(con, run_id)

        assert by_cid[c_save_reject]["label"] == 0.0
        assert by_cid[c_save_reject]["label_kind"] == "explicit_feedback"
        assert by_cid[c_reject_save]["label"] == 1.0
        assert by_cid[c_reject_save]["label_kind"] == "explicit_feedback"
        assert by_cid[c_imported]["label"] == 0.0
        assert by_cid[c_imported]["label_kind"] == "explicit_feedback"
        assert by_cid[c_reject_import]["label"] == 1.0
        assert by_cid[c_reject_import]["label_kind"] == "librarr_import"
        assert diag["shortlist_intent"]["positive_impressions"] == 2
        assert diag["shortlist_intent"]["negative_impressions"] == 2
        assert [o["candidate_id"] for o in archived["outcomes"]] == [c_reject_import]
        assert any(e["revision"] >= 2 for e in archived["events"])

        # Defer imported candidate, then LIFO unwind maybe_later -> rejected (0.5) -> imported (0.7)
        imp_defer = client.post(
            f"/api/recommendations/{c_imported}/feedback",
            json={"action": "maybe_later", "defer_until": "2199-01-01"},
        ).json()["decision_id"]
        assert {r["candidate_id"]: r for r in load_rows(database)}[c_imported]["label"] is None
        assert (
            client.post(
                f"/api/recommendations/{c_imported}/undo",
                json={"decision_id": imp_defer},
            ).status_code
            == 200
        )
        assert {r["candidate_id"]: r for r in load_rows(database)}[c_imported]["label"] == 0.0
        assert (
            client.post(
                f"/api/recommendations/{c_imported}/undo",
                json={"decision_id": imp_reject},
            ).status_code
            == 200
        )
        restored_imp = {r["candidate_id"]: r for r in load_rows(database)}[c_imported]
        assert restored_imp["label"] == 1.0
        assert restored_imp["label_kind"] == "librarr_import"

        # Undo flip_to_reject and flip_to_save: restores original 0.8 outcomes!
        assert (
            client.post(
                f"/api/recommendations/{c_save_reject}/undo",
                json={"decision_id": flip_to_reject},
            ).status_code
            == 200
        )
        assert (
            client.post(
                f"/api/recommendations/{c_reject_save}/undo",
                json={"decision_id": flip_to_save},
            ).status_code
            == 200
        )
        restored_rows = {r["candidate_id"]: r for r in load_rows(database)}
        assert restored_rows[c_save_reject]["label"] == 1.0
        assert restored_rows[c_reject_save]["label"] == 0.0

        # Later read lifecycle on c_save_reject: mark read (unrated) -> rate 5 -> rate 1 -> pre-exposure date!
        read_resp = client.post(f"/api/recommendations/{c_save_reject}/read", json={})
        assert read_resp.status_code == 200
        read_id = row(
            "SELECT id FROM reads WHERE title=? AND author=?",
            (cands[0]["title"], cands[0]["author"]),
        )["id"]
        after_unrated = {r["candidate_id"]: r for r in load_rows(database)}[c_save_reject]
        assert after_unrated["label_kind"] == "completed_unrated"
        assert after_unrated["label"] == pytest.approx(0.75)

        assert (
            client.put(
                f"/api/reading-history/{read_id}",
                json={"rating": 5, "read_at": "2026-03-10"},
            ).status_code
            == 200
        )
        after_five = {r["candidate_id"]: r for r in load_rows(database)}[c_save_reject]
        assert after_five["label_kind"] == "rating_positive"
        assert after_five["label"] == pytest.approx(1.0)

        assert (
            client.put(
                f"/api/reading-history/{read_id}",
                json={"rating": 1, "read_at": "2026-03-10"},
            ).status_code
            == 200
        )
        after_one = {r["candidate_id"]: r for r in load_rows(database)}[c_save_reject]
        assert after_one["label_kind"] == "rating_negative"
        assert after_one["label"] == pytest.approx(0.0)

        # Shift completion date strictly before exposure: read outcome is retracted,
        # falling back cleanly to the restored explicit_feedback save (1.0), NOT the undone reject!
        assert (
            client.put(
                f"/api/reading-history/{read_id}",
                json={"rating": 1, "read_at": "2025-01-01"},
            ).status_code
            == 200
        )
        after_pre_exposure = {r["candidate_id"]: r for r in load_rows(database)}[c_save_reject]
        assert after_pre_exposure["label_kind"] == "explicit_feedback"
        assert after_pre_exposure["label"] == pytest.approx(1.0)

def test_reads_from_existing_event_history_honor_reversals_and_read_precedence(database):
    from datetime import UTC, datetime
    from afterword_engine.event_reversals import (
        filter_active_embedding_signal_events,
        filter_active_interaction_events,
    )
    from afterword_engine.interaction_personalization import _latest_observations
    from afterword_engine.llm_reranker import build_rerank_prompt

    now_ref = datetime(2026, 11, 10, tzinfo=UTC)
    with transaction() as con:
        source_id = con.execute("SELECT id FROM sources WHERE is_default=1 LIMIT 1").fetchone()[0]
        con.execute("DELETE FROM recommendation_events")
        con.execute("DELETE FROM feedback")
        con.execute("DELETE FROM reads")
        con.execute("UPDATE candidates SET status='excluded'")

        cids = {}
        for key, title, author, genre in (
            ("undone_only", "Undone Pass Novel", "Writer One", "Cyberpunk"),
            ("active_empty_marker", "Empty Marker Save", "Writer Two", "Solarpunk"),
            ("legacy_fb_only", "Legacy Feedback Reject", "Writer Three", "Gothic"),
            ("read_over_save", "Saved Then Disliked Read", "Writer Four", "Thriller"),
            ("unwound_chain", "Unwound Multi Chain", "Writer Five", "Space Opera"),
        ):
            cid = con.execute(
                "INSERT INTO candidates(title,author,score,status,source_id,genres,normalized_key) "
                "VALUES(?,?,85,'recommended',?,?,?)",
                (title, author, source_id, json.dumps([genre]), f"hist-{key}"),
            ).lastrowid
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted' WHERE candidate_id=?",
                (cid,),
            )
            cids[key] = cid

        # 1. Undone feedback:1 on undone_only + neutral restore compensation
        con.execute(
            "INSERT INTO feedback(id,candidate_id,action,previous_status,created_at,undone_at) "
            "VALUES(1,?,'reject','recommended','2026-10-01T10:00:00Z','2026-10-01T10:05:00Z')",
            (cids["undone_only"],),
        )
        con.execute(
            "INSERT INTO recommendation_events(event_key,candidate_id,event_type,source,occurred_at) "
            "VALUES('feedback:1',?,'reject','ui','2026-10-01T10:00:00Z')",
            (cids["undone_only"],),
        )
        con.execute(
            "INSERT INTO recommendation_events(event_key,candidate_id,event_type,source,occurred_at) "
            "VALUES('undo-feedback:1',?,'restore','ui_undo','2026-10-01T10:05:00Z')",
            (cids["undone_only"],),
        )

        # 2. Active feedback with empty-string undone_at=''
        con.execute(
            "INSERT INTO feedback(id,candidate_id,action,previous_status,created_at,undone_at) "
            "VALUES(2,?,'save','recommended','2026-10-02T10:00:00Z','')",
            (cids["active_empty_marker"],),
        )
        con.execute(
            "INSERT INTO recommendation_events(event_key,candidate_id,event_type,source,occurred_at) "
            "VALUES('feedback:2',?,'save','ui','2026-10-02T10:00:00Z')",
            (cids["active_empty_marker"],),
        )

        # 3. Legacy feedback row without recommendation_events counterpart (plus an undone legacy row)
        con.execute(
            "INSERT INTO feedback(id,candidate_id,action,previous_status,created_at,undone_at) "
            "VALUES(3,?,'reject','recommended','2026-10-03T10:00:00Z',NULL)",
            (cids["legacy_fb_only"],),
        )
        con.execute(
            "INSERT INTO feedback(id,candidate_id,action,previous_status,created_at,undone_at) "
            "VALUES(4,?,'save','rejected','2026-10-03T11:00:00Z','2026-10-03T11:05:00Z')",
            (cids["legacy_fb_only"],),
        )

        # 4. Existing history with active save + later 1-star read event + newer undo compensation on read_over_save
        con.execute(
            "INSERT INTO feedback(id,candidate_id,action,previous_status,created_at,undone_at) "
            "VALUES(5,?,'save','recommended','2026-10-04T10:00:00Z',NULL)",
            (cids["read_over_save"],),
        )
        con.execute(
            "INSERT INTO recommendation_events(event_key,candidate_id,event_type,source,occurred_at) "
            "VALUES('feedback:5',?,'save','ui','2026-10-04T10:00:00Z')",
            (cids["read_over_save"],),
        )
        con.execute(
            "INSERT INTO recommendation_events(event_key,candidate_id,event_type,value,source,occurred_at) "
            "VALUES('read:00000099',?,'read',1.0,'read_import','2026-10-06T10:00:00Z')",
            (cids["read_over_save"],),
        )
        con.execute(
            "INSERT INTO recommendation_events(event_key,candidate_id,event_type,source,occurred_at) "
            "VALUES('undo-feedback:99',?,'save','ui_undo','2026-10-07T10:00:00Z')",
            (cids["read_over_save"],),
        )

        # 5. Multi-step chain completely unwound (feedback:6 save undone, feedback:7 reject undone -> undo-feedback:7 save -> undo-feedback:6 restore)
        con.execute(
            "INSERT INTO feedback(id,candidate_id,action,previous_status,created_at,undone_at) "
            "VALUES(6,?,'save','recommended','2026-10-05T10:00:00Z','2026-10-05T10:20:00Z')",
            (cids["unwound_chain"],),
        )
        con.execute(
            "INSERT INTO feedback(id,candidate_id,action,previous_status,created_at,undone_at) "
            "VALUES(7,?,'reject','saved','2026-10-05T10:10:00Z','2026-10-05T10:15:00Z')",
            (cids["unwound_chain"],),
        )
        con.execute(
            "INSERT INTO recommendation_events(event_key,candidate_id,event_type,source,occurred_at) "
            "VALUES('feedback:6',?,'save','ui','2026-10-05T10:00:00Z')",
            (cids["unwound_chain"],),
        )
        con.execute(
            "INSERT INTO recommendation_events(event_key,candidate_id,event_type,source,occurred_at) "
            "VALUES('feedback:7',?,'reject','ui','2026-10-05T10:10:00Z')",
            (cids["unwound_chain"],),
        )
        con.execute(
            "INSERT INTO recommendation_events(event_key,candidate_id,event_type,source,occurred_at) "
            "VALUES('undo-feedback:7',?,'save','ui_undo','2026-10-05T10:15:00Z')",
            (cids["unwound_chain"],),
        )
        con.execute(
            "INSERT INTO recommendation_events(event_key,candidate_id,event_type,source,occurred_at) "
            "VALUES('undo-feedback:6',?,'restore','ui_undo','2026-10-05T10:20:00Z')",
            (cids["unwound_chain"],),
        )

        raw_events = [dict(r) for r in con.execute("SELECT * FROM recommendation_events").fetchall()]
        raw_feedback = [dict(r) for r in con.execute("SELECT * FROM feedback").fetchall()]

    loaded = load_interaction_events()
    obs = {item["candidate_id"]: item for item in _latest_observations(loaded, now=now_ref)}
    assert set(obs) == {
        cids["active_empty_marker"],
        cids["legacy_fb_only"],
        cids["read_over_save"],
    }
    assert obs[cids["active_empty_marker"]]["label"] == 1.0
    assert obs[cids["legacy_fb_only"]]["label"] == 0.0
    assert obs[cids["read_over_save"]]["label"] == 0.0
    assert obs[cids["read_over_save"]]["reliability"] == 1.0

    # Exported raw table helpers agree with SQL queries on active embedding signals and interactions.
    assert {ev["event_key"] for ev in filter_active_interaction_events(raw_events, raw_feedback)} == {
        "undo-feedback:1",
        "feedback:2",
        "feedback:5",
        "read:00000099",
        "undo-feedback:99",
        "undo-feedback:7",
        "undo-feedback:6",
    }
    assert {ev["event_key"] for ev in filter_active_embedding_signal_events(raw_events, raw_feedback)} == {
        "feedback:2",
        "feedback:5",
        "read:00000099",
    }

    prompt_msgs = build_rerank_prompt(
        reads=[],
        candidates=[
            {"id": 999, "title": "Fresh Pick", "author": "New Writer", "genres": ["Sci-Fi"], "score": 82.0}
        ],
        interaction_events=loaded,
    )
    prompt_data = json.loads(prompt_msgs[1]["content"])
    assert {item["title"] for item in prompt_data["recent_discovery_saved_books"]} == {
        "Empty Marker Save"
    }
    assert {item["title"] for item in prompt_data["recent_discovery_rejected_books"]} == {
        "Legacy Feedback Reject"
    }
    assert {item["title"] for item in prompt_data["rated_reads_disliked"]} == {
        "Saved Then Disliked Read"
    }

def test_learning_digest_and_evaluation_share_identical_reversal_semantics(database):
    from datetime import UTC, datetime
    import numpy as np
    from afterword_engine.decision_evidence import verify_decision_evidence_replay
    from afterword_engine.digest import digest_preview
    from afterword_engine.embeddings import content_hash
    from afterword_engine.evaluation import build_report, load_rows, signal_diagnostics
    from afterword_engine.impression_fatigue import load_unacted_visible_impression_counts
    from afterword_engine.interaction_personalization import _latest_observations
    from afterword_engine.llm_reranker import build_rerank_prompt
    from afterword_engine.maintenance import prune_stale_and_dismissed_embeddings
    from afterword_engine.scoring import document

    now_ref = datetime(2026, 11, 15, tzinfo=UTC)
    vec = np.asarray([1.0, 0.0], dtype=np.float32)

    with transaction() as con:
        source_id = con.execute("SELECT id FROM sources WHERE is_default=1 LIMIT 1").fetchone()[0]
        con.execute("UPDATE candidates SET status='excluded'")
        con.execute("DELETE FROM reads")
        con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source,created_at) "
            "VALUES('Anchor Read','Anchor Writer',5,'2025-01-10','manual','2025-01-10T00:00:00Z')"
        )
        anchor_read = dict(con.execute("SELECT * FROM reads LIMIT 1").fetchone())
        con.execute(
            "INSERT OR REPLACE INTO embeddings(entity_type,entity_id,backend,model,dimensions,content_hash,vector) "
            "VALUES('read',?,'test','shared-reversals',2,?,?)",
            (anchor_read["id"], content_hash(document(anchor_read)), vec.tobytes()),
        )

        cand_a_id = con.execute(
            "INSERT INTO candidates(title,author,score,status,source_id,genres,normalized_key) "
            "VALUES('Cross Surface Alpha','Shared Author',94,'recommended',?,'[\"Solar myth\"]','cs-alpha')",
            (source_id,),
        ).lastrowid
        # Sibling edition of cand_a: exercises shortlist & read work-identity suppression in Digest!
        cand_a_edition_id = con.execute(
            "INSERT INTO candidates(title,author,score,status,source_id,genres,normalized_key) "
            "VALUES('Cross Surface Alpha (Deluxe Edition)','Shared Author',93,'recommended',?,'[\"Solar myth\"]','cs-alpha-ed')",
            (source_id,),
        ).lastrowid
        cand_b_id = con.execute(
            "INSERT INTO candidates(title,author,score,status,source_id,genres,normalized_key) "
            "VALUES('Cross Surface Beta','Other Author',91,'recommended',?,'[\"Dark thriller\"]','cs-beta')",
            (source_id,),
        ).lastrowid

        served = []
        for cid in (cand_a_id, cand_a_edition_id, cand_b_id):
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted' WHERE candidate_id=?",
                (cid,),
            )
            item = dict(con.execute("SELECT * FROM candidates WHERE id=?", (cid,)).fetchone())
            con.execute(
                "INSERT OR REPLACE INTO embeddings(entity_type,entity_id,backend,model,dimensions,content_hash,vector) "
                "VALUES('candidate',?,'test','shared-reversals',2,?,?)",
                (cid, content_hash(document(item)), vec.tobytes()),
            )
            served.append(item)

        ev = build_decision_evidence(
            con,
            base_pool=served,
            personalized_pool=served,
            final_pool=served,
            interaction_events=[],
            cached_vectors={item["id"]: vec for item in served},
            ranking_metadata={"applied": False},
            discovery_slate_metadata={"applied": False},
            request_context={"status": "recommended", "limit": 10, "offset": 0},
        )

    run_id = create_recommendation_run(served, decision_evidence=ev)
    with transaction() as con:
        con.execute(
            "UPDATE recommendation_impressions SET presented_at='2026-10-01T10:00:00+00:00', "
            "visible_at='2026-10-01T10:00:05+00:00' WHERE run_id=?",
            (run_id,),
        )
        con.execute(
            "INSERT INTO notification_deliveries(period_key,channel,status,candidate_ids,attempts) "
            "VALUES('2026-W40','discord','sent',?,1)",
            (json.dumps([cand_a_id, cand_a_edition_id, cand_b_id]),),
        )

    digest_cfg = {"digest_minimum_score": "50", "digest_maximum_books": "10", "digest_only_new": "false"}

    class FakeEmbedder:
        name, model = "test", "shared-reversals"

        async def embed(self, texts):
            return [[1.0, 0.0] for _ in texts]

    fatigue_now = datetime(2026, 10, 5, tzinfo=UTC)
    with TestClient(app, headers=authenticated_headers()) as client:
        # Phase 1: Initial recommended state (before any decisions)
        preview_1 = {item["id"] for item in digest_preview(digest_cfg)["items"]}
        review_1 = {item["id"] for item in client.get("/api/digest/review?period=2026-W40").json()["items"]}
        # Deduplicates sibling edition, so Alpha + Beta appear in Digest!
        assert preview_1 == {cand_a_id, cand_b_id}
        assert review_1 == {cand_a_id, cand_b_id}
        with connect() as con:
            assert load_unacted_visible_impression_counts(con, now=fatigue_now) == {
                cand_a_id: 1,
                cand_a_edition_id: 1,
                cand_b_id: 1,
            }
        assert build_report(load_rows(database), bootstrap_iterations=5)["sample"]["labeled_impressions"] == 0

        # Phase 2: Save Alpha, Reject Beta
        save_a = client.post(
            f"/api/recommendations/{cand_a_id}/feedback",
            json={"action": "save", "run_id": run_id},
        ).json()["decision_id"]
        reject_b = client.post(
            f"/api/recommendations/{cand_b_id}/feedback",
            json={"action": "reject", "run_id": run_id},
        ).json()["decision_id"]

        # Digest suppresses Alpha AND its sibling edition (shortlisted work!) and excludes rejected Beta.
        assert digest_preview(digest_cfg)["items"] == []
        assert client.get("/api/digest/review?period=2026-W40").json()["items"] == []
        with connect() as con:
            assert load_unacted_visible_impression_counts(con, now=fatigue_now) == {}
        diag_2 = signal_diagnostics(load_rows(database))["shortlist_intent"]
        assert diag_2["labeled_impressions"] == 2
        assert diag_2["positive_impressions"] == 1
        assert diag_2["negative_impressions"] == 1

        # Phase 3: Flip Alpha (save -> reject) and Defer Beta (reject -> maybe_later)
        flip_a_reject = client.post(
            f"/api/recommendations/{cand_a_id}/feedback",
            json={"action": "reject"},
        ).json()["decision_id"]
        defer_b = client.post(
            f"/api/recommendations/{cand_b_id}/feedback",
            json={"action": "maybe_later", "defer_until": "2199-01-01"},
        ).json()["decision_id"]

        # Learning: Alpha is negative (0.0), Beta is neutral (absent from observations & prompt passed/shortlisted).
        events_3 = load_interaction_events()
        obs_3 = {item["candidate_id"]: item for item in _latest_observations(events_3, now=now_ref)}
        assert obs_3[cand_a_id]["label"] == 0.0
        assert cand_b_id not in obs_3
        prompt_3 = json.loads(
            build_rerank_prompt([], [{"id": 9999, "title": "Unrelated Slate Book", "author": "Other", "score": 90}], interaction_events=events_3)[1]["content"]
        )
        assert [item["title"] for item in prompt_3["recent_discovery_rejected_books"]] == [
            "Cross Surface Alpha"
        ]
        assert prompt_3["recent_discovery_saved_books"] == []

        # The active rejection suppresses Alpha's alternate edition across both digest surfaces.
        assert digest_preview(digest_cfg)["items"] == []
        assert client.get("/api/digest/review?period=2026-W40").json()["items"] == []

        # Evaluation: Alpha primary outcome updated to 0.0, Beta cleared to unlabeled!
        rows_3 = load_rows(database)
        eval_3 = {r["candidate_id"]: r["label"] for r in rows_3}
        assert eval_3[cand_a_id] == 0.0
        assert eval_3[cand_b_id] is None
        diag_3 = signal_diagnostics(rows_3)["shortlist_intent"]
        assert diag_3["labeled_impressions"] == 1
        assert diag_3["positive_impressions"] == 0
        assert diag_3["negative_impressions"] == 1

        # Phase 4: LIFO Undo Alpha (reject -> saved) and LIFO Undo Beta twice (maybe_later -> rejected -> recommended)
        assert (
            client.post(
                f"/api/recommendations/{cand_a_id}/undo",
                json={"decision_id": flip_a_reject},
            ).status_code
            == 200
        )
        assert (
            client.post(
                f"/api/recommendations/{cand_b_id}/undo",
                json={"decision_id": defer_b},
            ).status_code
            == 200
        )
        assert (
            client.post(
                f"/api/recommendations/{cand_b_id}/undo",
                json={"decision_id": reject_b},
            ).status_code
            == 200
        )

        # Learning: Alpha back to +1, Beta back to unobserved with visible unacted fatigue count=1!
        events_4 = load_interaction_events()
        obs_4 = {item["candidate_id"]: item for item in _latest_observations(events_4, now=now_ref)}
        assert obs_4[cand_a_id]["label"] == 1.0
        assert cand_b_id not in obs_4
        assert asyncio.run(score_all(embedder=FakeEmbedder())) >= 1
        with transaction() as con:
            prune_stale_and_dismissed_embeddings(con)
        with connect() as con:
            assert load_unacted_visible_impression_counts(con, now=fatigue_now) == {cand_b_id: 1}
            assert verify_decision_evidence_replay(load_decision_evidence(con, run_id))[
                "matches_archived"
            ] is True
        # Evaluation: Alpha restored to 1.0 on run_id, Beta and unacted digest_review impressions unlabeled!
        rows_4 = load_rows(database)
        eval_4 = {r["candidate_id"]: r["label"] for r in rows_4 if r["run_id"] == run_id}
        assert eval_4[cand_a_id] == 1.0
        assert eval_4[cand_b_id] is None
        assert all(r["label"] is None for r in rows_4 if r["run_id"] != run_id)
        diag_4 = signal_diagnostics(rows_4)["shortlist_intent"]
        assert diag_4["labeled_impressions"] == 1
        assert diag_4["positive_impressions"] == 1
        assert diag_4["negative_impressions"] == 0

        # Digest: Alpha AND its sibling edition suppressed again (Alpha is saved); Beta re-enters Digest!
        assert [item["id"] for item in digest_preview(digest_cfg)["items"]] == [cand_b_id]
        assert [item["id"] for item in client.get("/api/digest/review?period=2026-W40").json()["items"]] == [
            cand_b_id
        ]

        # Phase 5: Mark Alpha read and rate 2 stars -> Learning, Digest, and Evaluation all reflect disliked read!
        assert client.post(f"/api/recommendations/{cand_a_id}/read", json={}).status_code == 200
        alpha_read_id = row(
            "SELECT id FROM reads WHERE title='Cross Surface Alpha' AND author='Shared Author'"
        )["id"]
        assert (
            client.put(
                f"/api/reading-history/{alpha_read_id}",
                json={"rating": 2},
            ).status_code
            == 200
        )

        events_5 = load_interaction_events()
        obs_5 = {
            item["candidate_id"]: item
            for item in _latest_observations(events_5, now=datetime.now(UTC))
        }
        assert obs_5[cand_a_id]["label"] == 0.0
        assert obs_5[cand_a_id]["reliability"] == pytest.approx(0.85)
        prompt_5 = json.loads(
            build_rerank_prompt(
                [dict(r) for r in rows("SELECT * FROM reads")],
                [{"id": cand_b_id, "title": "Cross Surface Beta", "author": "Other Author", "score": 91}],
                interaction_events=events_5,
            )[1]["content"]
        )
        assert prompt_5["recent_discovery_saved_books"] == []
        assert "Cross Surface Alpha" in {item["title"] for item in prompt_5["rated_reads_disliked"]}

        # Digest still suppresses Alpha + sibling edition via ReadIdentityIndex while keeping Beta!
        assert [item["id"] for item in digest_preview(digest_cfg)["items"]] == [cand_b_id]
        assert [item["id"] for item in client.get("/api/digest/review?period=2026-W40").json()["items"]] == [
            cand_b_id
        ]

        # Evaluation primary outcome on Alpha's originating save run is now rating_negative (0.0 @ 1.0)!
        eval_5 = {r["candidate_id"]: r for r in load_rows(database) if r["run_id"] == run_id}
        assert eval_5[cand_a_id]["label_kind"] == "rating_negative"
        assert eval_5[cand_a_id]["label"] == pytest.approx(0.0)
        assert eval_5[cand_b_id]["label"] is None
        assert save_a > 0


def test_decision_v4_and_v3_archive_replay_and_scoring_v9(database):
    from afterword_engine.decision_evidence import (
        POLICY_VERSION as DECISION_POLICY_VERSION,
        verify_decision_evidence_replay,
    )
    from afterword_engine.discovery_slate import (
        POLICY_VERSION as SLATE_POLICY_VERSION,
        diversify_discovery_slate,
    )
    from afterword_engine.scoring_evidence import (
        SCORING_POLICY_VERSION,
        load_scoring_batch,
        replay_scoring_batch,
    )

    assert (
        DECISION_POLICY_VERSION
        == "rating-kernel-recency-era-confidence-interaction-installation-slate-v4"
    )
    assert SLATE_POLICY_VERSION == "discovery-slate-v4"
    assert SCORING_POLICY_VERSION == "rank-candidates-short-semantic-history-v9"

    class FakeEmbedder:
        name, model = "test", "lineage-v4-check"

        async def embed(self, texts):
            return [[1.0, float(idx + 1)] for idx, _ in enumerate(texts)]

    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE is_default=1 LIMIT 1"
        ).fetchone()[0]
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM reads")
        con.execute(
            "INSERT INTO reads(title, author, rating, source) VALUES('Solaris', 'Stanisław Lem', 5, 'goodreads_csv')"
        )
        for idx, (title, author, genre) in enumerate(
            [
                ("The Invincible", "Stanislaw Lem", "Bande dessinée"),
                ("Fiasco", "Stanisław Lem", "Bande dessinée"),
                ("His Master's Voice", "Stanislaw Lem, Michael Kandel (Translator)", "Bande dessinée"),
                ("Roadside Picnic", "Arkady Strugatsky & Boris Strugatsky", "First contact"),
            ],
            start=1,
        ):
            cid = con.execute(
                "INSERT INTO candidates(title,author,genres,score,status,source_id,normalized_key) "
                "VALUES(?,?,?,0,'new',?,?)",
                (title, author, json.dumps([genre]), source_id, f"v4-check-{idx}"),
            ).lastrowid
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.92,metadata_confidence=1.0 "
                "WHERE candidate_id=?",
                (cid,),
            )

    scored = asyncio.run(score_all(embedder=FakeEmbedder()))
    assert scored == 4

    batch_row = row("SELECT id FROM scoring_batches ORDER BY captured_at DESC LIMIT 1")
    with connect() as con:
        loaded_batch = load_scoring_batch(con, batch_row["id"])
    batch_replay = replay_scoring_batch(loaded_batch)
    assert batch_replay["verification"]["matches_archived"] is True

    _recs, run_id = tracked_recommendations(status="recommended", limit=10)
    with connect() as con:
        v4_evidence = load_decision_evidence(con, run_id)
    assert verify_decision_evidence_replay(v4_evidence)["matches_archived"] is True

    # Simulate an archived v3 decision + discovery-slate-v2 snapshot where mixed accents
    # ("Stanislaw Lem" vs "Stanisław Lem") were NOT folded together.
    v3_decision = json.loads(json.dumps(v4_evidence["decision"]))
    v3_decision["policy"]["version"] = (
        "rating-kernel-recency-era-confidence-interaction-installation-slate-v3"
    )
    v3_decision["policy"]["discovery_slate"]["policy_version"] = "discovery-slate-v2"
    v3_personalized, _ = personalize_recommendations(
        v3_decision["pools"]["base"],
        v3_decision["interaction_profile"],
        legacy_v3_policy=True,
    )
    v3_rec = [item for item in v3_personalized if item.get("status") == "recommended"]
    v3_final, _ = diversify_discovery_slate(v3_rec, v2_author_keys=True)
    v3_decision["pools"]["personalized"] = v3_personalized
    v3_decision["pools"]["final"] = v3_final + [
        item for item in v3_personalized if item.get("status") != "recommended"
    ]
    v3_record = {**v4_evidence, "decision": v3_decision}
    assert verify_decision_evidence_replay(v3_record)["matches_archived"] is True


def test_sync_read_rating_uses_stored_read_timezone_and_preserves_fallback_metadata(database):
    from afterword_engine.learning import sync_read_rating_in_connection

    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE is_default=1 LIMIT 1"
        ).fetchone()[0]
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM reads")
        other_cid = int(
            con.execute(
                "INSERT INTO candidates(title,author,genres,score,status,source_id,normalized_key) "
                "VALUES('Unrelated Edition','Pacific Author','[\"Sci-Fi\"]',70.0,'recommended',?,'unrelated-tz')",
                (source_id,),
            ).lastrowid
        )
        target_cid = int(
            con.execute(
                "INSERT INTO candidates(title,author,genres,score,status,source_id,normalized_key) "
                "VALUES('Pacific Rating Sync','Pacific Author','[\"Sci-Fi\"]',93.0,'recommended',?,'pacific-tz')",
                (source_id,),
            ).lastrowid
        )
        fallback_target_cid = int(
            con.execute(
                "INSERT INTO candidates(title,author,genres,score,status,source_id,normalized_key) "
                "VALUES('Pacific Fallback Sync','Pacific Author','[\"Sci-Fi\"]',94.0,'recommended',?,'pacific-fb-tz')",
                (source_id,),
            ).lastrowid
        )
        for cid in (other_cid, target_cid, fallback_target_cid):
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',metadata_confidence=1.0 "
                "WHERE candidate_id=?",
                (cid,),
            )

    run_id = create_recommendation_run(
        [
            {"id": target_cid, "score": 93.0, "status": "recommended", "propensity": 1.0},
            {"id": fallback_target_cid, "score": 94.0, "status": "recommended", "propensity": 1.0},
        ],
        status="recommended",
        limit=10,
        offset=0,
    )
    # 2026-12-04 18:00 PST == 2026-12-05T02:00:00+00:00
    with transaction() as con:
        con.execute(
            "UPDATE recommendation_impressions SET presented_at='2026-12-05T02:00:00+00:00', "
            "visible_at='2026-12-05T02:00:00+00:00' WHERE run_id=?",
            (run_id,),
        )
        # Case 1: Unlinked event on the matching candidate carrying stored read_timezone.
        read_id_1 = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) "
                "VALUES('Pacific Rating Sync','Pacific Author',5,'2026-12-05','manual')"
            ).lastrowid
        )
        con.execute(
            "INSERT INTO recommendation_events("
            "event_key,run_id,candidate_id,event_type,value,source,occurred_at,metadata"
            ") VALUES(?,?,?,?,?,?,?,?)",
            (
                f"read:{read_id_1:08d}",
                None,
                target_cid,
                "read",
                None,
                "read_import",
                "2026-12-05",
                json.dumps(
                    {
                        "read_source": "manual",
                        "time_precision": "day",
                        "read_timezone": "America/Los_Angeles",
                    }
                ),
            ),
        )
        read_row_1 = dict(con.execute("SELECT * FROM reads WHERE id=?", (read_id_1,)).fetchone())
        res_1 = sync_read_rating_in_connection(con, read_row_1)
        assert res_1["outcomes_created"] == 1

        # Case 2: Unlinked event pointing to a different candidate triggers fallback_best
        # and retains read_timezone in fallback event metadata.
        read_id_2 = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) "
                "VALUES('Pacific Fallback Sync','Pacific Author',4,'2026-12-05','manual')"
            ).lastrowid
        )
        con.execute(
            "INSERT INTO recommendation_events("
            "event_key,run_id,candidate_id,event_type,value,source,occurred_at,metadata"
            ") VALUES(?,?,?,?,?,?,?,?)",
            (
                f"read:{read_id_2:08d}",
                None,
                other_cid,
                "read",
                None,
                "read_import",
                "2026-12-05",
                json.dumps(
                    {
                        "read_source": "manual",
                        "time_precision": "day",
                        "read_timezone": "America/Los_Angeles",
                    }
                ),
            ),
        )
        read_row_2 = dict(con.execute("SELECT * FROM reads WHERE id=?", (read_id_2,)).fetchone())
        res_2 = sync_read_rating_in_connection(con, read_row_2)
        assert res_2["outcomes_created"] == 1

    outcome_1 = row(
        "SELECT i.run_id, o.label_kind FROM recommendation_outcomes o "
        "JOIN recommendation_impressions i ON i.id=o.impression_id WHERE o.read_id=?",
        (read_id_1,),
    )
    assert outcome_1 == {"run_id": run_id, "label_kind": "rating_positive"}

    fallback_ev = row(
        "SELECT run_id, metadata FROM recommendation_events WHERE event_key=?",
        (f"read:{read_id_2:08d}:{fallback_target_cid}",),
    )
    assert fallback_ev["run_id"] == run_id
    assert json.loads(fallback_ev["metadata"])["read_timezone"] == "America/Los_Angeles"


def test_select_best_candidate_prefers_active_shortlist_save_run_over_newer_discover_run(database):
    from datetime import UTC, datetime
    from afterword_engine.learning import select_best_candidate_for_read_in_connection

    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE is_default=1 LIMIT 1"
        ).fetchone()[0]
        con.execute("DELETE FROM candidates")
        cid = int(
            con.execute(
                "INSERT INTO candidates(title,author,genres,score,status,source_id,normalized_key) "
                "VALUES('Shortlist Precedence Book','Precedence Author','[\"Sci-Fi\"]',88.0,'saved',?,'shortlist-prec')",
                (source_id,),
            ).lastrowid
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',metadata_confidence=1.0 "
            "WHERE candidate_id=?",
            (cid,),
        )

    run_1 = create_recommendation_run(
        [{"id": cid, "score": 88.0, "status": "recommended", "propensity": 1.0}],
        status="recommended",
        limit=10,
        offset=0,
    )
    run_2 = create_recommendation_run(
        [{"id": cid, "score": 95.0, "status": "recommended", "propensity": 1.0}],
        status="recommended",
        limit=10,
        offset=0,
    )
    with transaction() as con:
        con.execute(
            "UPDATE recommendation_impressions SET presented_at='2026-12-01T10:00:00+00:00', "
            "visible_at='2026-12-01T10:00:00+00:00' WHERE run_id=?",
            (run_1,),
        )
        con.execute(
            "UPDATE recommendation_impressions SET presented_at='2026-12-03T10:00:00+00:00', "
            "visible_at='2026-12-03T10:00:00+00:00' WHERE run_id=?",
            (run_2,),
        )
        record_event_in_connection(
            con,
            event_key="save-precedence-1",
            candidate_id=cid,
            event_type="save",
            run_id=run_1,
            source="ui",
            occurred_at="2026-12-01T12:00:00+00:00",
        )
        best_cand, best_imp = select_best_candidate_for_read_in_connection(
            con,
            {"title": "Shortlist Precedence Book", "author": "Precedence Author"},
            read_time=datetime(2026, 12, 5, tzinfo=UTC),
            day_precision=True,
        )

    assert best_cand is not None
    assert int(best_cand["id"]) == cid
    assert best_imp is not None
    assert best_imp["run_id"] == run_1


def test_attribute_read_outcomes_drops_read_timezone_for_timestamp_precision_reads(database):
    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE is_default=1 LIMIT 1"
        ).fetchone()[0]
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM reads")
        cid = int(
            con.execute(
                "INSERT INTO candidates(title,author,genres,score,status,source_id,normalized_key) "
                "VALUES('Timestamp Precision Book','Time Author','[\"Sci-Fi\"]',85.0,'recommended',?,'ts-prec')",
                (source_id,),
            ).lastrowid
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',metadata_confidence=1.0 "
            "WHERE candidate_id=?",
            (cid,),
        )

    run_id = create_recommendation_run(
        [{"id": cid, "score": 85.0, "status": "recommended", "propensity": 1.0}],
        status="recommended",
        limit=10,
        offset=0,
    )
    with transaction() as con:
        con.execute(
            "UPDATE recommendation_impressions SET presented_at='2026-12-01T10:00:00+00:00', "
            "visible_at='2026-12-01T10:00:00+00:00' WHERE run_id=?",
            (run_id,),
        )
        read_id = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) "
                "VALUES('Timestamp Precision Book','Time Author',5,'2026-12-05T18:30:00+00:00','manual')"
            ).lastrowid
        )
        con.execute(
            "INSERT INTO recommendation_events("
            "event_key,run_id,candidate_id,event_type,value,source,occurred_at,metadata"
            ") VALUES(?,?,?,?,?,?,?,?)",
            (
                f"read:{read_id:08d}",
                run_id,
                cid,
                "read",
                5.0,
                "read_import",
                "2026-12-05T18:30:00+00:00",
                json.dumps(
                    {
                        "read_source": "manual",
                        "time_precision": "day",
                        "read_timezone": "America/Los_Angeles",
                    }
                ),
            ),
        )

    attribute_read_outcomes()
    ev = row(
        "SELECT metadata FROM recommendation_events WHERE event_key=?",
        (f"read:{read_id:08d}",),
    )
    parsed = json.loads(ev["metadata"])
    assert parsed["time_precision"] == "timestamp"
    assert "read_timezone" not in parsed


def test_event_active_embedding_signal_preserves_active_undo_feedback_dnf(database):
    from afterword_engine.event_reversals import (
        event_active_embedding_signal_sql,
        filter_active_embedding_signal_events,
    )

    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE is_default=1 LIMIT 1"
        ).fetchone()[0]
        con.execute("DELETE FROM recommendation_events")
        con.execute("DELETE FROM feedback")

        cids: dict[str, int] = {}
        for key, title in (
            ("active_undo_dnf", "Active Undo Back To DNF"),
            ("superseded_undo_dnf", "Superseded Undo Back To DNF"),
            ("undo_restore", "Undo Back To Restore"),
            ("undo_maybe_later", "Undo Back To Maybe Later"),
        ):
            cid = int(
                con.execute(
                    "INSERT INTO candidates(title,author,score,status,source_id,genres,normalized_key) "
                    "VALUES(?, 'Test Author', 80, 'dnf', ?, '[\"Sci-Fi\"]', ?)",
                    (title, source_id, f"undo-dnf-{key}"),
                ).lastrowid
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted' WHERE candidate_id=?",
                (cid,),
            )
            cids[key] = cid

        # 1. Active undo-feedback:* compensation returning candidate to DNF (no newer active lifecycle row).
        con.execute(
            "INSERT INTO feedback(id,candidate_id,action,previous_status,created_at,undone_at) "
            "VALUES(101,?,'save','dnf','2026-10-01T10:00:00Z','2026-10-01T10:05:00Z')",
            (cids["active_undo_dnf"],),
        )
        con.execute(
            "INSERT INTO recommendation_events(event_key,candidate_id,event_type,source,occurred_at) "
            "VALUES('feedback:101',?,'save','ui','2026-10-01T10:00:00Z')",
            (cids["active_undo_dnf"],),
        )
        con.execute(
            "INSERT INTO recommendation_events(event_key,candidate_id,event_type,source,occurred_at) "
            "VALUES('undo-feedback:101',?,'dnf','ui_undo','2026-10-01T10:05:00Z')",
            (cids["active_undo_dnf"],),
        )

        # 2. Superseded undo-feedback:* DNF compensation followed by a newer active save.
        con.execute(
            "INSERT INTO feedback(id,candidate_id,action,previous_status,created_at,undone_at) "
            "VALUES(102,?,'reject','dnf','2026-10-02T10:00:00Z','2026-10-02T10:05:00Z')",
            (cids["superseded_undo_dnf"],),
        )
        con.execute(
            "INSERT INTO recommendation_events(event_key,candidate_id,event_type,source,occurred_at) "
            "VALUES('feedback:102',?,'reject','ui','2026-10-02T10:00:00Z')",
            (cids["superseded_undo_dnf"],),
        )
        con.execute(
            "INSERT INTO recommendation_events(event_key,candidate_id,event_type,source,occurred_at) "
            "VALUES('undo-feedback:102',?,'dnf','ui_undo','2026-10-02T10:05:00Z')",
            (cids["superseded_undo_dnf"],),
        )
        con.execute(
            "INSERT INTO feedback(id,candidate_id,action,previous_status,created_at,undone_at) "
            "VALUES(103,?,'save','dnf','2026-10-02T10:10:00Z',NULL)",
            (cids["superseded_undo_dnf"],),
        )
        con.execute(
            "INSERT INTO recommendation_events(event_key,candidate_id,event_type,source,occurred_at) "
            "VALUES('feedback:103',?,'save','ui','2026-10-02T10:10:00Z')",
            (cids["superseded_undo_dnf"],),
        )

        # 3. No-signal undo-feedback:* compensations (restore and maybe_later) remain excluded.
        con.execute(
            "INSERT INTO recommendation_events(event_key,candidate_id,event_type,source,occurred_at) "
            "VALUES('undo-feedback:104',?,'restore','ui_undo','2026-10-03T10:05:00Z')",
            (cids["undo_restore"],),
        )
        con.execute(
            "INSERT INTO recommendation_events(event_key,candidate_id,event_type,source,occurred_at) "
            "VALUES('undo-feedback:105',?,'maybe_later','ui_undo','2026-10-04T10:05:00Z')",
            (cids["undo_maybe_later"],),
        )

        sql_keys = {
            r["event_key"]
            for r in con.execute(
                f"SELECT e.event_key FROM recommendation_events e "
                f"WHERE {event_active_embedding_signal_sql('e', 'uf', 'en', 'ufn')}"
            ).fetchall()
        }
        raw_events = [
            dict(r) for r in con.execute("SELECT * FROM recommendation_events").fetchall()
        ]
        raw_feedback = [dict(r) for r in con.execute("SELECT * FROM feedback").fetchall()]

    py_keys = {
        ev["event_key"]
        for ev in filter_active_embedding_signal_events(raw_events, raw_feedback)
    }
    expected_keys = {"undo-feedback:101", "feedback:103"}
    assert sql_keys == expected_keys
    assert py_keys == expected_keys

