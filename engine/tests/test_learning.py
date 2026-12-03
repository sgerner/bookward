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
    attribute_read_outcomes,
    create_recommendation_run,
    record_event_in_connection,
)
from afterword_engine.interaction_personalization import (
    load_interaction_events,
    personalize_recommendations,
)
from afterword_engine.main import app, recommendation_list, tracked_recommendations
from afterword_engine.scoring import score_all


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
    assert run["policy_version"] == "rating-kernel-recency-era-confidence-interaction-installation-slate-v2"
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
    assert run["policy_version"] == "rating-kernel-recency-era-confidence-interaction-installation-slate-v2"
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
            json={"action": "maybe_later", "run_id": run_id},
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
            json={"action": initial_action, "run_id": run_id},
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
    assert undone.json() == {"id": candidate_id, "status": initial_status}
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

        token = client.post("/api/settings/api-tokens", json={"name": "Batch Undo"}).json()["token"]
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
            "INSERT INTO candidates(title,author,status,source_id,normalized_key) VALUES(?,?,?,?,?)",
            ("Imported later", "A Reader", "recommended", source_id, "imported later a reader"),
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

    # Impressions are fetched in a single batched query, exact-identity 'Dune'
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
        if "FROM recommendation_impressions WHERE candidate_id=?" in stmt
    ]
    assert len(batch_impression_queries) == 1
    assert per_candidate_queries == []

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

        # 1a. Unshown exact title/author beats shown loose subtitle variant (no false-positive attribution)
        exact_unimpressed = add_cand(
            "Project Hail Mary", "Andy Weir", key="phm-exact", score=60.0
        )
        loose_subtitle_impressed = add_cand(
            "Project Hail Mary: A Novel", "Andy Weir", key="phm-subtitle", score=99.0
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
    assert summary["outcomes_created"] == 5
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
        subtitle_only_cand,
        article_cand,
        numeric_cand,
        isbn_higher,
        work_cand,
    }
    assert loose_subtitle_impressed not in attributed_candidates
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
            json={"action": "maybe_later", "run_id": run_id},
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


@pytest.mark.parametrize("read_at", [None, "not-a-date"], ids=["missing-date", "invalid-date"])
def test_storygraph_undated_imports_do_not_use_import_time_as_completion_time(database, read_at):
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
                "storygraph_csv",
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
            "INSERT INTO candidates(title,author,status,source_id,normalized_key) VALUES(?,?,?,?,?)",
            ("StoryGraph Pick", "Primary Writer", "recommended", source_id, "storygraph pick primary writer"),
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


def test_overview_scopes_impressions_to_discover_and_read_attribution_prefers_discover_impression(
    database,
):
    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE is_default=1 LIMIT 1"
        ).fetchone()[0]
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM candidate_quality")
        con.execute("DELETE FROM reads")

        seeded_specs = [
            ("Discover Rank One", "Author One", 96.0, "recommended"),
            ("Discover Rank Two", "Author Two", 94.0, "recommended"),
            ("Discover Rank Three", "Author Three", 92.0, "recommended"),
            ("Already Shortlisted", "Saved Writer", 95.0, "saved"),
            ("Already Imported", "Imported Writer", 93.0, "imported"),
        ]
        ids_by_title: dict[str, int] = {}
        for idx, (title, author, score, status) in enumerate(seeded_specs, start=1):
            cid = con.execute(
                "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
                "VALUES(?,?,?,?,?,?)",
                (title, author, score, status, source_id, f"disc-scope-{idx}"),
            ).lastrowid
            ids_by_title[title] = int(cid)
            con.execute(
                "INSERT OR REPLACE INTO candidate_quality(candidate_id,quality_status,quality_score) "
                "VALUES(?, 'accepted', 0.95)",
                (cid,),
            )

    headers = authenticated_headers()
    with TestClient(app, headers=headers) as client:
        # 1. Overview includes saved/imported for Shortlist hydration, sets recommendation_run_id ONLY on
        #    active 'recommended' items, and logs impressions ONLY for those 3 Discover items (ranks 1..3).
        ov_res = client.get("/api/overview", params={"recommendation_limit": 24})
        assert ov_res.status_code == 200
        ov = ov_res.json()
        discover_run_id = ov["recommendation_run_id"]
        assert discover_run_id

        rec_by_title = {item["title"]: item for item in ov["recommendations"]}
        assert rec_by_title["Discover Rank One"]["recommendation_run_id"] == discover_run_id
        assert rec_by_title["Discover Rank Two"]["recommendation_run_id"] == discover_run_id
        assert rec_by_title["Discover Rank Three"]["recommendation_run_id"] == discover_run_id
        assert rec_by_title["Already Shortlisted"]["recommendation_run_id"] == ""
        assert rec_by_title["Already Imported"]["recommendation_run_id"] == ""

        logged_impressions = rows(
            "SELECT candidate_id, rank FROM recommendation_impressions WHERE run_id=? ORDER BY rank",
            (discover_run_id,),
        )
        assert [(imp["candidate_id"], imp["rank"]) for imp in logged_impressions] == [
            (ids_by_title["Discover Rank One"], 1),
            (ids_by_title["Discover Rank Two"], 2),
            (ids_by_title["Discover Rank Three"], 3),
        ]

        # 2. Save "Discover Rank Three" (rank 3) to Shortlist, then insert a newer legacy non-discovery
        #    impression row (surface='recommendations', metadata.status='saved', rank=1, with visible_at set)
        #    to ensure read outcome attribution still prefers the Discover impression at rank 3!
        target_cid = ids_by_title["Discover Rank Three"]
        _set_candidate_exposure_time(target_cid, discover_run_id, "2026-03-01T10:00:00+00:00")
        discover_imp_id = row(
            "SELECT id FROM recommendation_impressions WHERE run_id=? AND candidate_id=?",
            (discover_run_id, target_cid),
        )["id"]

        save_res = client.post(
            f"/api/recommendations/{target_cid}/feedback",
            json={"action": "save", "run_id": discover_run_id},
        )
        assert save_res.status_code == 200

        non_discover_run_id = "legacy-saved-view-run"
        with transaction() as con:
            con.execute(
                "INSERT INTO recommendation_runs(id,policy,policy_version,candidate_count,metadata,created_at) "
                "VALUES(?,?,?,?,?,?)",
                (
                    non_discover_run_id,
                    "legacy",
                    "legacy-v1",
                    1,
                    json.dumps({"status": "saved", "limit": 8}),
                    "2026-03-05T12:00:00+00:00",
                ),
            )
            con.execute(
                "INSERT INTO recommendation_impressions(run_id,candidate_id,rank,propensity,score,presented_at,visible_at) "
                "VALUES(?,?,1,1.0,92.0,?,?)",
                (
                    non_discover_run_id,
                    target_cid,
                    "2026-03-05T12:00:00+00:00",
                    "2026-03-05T12:01:00+00:00",
                ),
            )

        # 3. Mark Read with 5 stars from Shortlist -> attributes rating_positive to Discover impression (rank 3)!
        mark_res = client.post(
            f"/api/recommendations/{target_cid}/read",
            json={"rating": 5},
        )
        assert mark_res.status_code == 200
        read_id = mark_res.json()["read_id"]
        read_event = row(
            "SELECT id, run_id, value FROM recommendation_events WHERE candidate_id=? AND event_type='read'",
            (target_cid,),
        )
        assert read_event["run_id"] == discover_run_id
        assert read_event["value"] == 5.0

        outcome = row(
            "SELECT impression_id, label, label_kind FROM recommendation_outcomes WHERE event_id=?",
            (read_event["id"],),
        )
        assert outcome == {
            "impression_id": discover_imp_id,
            "label": 1.0,
            "label_kind": "rating_positive",
        }
        linked_imp = row(
            "SELECT run_id, rank FROM recommendation_impressions WHERE id=?",
            (outcome["impression_id"],),
        )
        assert linked_imp == {"run_id": discover_run_id, "rank": 3}

    # 4. Also verify batch attribute_read_outcomes() on a CSV/manual read row prefers Discover over non-discovery!
    second_cid = ids_by_title["Discover Rank Two"]
    _set_candidate_exposure_time(second_cid, discover_run_id, "2026-03-01T10:00:00+00:00")
    second_discover_imp_id = row(
        "SELECT id FROM recommendation_impressions WHERE run_id=? AND candidate_id=?",
        (discover_run_id, second_cid),
    )["id"]
    with transaction() as con:
        con.execute(
            "INSERT INTO recommendation_runs(id,policy,policy_version,candidate_count,metadata,created_at) "
            "VALUES('legacy-decisions-run','legacy','legacy-v1',1,?,'2026-03-06T12:00:00+00:00')",
            (json.dumps({"status": "decisions"}),),
        )
        con.execute(
            "INSERT INTO recommendation_impressions(run_id,candidate_id,rank,propensity,score,presented_at,visible_at) "
            "VALUES('legacy-decisions-run',?,1,1.0,94.0,'2026-03-06T12:00:00+00:00','2026-03-06T12:01:00+00:00')",
            (second_cid,),
        )
        batch_read_id = con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source) VALUES(?,?,?,?,?)",
            ("Discover Rank Two", "Author Two", 5, "2026-03-10", "goodreads_csv"),
        ).lastrowid

    summary = attribute_read_outcomes()
    assert summary["reads_attributed"] >= 1
    batch_event = row(
        "SELECT id, run_id FROM recommendation_events WHERE event_key=?",
        (f"read:{int(batch_read_id):08d}",),
    )
    assert batch_event["run_id"] == discover_run_id
    batch_outcome = row(
        "SELECT impression_id, label, label_kind FROM recommendation_outcomes WHERE event_id=?",
        (batch_event["id"],),
    )
    assert batch_outcome == {
        "impression_id": second_discover_imp_id,
        "label": 1.0,
        "label_kind": "rating_positive",
    }


def test_mixed_pages_exclude_new_and_non_discovery_items_from_impressions_exposures_and_run_ids(
    database,
):
    from afterword_engine.decision_evidence import archive_served_exposures

    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE is_default=1 LIMIT 1"
        ).fetchone()[0]
        con.execute("DELETE FROM recommendation_runs")
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM candidate_quality")
        con.execute("DELETE FROM reads")

        recommended_ids: list[int] = []
        for idx in range(1, 11):
            cid = con.execute(
                "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
                "VALUES(?,?,?,?,?,?)",
                (
                    f"Mixed Discover {idx:02d}",
                    f"Discover Author {idx:02d}",
                    float(100 - idx),
                    "recommended",
                    source_id,
                    f"mixed-discover-{idx:02d}",
                ),
            ).lastrowid
            recommended_ids.append(int(cid))
            con.execute(
                "INSERT OR REPLACE INTO candidate_quality(candidate_id,quality_status,quality_score) "
                "VALUES(?, 'accepted', 0.95)",
                (cid,),
            )

        non_discovery_specs = [
            ("Mixed Saved One", "Saved Author 1", 99.5, "saved"),
            ("Mixed Saved Two", "Saved Author 2", 85.0, "saved"),
            ("Mixed Imported One", "Imported Author 1", 98.5, "imported"),
            ("Mixed Imported Two", "Imported Author 2", 84.0, "imported"),
            ("Mixed Unscored New One", "New Author 1", 97.5, "new"),
            ("Mixed Unscored New Two", "New Author 2", 83.0, "new"),
        ]
        non_discovery_ids: dict[str, list[int]] = {"saved": [], "imported": [], "new": []}
        for idx, (title, author, score, status) in enumerate(non_discovery_specs, start=1):
            cid = con.execute(
                "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
                "VALUES(?,?,?,?,?,?)",
                (title, author, score, status, source_id, f"mixed-non-disc-{idx:02d}"),
            ).lastrowid
            non_discovery_ids[status].append(int(cid))
            con.execute(
                "INSERT OR REPLACE INTO candidate_quality(candidate_id,quality_status,quality_score) "
                "VALUES(?, 'accepted', 0.95)",
                (cid,),
            )

    headers = authenticated_headers()
    with TestClient(app, headers=headers) as client:
        # Page 1 (unqualified mixed status, offset=0, limit=8): 8 recommended items out of 16 total visible rows.
        page_one = client.get("/api/recommendations", params={"limit": 8, "offset": 0})
        assert page_one.status_code == 200
        assert page_one.headers.get("X-Bookward-Has-More") == "true"
        run_one = page_one.headers.get("X-Bookward-Recommendation-Run")
        assert run_one
        items_one = page_one.json()
        assert len(items_one) == 8
        assert all(item["status"] == "recommended" for item in items_one)
        assert all(item["recommendation_run_id"] == run_one for item in items_one)

        # Page 2 (status=all, offset=8, limit=8, seed_run_id=run_one):
        # Returns remaining 2 recommended items PLUS 6 non-discovery items (saved, imported, new).
        page_two = client.get(
            "/api/recommendations",
            params={
                "status": "all",
                "limit": 8,
                "offset": 8,
                "include_imported": "true",
                "seed_run_id": run_one,
            },
        )
        assert page_two.status_code == 200
        assert page_two.headers.get("X-Bookward-Has-More") == "false"
        run_two = page_two.headers.get("X-Bookward-Recommendation-Run")
        assert run_two and run_two != run_one
        items_two = page_two.json()
        assert len(items_two) == 8

        page_two_recommended = [item for item in items_two if item["status"] == "recommended"]
        page_two_non_discovery = [item for item in items_two if item["status"] != "recommended"]
        assert len(page_two_recommended) == 2
        assert len(page_two_non_discovery) == 6
        assert {item["status"] for item in page_two_non_discovery} == {
            "saved",
            "imported",
            "new",
        }
        assert all(item["recommendation_run_id"] == run_two for item in page_two_recommended)
        assert all(item["recommendation_run_id"] == "" for item in page_two_non_discovery)

        # Verify ONLY the 2 recommended items received impressions or archived served_exposures,
        # numbered at global discovery ranks 9 and 10 (never new, saved, or imported!).
        impressions_two = rows(
            "SELECT candidate_id, rank FROM recommendation_impressions WHERE run_id=? ORDER BY rank",
            (run_two,),
        )
        expected_page_two_ids = [item["id"] for item in page_two_recommended]
        assert [(imp["candidate_id"], imp["rank"]) for imp in impressions_two] == [
            (expected_page_two_ids[0], 9),
            (expected_page_two_ids[1], 10),
        ]

        with connect() as con:
            evidence_one = load_decision_evidence(con, run_one)
            evidence_two = load_decision_evidence(con, run_two)
        assert len(evidence_one["served_exposures"]) == 8
        assert [
            (item["candidate_id"], item["rank"], item["propensity"])
            for item in evidence_two["served_exposures"]
        ] == [
            (expected_page_two_ids[0], 9, 1.0),
            (expected_page_two_ids[1], 10, 1.0),
        ]
        meta_one = json.loads(
            row("SELECT metadata FROM recommendation_runs WHERE id=?", (run_one,))["metadata"]
        )
        meta_two = json.loads(
            row("SELECT metadata FROM recommendation_runs WHERE id=?", (run_two,))["metadata"]
        )
        assert meta_two["status"] == "recommended"
        assert meta_two["request_status"] == "all"
        assert meta_two["offset"] == 8
        assert meta_two["exploration_seed"] == meta_one["exploration_seed"]

        # Mixed slice containing ONLY saved/imported/new items (offset=10, limit=4):
        # Creates zero recommendation_runs rows and omits X-Bookward-Recommendation-Run.
        runs_before = row("SELECT COUNT(*) count FROM recommendation_runs")["count"]
        non_disc_only = client.get(
            "/api/recommendations",
            params={
                "status": "all",
                "limit": 4,
                "offset": 10,
                "include_imported": "true",
            },
        )
        assert non_disc_only.status_code == 200
        assert non_disc_only.headers.get("X-Bookward-Has-More") == "true"
        assert non_disc_only.headers.get("X-Bookward-Recommendation-Run") is None
        non_disc_items = non_disc_only.json()
        assert len(non_disc_items) == 4
        assert all(item["status"] in {"saved", "imported", "new"} for item in non_disc_items)
        assert all(item["recommendation_run_id"] == "" for item in non_disc_items)
        assert row("SELECT COUNT(*) count FROM recommendation_runs")["count"] == runs_before

    # Direct guards on create_recommendation_run and archive_served_exposures reject 'new',
    # non-discovery statuses, negative offsets, and boolean offsets.
    for bad_status in ("new", "saved", "imported", "rejected", "maybe_later", "decisions", "read"):
        with pytest.raises(ValueError):
            create_recommendation_run([], status=bad_status)
        with pytest.raises(ValueError):
            create_recommendation_run(
                [{"id": recommended_ids[0], "score": 90.0, "status": bad_status}]
            )
    for bad_offset in (-1, True):
        with pytest.raises(ValueError):
            create_recommendation_run([], offset=bad_offset)
        with connect() as con, pytest.raises(ValueError):
            archive_served_exposures(
                con,
                run_id=run_one,
                recommendations=[],
                presented_at="2026-03-01T00:00:00+00:00",
                offset=bad_offset,
            )


def test_legacy_saved_only_and_mixed_new_impressions_never_receive_attribution_or_evaluation(
    database,
):
    from afterword_engine import evaluation
    from afterword_engine.learning import (
        _find_latest_impression,
        reconcile_read_outcomes_in_connection,
    )

    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE is_default=1 LIMIT 1"
        ).fetchone()[0]
        con.execute("DELETE FROM recommendation_runs")
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM candidate_quality")
        con.execute("DELETE FROM reads")

        specs = [
            ("Legacy Saved Only", "Shortlist Writer", 91.0, "saved"),
            ("Legacy Saved CSV", "CSV Writer", 90.0, "saved"),
            ("Legacy Mixed New Only", "Unscored Writer", 89.0, "new"),
            ("Discover Plus Legacy Saved", "Dual Writer", 95.0, "recommended"),
        ]
        ids: dict[str, int] = {}
        for idx, (title, author, score, status) in enumerate(specs, start=1):
            cid = con.execute(
                "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
                "VALUES(?,?,?,?,?,?)",
                (title, author, score, status, source_id, f"legacy-only-{idx}"),
            ).lastrowid
            ids[title] = int(cid)
            con.execute(
                "INSERT OR REPLACE INTO candidate_quality(candidate_id,quality_status,quality_score) "
                "VALUES(?, 'accepted', 0.95)",
                (cid,),
            )

        # 1. Insert legacy Shortlist-only run/impressions for "Legacy Saved Only" and "Legacy Saved CSV".
        con.execute(
            "INSERT INTO recommendation_runs(id,policy,policy_version,candidate_count,metadata,created_at) "
            "VALUES('legacy-saved-only','legacy','legacy-v1',2,?,'2026-03-01T10:00:00+00:00')",
            (json.dumps({"status": "saved", "limit": 8}),),
        )
        for rank_idx, title in enumerate(("Legacy Saved Only", "Legacy Saved CSV"), start=1):
            con.execute(
                "INSERT INTO recommendation_impressions("
                "run_id,candidate_id,rank,propensity,score,presented_at,visible_at"
                ") VALUES('legacy-saved-only',?,?,1.0,90.0,'2026-03-01T10:00:00+00:00','2026-03-01T10:01:00+00:00')",
                (ids[title], rank_idx),
            )
            con.execute(
                "INSERT INTO recommendation_evidence_exposures("
                "run_id,candidate_id,identity_hash,rank,score,propensity,presented_at,candidate_snapshot_json"
                ") VALUES('legacy-saved-only',?,'hash-saved',?,90.0,1.0,'2026-03-01T10:00:00+00:00',?)",
                (ids[title], rank_idx, json.dumps({"status": "saved", "score": 90.0})),
            )

        # 2. Insert legacy mixed-page run where "Legacy Mixed New Only" had status='new' in snapshot.
        con.execute(
            "INSERT INTO recommendation_runs(id,policy,policy_version,candidate_count,metadata,created_at) "
            "VALUES('legacy-mixed-new','legacy','legacy-v1',1,?,'2026-03-02T10:00:00+00:00')",
            (json.dumps({"status": "all", "limit": 8}),),
        )
        con.execute(
            "INSERT INTO recommendation_impressions("
            "run_id,candidate_id,rank,propensity,score,presented_at,visible_at"
            ") VALUES('legacy-mixed-new',?,1,1.0,89.0,'2026-03-02T10:00:00+00:00','2026-03-02T10:01:00+00:00')",
            (ids["Legacy Mixed New Only"],),
        )
        con.execute(
            "INSERT INTO recommendation_evidence_exposures("
            "run_id,candidate_id,identity_hash,rank,score,propensity,presented_at,candidate_snapshot_json"
            ") VALUES('legacy-mixed-new',?,'hash-new',1,89.0,1.0,'2026-03-02T10:00:00+00:00',?)",
            (ids["Legacy Mixed New Only"], json.dumps({"status": "new", "score": 89.0})),
        )

        # 3. Insert both a valid Discover run (rank 4) and a newer legacy Shortlist run (rank 1)
        #    for "Discover Plus Legacy Saved".
        con.execute(
            "INSERT INTO recommendation_runs(id,policy,policy_version,candidate_count,metadata,created_at) "
            "VALUES('valid-discover-run','rating-neighborhood','v2',4,?,'2026-03-01T08:00:00+00:00')",
            (json.dumps({"status": "recommended", "limit": 8}),),
        )
        valid_discover_imp_id = con.execute(
            "INSERT INTO recommendation_impressions("
            "run_id,candidate_id,rank,propensity,score,presented_at,visible_at"
            ") VALUES('valid-discover-run',?,4,1.0,95.0,'2026-03-01T08:00:00+00:00','2026-03-01T08:01:00+00:00')",
            (ids["Discover Plus Legacy Saved"],),
        ).lastrowid
        con.execute(
            "INSERT INTO recommendation_evidence_exposures("
            "run_id,candidate_id,identity_hash,rank,score,propensity,presented_at,candidate_snapshot_json"
            ") VALUES('valid-discover-run',?,'hash-disc',4,95.0,1.0,'2026-03-01T08:00:00+00:00',?)",
            (
                ids["Discover Plus Legacy Saved"],
                json.dumps({"status": "recommended", "score": 95.0}),
            ),
        )
        con.execute(
            "INSERT INTO recommendation_runs(id,policy,policy_version,candidate_count,metadata,created_at) "
            "VALUES('legacy-saved-dual','legacy','legacy-v1',1,?,'2026-03-05T10:00:00+00:00')",
            (json.dumps({"status": "saved", "limit": 8}),),
        )
        con.execute(
            "INSERT INTO recommendation_impressions("
            "run_id,candidate_id,rank,propensity,score,presented_at,visible_at"
            ") VALUES('legacy-saved-dual',?,1,1.0,95.0,'2026-03-05T10:00:00+00:00','2026-03-05T10:01:00+00:00')",
            (ids["Discover Plus Legacy Saved"],),
        )
        con.execute(
            "INSERT INTO recommendation_evidence_exposures("
            "run_id,candidate_id,identity_hash,rank,score,propensity,presented_at,candidate_snapshot_json"
            ") VALUES('legacy-saved-dual',?,'hash-dual-saved',1,95.0,1.0,'2026-03-05T10:00:00+00:00',?)",
            (
                ids["Discover Plus Legacy Saved"],
                json.dumps({"status": "saved", "score": 95.0}),
            ),
        )

    headers = authenticated_headers()
    with TestClient(app, headers=headers) as client:
        saved_only_id = ids["Legacy Saved Only"]
        mixed_new_id = ids["Legacy Mixed New Only"]
        dual_id = ids["Discover Plus Legacy Saved"]

        # Feedback with omitted run_id, empty run_id="", and explicit legacy Shortlist run_id
        # must NEVER attribute an outcome to a legacy Shortlist-only or mixed-new-only impression!
        for target_id, legacy_run in (
            (saved_only_id, "legacy-saved-only"),
            (mixed_new_id, "legacy-mixed-new"),
        ):
            assert (
                client.post(
                    f"/api/recommendations/{target_id}/feedback",
                    json={"action": "reject", "run_id": ""},
                ).status_code
                == 200
            )
            assert (
                client.post(
                    f"/api/recommendations/{target_id}/feedback",
                    json={"action": "save", "run_id": legacy_run},
                ).status_code
                == 200
            )
            events = rows(
                "SELECT id, run_id, event_type FROM recommendation_events WHERE candidate_id=? ORDER BY id",
                (target_id,),
            )
            assert [(ev["event_type"], ev["run_id"]) for ev in events] == [
                ("reject", None),
                ("save", legacy_run),
            ]
            assert (
                row(
                    "SELECT COUNT(*) count FROM recommendation_outcomes o "
                    "JOIN recommendation_impressions i ON i.id = o.impression_id "
                    "WHERE i.candidate_id = ?",
                    (target_id,),
                )["count"]
                == 0
            )

            # Manual Mark Read + inline rating/date update + reconciliation must also produce zero outcomes.
            mark_res = client.post(
                f"/api/recommendations/{target_id}/read",
                json={"rating": 5},
            )
            assert mark_res.status_code == 200
            read_id = mark_res.json()["read_id"]
            edit_res = client.put(
                f"/api/reading-history/{read_id}",
                json={"rating": 1, "read_at": "2026-03-15"},
            )
            assert edit_res.status_code == 200
            updated_read = row("SELECT * FROM reads WHERE id=?", (int(read_id),))
            with transaction() as con:
                reconcile_read_outcomes_in_connection(
                    con, updated_read, read_at_updated=True
                )

            assert (
                row(
                    "SELECT COUNT(*) count FROM recommendation_outcomes o "
                    "JOIN recommendation_impressions i ON i.id = o.impression_id "
                    "WHERE i.candidate_id = ?",
                    (target_id,),
                )["count"]
                == 0
            )

        # CSV import / batch attribute_read_outcomes on Shortlist-only candidate produces zero outcomes.
        csv_payload = (
            b"Title,Author,My Rating,Date Read,Exclusive Shelf\n"
            b"Legacy Saved CSV,CSV Writer,5,2026/03/20,read\n"
        )
        assert import_goodreads_csv(csv_payload) == 1
        assert (
            row(
                "SELECT COUNT(*) count FROM recommendation_events WHERE candidate_id=?",
                (ids["Legacy Saved CSV"],),
            )["count"]
            == 0
        )
        assert (
            row(
                "SELECT COUNT(*) count FROM recommendation_outcomes o "
                "JOIN recommendation_impressions i ON i.id = o.impression_id "
                "WHERE i.candidate_id = ?",
                (ids["Legacy Saved CSV"],),
            )["count"]
            == 0
        )

        # Dual candidate: explicit legacy Shortlist run_id refuses attribution rather than
        # crediting the wrong slate, while omitted/empty run_id credits the valid Discover impression!
        with connect() as con:
            assert _find_latest_impression(con, dual_id, "legacy-saved-dual") is None
            assert _find_latest_impression(con, dual_id, "missing-run-id") is None
            assert _find_latest_impression(con, dual_id, "")["run_id"] == "valid-discover-run"
            assert _find_latest_impression(con, dual_id)["run_id"] == "valid-discover-run"

        explicit_legacy_fb = client.post(
            f"/api/recommendations/{dual_id}/feedback",
            json={"action": "reject", "run_id": "legacy-saved-dual"},
        )
        assert explicit_legacy_fb.status_code == 200
        explicit_legacy_dec_id = explicit_legacy_fb.json()["decision_id"]
        explicit_legacy_event = row(
            "SELECT id, run_id FROM recommendation_events WHERE event_key=?",
            (f"feedback:{explicit_legacy_dec_id}",),
        )
        assert explicit_legacy_event["run_id"] == "legacy-saved-dual"
        assert (
            row(
                "SELECT COUNT(*) count FROM recommendation_outcomes WHERE event_id=?",
                (explicit_legacy_event["id"],),
            )["count"]
            == 0
        )

        assert (
            client.post(
                f"/api/recommendations/{dual_id}/feedback",
                json={"action": "restore", "run_id": ""},
            ).status_code
            == 200
        )
        dual_fb = client.post(
            f"/api/recommendations/{dual_id}/feedback",
            json={"action": "save", "run_id": ""},
        )
        assert dual_fb.status_code == 200
        dual_dec_id = dual_fb.json()["decision_id"]
        dual_event = row(
            "SELECT id, run_id FROM recommendation_events WHERE event_key=?",
            (f"feedback:{dual_dec_id}",),
        )
        assert dual_event["run_id"] is None
        dual_outcome = row(
            "SELECT impression_id, label_kind FROM recommendation_outcomes WHERE event_id=?",
            (dual_event["id"],),
        )
        assert dual_outcome == {
            "impression_id": int(valid_discover_imp_id),
            "label_kind": "explicit_feedback",
        }

    # Offline evaluation loader includes only valid discovery runs and excludes legacy Shortlist runs.
    eval_rows = evaluation.load_rows(database)
    assert {item["run_id"] for item in eval_rows} == {"valid-discover-run"}


def _seed_exploration_candidates(candidate_count: int = 20) -> list[int]:
    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE is_default=1 LIMIT 1"
        ).fetchone()[0]
        con.execute("DELETE FROM recommendation_runs")
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM candidate_quality")
        con.execute("DELETE FROM reads")
        created_ids: list[int] = []
        for idx in range(1, candidate_count + 1):
            cid = con.execute(
                "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
                "VALUES(?,?,?,?,?,?)",
                (
                    f"Explore Book {idx:02d}",
                    f"Unique Author {idx:02d}",
                    float(100 - idx),
                    "recommended",
                    source_id,
                    f"explore-book-{idx:02d}",
                ),
            ).lastrowid
            created_ids.append(int(cid))
            con.execute(
                "INSERT OR REPLACE INTO candidate_quality(candidate_id,quality_status,quality_score) "
                "VALUES(?, 'accepted', 0.95)",
                (cid,),
            )
    return created_ids


def test_discovery_seed_reuse_requires_caller_profile_and_exact_session(
    database, monkeypatch
):
    import hashlib
    from afterword_engine import profiles
    from afterword_engine.exploration import epsilon_tail_explore
    from afterword_engine.main import (
        _exploration_rng,
        _prepare_tracked_recommendations,
        tracked_recommendations_page,
    )
    from afterword_engine.tenancy import profile_scope, session_scope

    monkeypatch.setattr(settings, "exploration_enabled", True)
    monkeypatch.setattr(settings, "exploration_epsilon", 1.0)
    monkeypatch.setattr(settings, "exploration_stable_top_k", 2)

    profiles.initialize_auth()
    admin = profiles.create_first_admin(
        "seed-owner-admin", "test-password-with-sufficient-length"
    )
    alice = profiles.create_account(
        "seed-alice", "test-password-with-sufficient-length"
    )
    bob = profiles.create_account(
        "seed-bob", "test-password-with-sufficient-length"
    )

    session_a_raw, _ = profiles.create_session(alice["id"])
    session_b_raw, _ = profiles.create_session(alice["id"])
    bob_session_raw, _ = profiles.create_session(bob["id"])
    alice_token_one = profiles.create_profile_api_token(
        alice["profile_id"], "Alice Token One"
    )
    alice_token_two = profiles.create_profile_api_token(
        alice["profile_id"], "Alice Token Two"
    )

    alice_sess_a_id = (
        f"sess:{hashlib.sha256(session_a_raw.encode('utf-8')).hexdigest()[:24]}"
    )
    alice_sess_b_id = (
        f"sess:{hashlib.sha256(session_b_raw.encode('utf-8')).hexdigest()[:24]}"
    )
    bob_sess_id = (
        f"sess:{hashlib.sha256(bob_session_raw.encode('utf-8')).hexdigest()[:24]}"
    )
    alice_tok_one_id = f"api-token:{int(alice_token_one['id']):06d}"
    alice_tok_two_id = f"api-token:{int(alice_token_two['id']):06d}"

    with profile_scope(alice["profile_id"]):
        initialize()
        alice_candidate_ids = _seed_exploration_candidates(20)
    with profile_scope(bob["profile_id"]):
        initialize()
        bob_candidate_ids = _seed_exploration_candidates(20)
    assert admin["profile_id"] == "legacy"

    # 1. Owned runs: same authenticated profile and exact session reuses seed
    #    both via explicit seed_run_id and implicit offset > 0 recent_runs,
    #    partitioning the explored discovery pool cleanly across pages.
    with TestClient(app) as client:
        headers_a = {"x-bookward-session": session_a_raw}
        headers_b = {"x-bookward-session": session_b_raw}
        headers_bob = {"x-bookward-session": bob_session_raw}
        headers_tok_1 = {"Authorization": f"Bearer {alice_token_one['token']}"}
        headers_tok_2 = {"Authorization": f"Bearer {alice_token_two['token']}"}

        page_a1 = client.get(
            "/api/recommendations",
            params={"status": "recommended", "limit": 6, "offset": 0},
            headers=headers_a,
        )
        assert page_a1.status_code == 200
        run_a1 = page_a1.headers["X-Bookward-Recommendation-Run"]

        page_a2 = client.get(
            "/api/recommendations",
            params={
                "status": "recommended",
                "limit": 6,
                "offset": 6,
                "seed_run_id": run_a1,
            },
            headers=headers_a,
        )
        assert page_a2.status_code == 200
        run_a2 = page_a2.headers["X-Bookward-Recommendation-Run"]

        # Implicit offset > 0 within the exact same profile + session also reuses owned seed.
        page_a3 = client.get(
            "/api/recommendations",
            params={"status": "recommended", "limit": 8, "offset": 12},
            headers=headers_a,
        )
        assert page_a3.status_code == 200
        run_a3 = page_a3.headers["X-Bookward-Recommendation-Run"]

        full_a = client.get(
            "/api/recommendations",
            params={
                "status": "recommended",
                "limit": 20,
                "offset": 0,
                "seed_run_id": run_a1,
            },
            headers=headers_a,
        )
        assert full_a.status_code == 200

        with profile_scope(alice["profile_id"]):
            row_a1 = row(
                "SELECT session_id, metadata FROM recommendation_runs WHERE id=?",
                (run_a1,),
            )
            row_a2 = row(
                "SELECT session_id, metadata FROM recommendation_runs WHERE id=?",
                (run_a2,),
            )
            row_a3 = row(
                "SELECT session_id, metadata FROM recommendation_runs WHERE id=?",
                (run_a3,),
            )
        meta_a1 = json.loads(row_a1["metadata"])
        meta_a2 = json.loads(row_a2["metadata"])
        meta_a3 = json.loads(row_a3["metadata"])
        assert row_a1["session_id"] == alice_sess_a_id
        assert row_a2["session_id"] == alice_sess_a_id
        assert row_a3["session_id"] == alice_sess_a_id
        assert meta_a1["profile_id"] == alice["profile_id"]
        assert meta_a2["profile_id"] == alice["profile_id"]
        assert meta_a3["profile_id"] == alice["profile_id"]
        assert meta_a1["exploration_seed"] == run_a1
        assert meta_a2["exploration_seed"] == run_a1
        assert meta_a3["exploration_seed"] == run_a1

        paged_ids = [
            item["id"]
            for item in [*page_a1.json(), *page_a2.json(), *page_a3.json()]
        ]
        assert paged_ids == [item["id"] for item in full_a.json()]
        assert sorted(paged_ids) == sorted(alice_candidate_ids)

        # Owned API token session on /api/v1/recommendations reuses its own seed across pages.
        tok_p1 = client.get(
            "/api/v1/recommendations",
            params={"status": "recommended", "limit": 6, "offset": 0},
            headers=headers_tok_1,
        )
        assert tok_p1.status_code == 200
        run_tok_1 = tok_p1.headers["X-Bookward-Recommendation-Run"]
        tok_p2 = client.get(
            "/api/v1/recommendations",
            params={
                "status": "recommended",
                "limit": 6,
                "offset": 6,
                "seed_run_id": run_tok_1,
            },
            headers=headers_tok_1,
        )
        assert tok_p2.status_code == 200
        run_tok_2 = tok_p2.headers["X-Bookward-Recommendation-Run"]
        with profile_scope(alice["profile_id"]):
            tok_row_2 = row(
                "SELECT session_id, metadata FROM recommendation_runs WHERE id=?",
                (run_tok_2,),
            )
        assert tok_row_2["session_id"] == alice_tok_one_id
        assert json.loads(tok_row_2["metadata"])["exploration_seed"] == run_tok_1

        # 2. Different sessions within the SAME profile:
        #    session_b in alice's profile MUST NOT reuse session_a's seed or scope,
        #    nor adopt run_a1 as a fallback seed, nor reuse session_a's recent_runs.
        cross_sess_seeded = client.get(
            "/api/recommendations",
            params={
                "status": "recommended",
                "limit": 20,
                "offset": 0,
                "seed_run_id": run_a1,
            },
            headers=headers_b,
        )
        assert cross_sess_seeded.status_code == 200
        run_b_seeded = cross_sess_seeded.headers["X-Bookward-Recommendation-Run"]

        # Remove run_b_seeded before testing offset > 0 so recent_runs in alice's DB
        # contains ONLY session_a and token_1 runs — session_b must NOT reuse them!
        with profile_scope(alice["profile_id"]):
            row_b_seeded = dict(
                row(
                    "SELECT session_id, metadata FROM recommendation_runs WHERE id=?",
                    (run_b_seeded,),
                )
            )
            with transaction() as con:
                con.execute(
                    "DELETE FROM recommendation_runs WHERE id=?", (run_b_seeded,)
                )
        meta_b_seeded = json.loads(row_b_seeded["metadata"])
        assert row_b_seeded["session_id"] == alice_sess_b_id
        assert meta_b_seeded["profile_id"] == alice["profile_id"]
        assert meta_b_seeded["exploration_seed"] == run_b_seeded
        assert meta_b_seeded["exploration_seed"] != run_a1

        # Verify session_b's served slate used caller-derived scope f"{alice_profile}:{alice_sess_b_id}"
        # (never session_a's scope or seed).
        base_slate = [
            {"id": cid, "score": float(100 - idx)}
            for idx, cid in enumerate(alice_candidate_ids, start=1)
        ]
        expected_b_order = [
            item["id"]
            for item in epsilon_tail_explore(
                base_slate,
                epsilon=1.0,
                stable_top_k=2,
                rng=_exploration_rng(
                    f"{alice['profile_id']}:{alice_sess_b_id}",
                    meta_b_seeded["exploration_seed"],
                ),
            )
        ]
        assert [item["id"] for item in cross_sess_seeded.json()] == expected_b_order
        assert [item["id"] for item in cross_sess_seeded.json()] != [
            item["id"] for item in full_a.json()
        ]

        cross_sess_offset = client.get(
            "/api/recommendations",
            params={"status": "recommended", "limit": 6, "offset": 6},
            headers=headers_b,
        )
        assert cross_sess_offset.status_code == 200
        run_b_offset = cross_sess_offset.headers["X-Bookward-Recommendation-Run"]
        with profile_scope(alice["profile_id"]):
            row_b_offset = row(
                "SELECT session_id, metadata FROM recommendation_runs WHERE id=?",
                (run_b_offset,),
            )
        meta_b_offset = json.loads(row_b_offset["metadata"])
        assert row_b_offset["session_id"] == alice_sess_b_id
        assert meta_b_offset["exploration_seed"] == run_b_offset
        assert meta_b_offset["exploration_seed"] not in {run_a1, run_tok_1}

        # Different API token within the same profile also rejects sibling token/session seeds.
        cross_tok = client.get(
            "/api/v1/recommendations",
            params={
                "status": "recommended",
                "limit": 6,
                "offset": 6,
                "seed_run_id": run_tok_1,
            },
            headers=headers_tok_2,
        )
        assert cross_tok.status_code == 200
        run_tok_two = cross_tok.headers["X-Bookward-Recommendation-Run"]
        with profile_scope(alice["profile_id"]):
            row_tok_two = row(
                "SELECT session_id, metadata FROM recommendation_runs WHERE id=?",
                (run_tok_two,),
            )
        assert row_tok_two["session_id"] == alice_tok_two_id
        assert json.loads(row_tok_two["metadata"])["exploration_seed"] == run_tok_two

        # Cross-profile reference: bob passing alice's run_a1 uses bob's caller-scoped fallback,
        # never run_a1 or alice's scope.
        cross_profile = client.get(
            "/api/recommendations",
            params={
                "status": "recommended",
                "limit": 20,
                "offset": 0,
                "seed_run_id": run_a1,
            },
            headers=headers_bob,
        )
        assert cross_profile.status_code == 200
        run_bob = cross_profile.headers["X-Bookward-Recommendation-Run"]
        with profile_scope(bob["profile_id"]):
            row_bob = row(
                "SELECT session_id, metadata FROM recommendation_runs WHERE id=?",
                (run_bob,),
            )
        meta_bob = json.loads(row_bob["metadata"])
        assert row_bob["session_id"] == bob_sess_id
        assert meta_bob["profile_id"] == bob["profile_id"]
        assert meta_bob["exploration_seed"] == run_bob
        assert meta_bob["exploration_seed"] != run_a1
        assert sorted(item["id"] for item in cross_profile.json()) == sorted(
            bob_candidate_ids
        )

        # Even if a run row inside bob's DB had bob's session_id but mismatched profile_id metadata,
        # ownership is rejected and caller-scoped fallback is used.
        with profile_scope(bob["profile_id"]), transaction() as con:
            con.execute(
                "INSERT INTO recommendation_runs(id,policy,policy_version,session_id,candidate_count,metadata) "
                "VALUES('foreign-profile-run','rating-neighborhood','v2',?,4,?)",
                (
                    bob_sess_id,
                    json.dumps(
                        {
                            "status": "recommended",
                            "profile_id": alice["profile_id"],
                            "exploration_seed": "foreign-profile-seed-1234",
                        }
                    ),
                ),
            )
        foreign_meta_resp = client.get(
            "/api/recommendations",
            params={
                "status": "recommended",
                "limit": 6,
                "offset": 6,
                "seed_run_id": "foreign-profile-run",
            },
            headers=headers_bob,
        )
        assert foreign_meta_resp.status_code == 200
        foreign_meta_run = foreign_meta_resp.headers["X-Bookward-Recommendation-Run"]
        with profile_scope(bob["profile_id"]):
            foreign_meta_row = row(
                "SELECT session_id, metadata FROM recommendation_runs WHERE id=?",
                (foreign_meta_run,),
            )
        assert (
            json.loads(foreign_meta_row["metadata"])["exploration_seed"]
            == foreign_meta_run
        )

        # 3. Missing session metadata (stored run missing session_id AND caller missing session_id):
        with profile_scope(alice["profile_id"]), transaction() as con:
            con.execute("DELETE FROM recommendation_runs")
            con.execute(
                "INSERT INTO recommendation_runs(id,policy,policy_version,session_id,candidate_count,metadata) "
                "VALUES('missing-sess-run','rating-neighborhood','v2','',6,?)",
                (
                    json.dumps(
                        {
                            "status": "recommended",
                            "profile_id": alice["profile_id"],
                            "exploration_seed": "missing-sess-seed-9999",
                        }
                    ),
                ),
            )

        # 3a. Authenticated caller referencing a stored run with missing session_id ('')
        #     via explicit seed_run_id OR via implicit offset > 0 recent_runs:
        missing_stored_seeded = client.get(
            "/api/recommendations",
            params={
                "status": "recommended",
                "limit": 6,
                "offset": 6,
                "seed_run_id": "missing-sess-run",
            },
            headers=headers_a,
        )
        assert missing_stored_seeded.status_code == 200
        run_after_missing_seeded = missing_stored_seeded.headers[
            "X-Bookward-Recommendation-Run"
        ]
        with profile_scope(alice["profile_id"]):
            row_after_missing_seeded = dict(
                row(
                    "SELECT session_id, metadata FROM recommendation_runs WHERE id=?",
                    (run_after_missing_seeded,),
                )
            )
            with transaction() as con:
                con.execute(
                    "DELETE FROM recommendation_runs WHERE id=?",
                    (run_after_missing_seeded,),
                )
        assert row_after_missing_seeded["session_id"] == alice_sess_a_id
        assert (
            json.loads(row_after_missing_seeded["metadata"])["exploration_seed"]
            == run_after_missing_seeded
        )

        missing_stored_offset = client.get(
            "/api/recommendations",
            params={"status": "recommended", "limit": 6, "offset": 6},
            headers=headers_a,
        )
        assert missing_stored_offset.status_code == 200
        run_after_missing_offset = missing_stored_offset.headers[
            "X-Bookward-Recommendation-Run"
        ]
        with profile_scope(alice["profile_id"]):
            row_after_missing_offset = dict(
                row(
                    "SELECT session_id, metadata FROM recommendation_runs WHERE id=?",
                    (run_after_missing_offset,),
                )
            )
        assert row_after_missing_offset["session_id"] == alice_sess_a_id
        assert (
            json.loads(row_after_missing_offset["metadata"])["exploration_seed"]
            == run_after_missing_offset
        )

        # Non-discovery or blank-metadata runs in the same profile + session are also rejected.
        with profile_scope(alice["profile_id"]), transaction() as con:
            con.execute(
                "INSERT INTO recommendation_runs(id,policy,policy_version,session_id,candidate_count,metadata) "
                "VALUES('non-disc-owned-sess','rating-neighborhood','v2',?,4,?)",
                (
                    alice_sess_a_id,
                    json.dumps(
                        {
                            "status": "saved",
                            "profile_id": alice["profile_id"],
                            "exploration_seed": "saved-seed-should-not-reuse",
                        }
                    ),
                ),
            )
            con.execute(
                "INSERT INTO recommendation_runs(id,policy,policy_version,session_id,candidate_count,metadata) "
                "VALUES('blank-meta-owned-sess','rating-neighborhood','v2',?,4,'')",
                (alice_sess_a_id,),
            )
        for uneligible_id in ("non-disc-owned-sess", "blank-meta-owned-sess"):
            resp_uneligible = client.get(
                "/api/recommendations",
                params={
                    "status": "recommended",
                    "limit": 6,
                    "offset": 6,
                    "seed_run_id": uneligible_id,
                },
                headers=headers_a,
            )
            assert resp_uneligible.status_code == 200
            uneligible_new_run = resp_uneligible.headers["X-Bookward-Recommendation-Run"]
            with profile_scope(alice["profile_id"]):
                uneligible_row = row(
                    "SELECT metadata FROM recommendation_runs WHERE id=?",
                    (uneligible_new_run,),
                )
            assert (
                json.loads(uneligible_row["metadata"])["exploration_seed"]
                == uneligible_new_run
            )

    # 3b. Caller missing session metadata (both against an owned-session run and against
    #     a stored run whose session_id is also '', ensuring '' == '' never matches,
    #     and keeping exploration_scope and run_session_id derived from the caller):
    with profile_scope(alice["profile_id"]), session_scope(None):
        prepared_against_owned = _prepare_tracked_recommendations(
            status="recommended",
            limit=6,
            offset=6,
            seed_run_id=run_after_missing_offset,
        )
        assert prepared_against_owned["run_session_id"] == ""
        assert prepared_against_owned["exploration_scope"] == f"{alice['profile_id']}:"
        assert (
            prepared_against_owned["exploration_seed"]
            == prepared_against_owned["planned_run_id"]
        )

        prepared_against_blank = _prepare_tracked_recommendations(
            status="recommended",
            limit=6,
            offset=6,
            seed_run_id="missing-sess-run",
        )
        assert prepared_against_blank["run_session_id"] == ""
        assert prepared_against_blank["exploration_scope"] == f"{alice['profile_id']}:"
        assert (
            prepared_against_blank["exploration_seed"]
            == prepared_against_blank["planned_run_id"]
        )

        _, unowned_run_id, _ = tracked_recommendations_page(
            status="recommended",
            limit=6,
            offset=6,
            seed_run_id=run_after_missing_offset,
        )
        unowned_row = row(
            "SELECT session_id, metadata FROM recommendation_runs WHERE id=?",
            (unowned_run_id,),
        )
        assert unowned_row["session_id"] == ""
        assert (
            json.loads(unowned_row["metadata"])["exploration_seed"] == unowned_run_id
        )

    # 3c. Caller without authenticated profile_scope or with cross-profile connection
    #     never reuses a stored seed and keeps ranking scope derived from caller.
    prepared_unauth = _prepare_tracked_recommendations(
        status="recommended",
        limit=6,
        offset=6,
        session_id=alice_sess_a_id,
        seed_run_id=run_after_missing_offset,
    )
    assert prepared_unauth["exploration_scope"] == f"legacy:{alice_sess_a_id}"
    assert prepared_unauth["exploration_seed"] == prepared_unauth["planned_run_id"]

    with profile_scope(alice["profile_id"]), connect() as alice_con:
        with profile_scope(bob["profile_id"]), session_scope(alice_sess_a_id):
            prepared_cross_con = _prepare_tracked_recommendations(
                connection=alice_con,
                status="recommended",
                limit=6,
                offset=6,
                seed_run_id=run_after_missing_offset,
            )
            assert (
                prepared_cross_con["exploration_scope"]
                == f"{bob['profile_id']}:{alice_sess_a_id}"
            )
            assert (
                prepared_cross_con["exploration_seed"]
                == prepared_cross_con["planned_run_id"]
            )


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


def test_run_ownership_when_filters_change_and_named_profile_seed_boundary(
    tmp_path, monkeypatch
):
    from fastapi.testclient import TestClient
    from afterword_engine import profiles
    from afterword_engine.config import settings
    from afterword_engine.database import initialize, row, rows, transaction
    from afterword_engine.main import app, tracked_recommendations_page
    from afterword_engine.tenancy import profile_scope, session_scope

    monkeypatch.setattr(settings, "db", str(tmp_path / "filter-run-ownership.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    monkeypatch.setattr(settings, "llm_rerank_enabled", False)
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)

    profiles.initialize_auth()
    profiles.create_first_admin("owner", "owner-password-with-enough-length")
    alice = profiles.create_account("alice", "alice-password-with-enough-length")
    bob = profiles.create_account("bob", "bob-password-with-enough-length")
    alice_token, alice_sess = profiles.create_session(alice["id"])
    alice_sess_id = str(alice_sess["id"])
    with profile_scope("legacy"):
        initialize(seed_demo=False)

    book_ids: dict[str, int] = {}
    with profile_scope(alice["profile_id"]):
        initialize(seed_demo=False)
        with transaction() as con:
            source_id = con.execute("SELECT id FROM sources LIMIT 1").fetchone()[0]
            con.execute("UPDATE sources SET enabled=1 WHERE id=?", (source_id,))
            for idx, (title, author, score, genres) in enumerate(
                [
                    ("Fantasy Crown", "Author F1", 94.0, ["Fantasy"]),
                    ("Cyber Signal", "Author C1", 92.0, ["Cyberpunk"]),
                    ("Fantasy Spire", "Author F2", 90.0, ["Fantasy"]),
                    ("Fantasy Harbor", "Author F3", 88.0, ["Fantasy"]),
                ],
                start=1,
            ):
                cur = con.execute(
                    "INSERT INTO candidates(title,author,score,status,source_id,normalized_key,genres,explanation) "
                    "VALUES(?,?,?,'recommended',?,?,?,?)",
                    (
                        title,
                        author,
                        score,
                        source_id,
                        f"own-{idx}",
                        json.dumps(genres),
                        json.dumps(["Base match"]),
                    ),
                )
                cid = int(cur.lastrowid)
                book_ids[title] = cid
                con.execute(
                    "INSERT OR REPLACE INTO candidate_quality(candidate_id,quality_status,quality_score) "
                    "VALUES(?, 'accepted', 1.0)",
                    (cid,),
                )

    with TestClient(app, headers={"x-bookward-session": alice_token}) as client:
        # 1. Unfiltered Discover establishes run_u1.
        u1 = client.get(
            "/api/recommendations",
            params={"status": "recommended", "limit": 4, "offset": 0},
        )
        assert u1.status_code == 200
        run_u1 = u1.headers["x-bookward-recommendation-run"]

        # 2. Switch to Filter A (Fantasy, limit=2): establishes run_fa_p1 (page 1) and run_fa_p2 (page 2).
        fa_p1 = client.get(
            "/api/recommendations",
            params={
                "status": "recommended",
                "genre": "Fantasy",
                "limit": 2,
                "offset": 0,
                "seed_run_id": run_u1,
            },
        )
        assert fa_p1.status_code == 200
        assert fa_p1.headers["x-bookward-has-more"] == "true"
        run_fa_p1 = fa_p1.headers["x-bookward-recommendation-run"]
        assert run_fa_p1 != run_u1

        fa_p2 = client.get(
            "/api/recommendations",
            params={
                "status": "recommended",
                "genre": "Fantasy",
                "limit": 2,
                "offset": 2,
                "seed_run_id": run_fa_p1,
            },
        )
        assert fa_p2.status_code == 200
        assert fa_p2.headers["x-bookward-has-more"] == "false"
        run_fa_p2 = fa_p2.headers["x-bookward-recommendation-run"]
        assert run_fa_p2 not in {run_u1, run_fa_p1}
        assert [b["title"] for b in fa_p2.json()] == ["Fantasy Harbor"]

        # 3. Switch to Filter B (Cyberpunk): establishes run_fb.
        fb = client.get(
            "/api/recommendations",
            params={
                "status": "recommended",
                "genre": "Cyberpunk",
                "limit": 2,
                "offset": 0,
                "seed_run_id": run_u1,
            },
        )
        assert fb.status_code == 200
        assert fb.headers["x-bookward-has-more"] == "false"
        run_fb = fb.headers["x-bookward-recommendation-run"]
        assert run_fb not in {run_u1, run_fa_p1, run_fa_p2}
        assert [b["title"] for b in fb.json()] == ["Cyber Signal"]

        # 4. Visibility + Shortlist on Fantasy Harbor under run_fa_p2 attributes strictly to run_fa_p2 (not run_u1).
        vis_fa2 = client.post(
            "/api/telemetry/events",
            json={
                "events": [
                    {
                        "event_key": "vis-harbor-fa2",
                        "candidate_id": book_ids["Fantasy Harbor"],
                        "run_id": run_fa_p2,
                        "event_type": "visible",
                    }
                ]
            },
        )
        assert vis_fa2.status_code == 200
        save_fa2 = client.post(
            f"/api/recommendations/{book_ids['Fantasy Harbor']}/feedback",
            json={"action": "save", "run_id": run_fa_p2},
        )
        assert save_fa2.status_code == 200

        # 5. Stale cross-filter run_id (sending run_fa_p1 for Cyber Signal, which was NEVER in Fantasy run_fa_p1)
        #    is rejected with HTTP 400 and must NOT fall through and misattribute to run_u1 or run_fb!
        stale_vis = client.post(
            "/api/telemetry/events",
            json={
                "events": [
                    {
                        "event_key": "vis-cyber-stale",
                        "candidate_id": book_ids["Cyber Signal"],
                        "run_id": run_fa_p1,
                        "event_type": "visible",
                    }
                ]
            },
        )
        assert stale_vis.status_code == 400
        stale_fb = client.post(
            f"/api/recommendations/{book_ids['Cyber Signal']}/feedback",
            json={"action": "save", "run_id": run_fa_p1},
        )
        assert stale_fb.status_code == 400

        # Now triage Cyber Signal with its true Filter B run_id (run_fb) -> attributes strictly to run_fb.
        reject_fb = client.post(
            f"/api/recommendations/{book_ids['Cyber Signal']}/feedback",
            json={"action": "reject", "run_id": run_fb},
        )
        assert reject_fb.status_code == 200

    with profile_scope(alice["profile_id"]):
        # Verify Fantasy Harbor visible_at and outcome belong exclusively to run_fa_p2.
        harbor_u1_imp = row(
            "SELECT visible_at FROM recommendation_impressions WHERE run_id=? AND candidate_id=?",
            (run_u1, book_ids["Fantasy Harbor"]),
        )
        harbor_fa2_imp = row(
            "SELECT visible_at, rank FROM recommendation_impressions WHERE run_id=? AND candidate_id=?",
            (run_fa_p2, book_ids["Fantasy Harbor"]),
        )
        assert harbor_u1_imp["visible_at"] is None
        assert harbor_fa2_imp["visible_at"] is not None
        assert harbor_fa2_imp["rank"] == 3

        harbor_outcomes = rows(
            "SELECT i.run_id, o.label_kind, o.label "
            "FROM recommendation_outcomes o "
            "JOIN recommendation_impressions i ON i.id = o.impression_id "
            "WHERE i.candidate_id=?",
            (book_ids["Fantasy Harbor"],),
        )
        assert harbor_outcomes == [
            {"run_id": run_fa_p2, "label_kind": "explicit_feedback", "label": 1.0}
        ]

        # Verify Cyber Signal stale run_fa_p1 visibility did not touch run_u1 or run_fb, and reject bound to run_fb.
        cyber_u1_imp = row(
            "SELECT visible_at FROM recommendation_impressions WHERE run_id=? AND candidate_id=?",
            (run_u1, book_ids["Cyber Signal"]),
        )
        cyber_fb_imp = row(
            "SELECT visible_at, rank FROM recommendation_impressions WHERE run_id=? AND candidate_id=?",
            (run_fb, book_ids["Cyber Signal"]),
        )
        assert cyber_u1_imp["visible_at"] is None
        assert cyber_fb_imp["visible_at"] is None
        assert cyber_fb_imp["rank"] == 1
        cyber_outcomes = rows(
            "SELECT i.run_id, o.label_kind, o.label "
            "FROM recommendation_outcomes o "
            "JOIN recommendation_impressions i ON i.id = o.impression_id "
            "WHERE i.candidate_id=?",
            (book_ids["Cyber Signal"],),
        )
        assert cyber_outcomes == [
            {"run_id": run_fb, "label_kind": "explicit_feedback", "label": 0.0}
        ]

        # 6. Stored run seed profile boundary: a stored run row missing metadata.profile_id
        #    (or stamped with bob's profile_id) is rejected when Alice requests seed_run_id.
        with transaction() as con:
            con.execute(
                "INSERT INTO recommendation_runs(id, policy, policy_version, session_id, candidate_count, metadata, created_at) "
                "VALUES(?, 'rank_v2', '2.0', ?, 2, ?, '2026-11-01T00:00:00Z')",
                ("run-untagged-seed", alice_sess_id, json.dumps({"exploration_seed": "seed-untagged"})),
            )
            con.execute(
                "INSERT INTO recommendation_runs(id, policy, policy_version, session_id, candidate_count, metadata, created_at) "
                "VALUES(?, 'rank_v2', '2.0', ?, 2, ?, '2026-11-01T00:00:00Z')",
                (
                    "run-bob-tagged-seed",
                    alice_sess_id,
                    json.dumps({"profile_id": bob["profile_id"], "exploration_seed": "seed-bob"}),
                ),
            )
        with session_scope(alice_sess_id):
            _, minted_from_untagged, _ = tracked_recommendations_page(
                status="recommended",
                limit=2,
                offset=0,
                seed_run_id="run-untagged-seed",
            )
            _, minted_from_bob_tag, _ = tracked_recommendations_page(
                status="recommended",
                limit=2,
                offset=0,
                seed_run_id="run-bob-tagged-seed",
            )
        meta_untagged = json.loads(
            row("SELECT metadata FROM recommendation_runs WHERE id=?", (minted_from_untagged,))["metadata"]
        )
        meta_bob_tag = json.loads(
            row("SELECT metadata FROM recommendation_runs WHERE id=?", (minted_from_bob_tag,))["metadata"]
        )
        assert meta_untagged["exploration_seed"] == minted_from_untagged
        assert meta_untagged["profile_id"] == alice["profile_id"]
        assert meta_bob_tag["exploration_seed"] == minted_from_bob_tag
        assert meta_bob_tag["profile_id"] == alice["profile_id"]
