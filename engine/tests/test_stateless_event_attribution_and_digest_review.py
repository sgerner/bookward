"""Tests for stateless event attribution, local-midnight read cutoffs, guarded digest review, and /api/v1 guards."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from afterword_engine.config import settings
from afterword_engine.database import connect, initialize, row, rows, transaction
from afterword_engine.decision_evidence import load_decision_evidence
from afterword_engine.evaluation import _is_undo_compensation_event as eval_is_undo
from afterword_engine.event_reversals import (
    event_not_undo_compensation_sql,
    is_undo_compensation_event,
)
from afterword_engine.learning import (
    _impression_cutoff_us,
    _impression_precedes,
    attribute_read_outcomes,
    create_recommendation_run,
)
from afterword_engine.main import _record_librarr_import_in_connection, app
from auth_helpers import authenticated_headers


@pytest.fixture()
def database(tmp_path):
    settings.db = str(tmp_path / "stateless_attribution.db")
    initialize()


def _seed_candidate(
    con,
    *,
    title: str,
    author: str,
    score: float,
    status: str = "recommended",
    genres: list[str] | None = None,
) -> int:
    source_row = con.execute("SELECT id FROM sources ORDER BY id LIMIT 1").fetchone()
    if source_row is None:
        source_id = int(
            con.execute(
                "INSERT INTO sources(name,url,kind,enabled,is_default) VALUES('Test Feed','https://feed.example/rss','rss',1,1)"
            ).lastrowid
        )
    else:
        source_id = int(source_row["id"])
    cid = int(
        con.execute(
            "INSERT INTO candidates("
            "source_id,title,author,normalized_key,description,genres,score,explanation,status"
            ") VALUES(?,?,?,?,?,?,?,?,?)",
            (
                source_id,
                title,
                author,
                f"{title.lower()}::{author.lower()}",
                f"Synopsis for {title}",
                json.dumps(genres or ["Science Fiction"]),
                score,
                json.dumps(["Matches taste profile"]),
                status,
            ),
        ).lastrowid
    )
    con.execute(
        "INSERT OR REPLACE INTO candidate_quality(candidate_id,quality_status,quality_score,metadata_confidence,flags_json) "
        "VALUES(?,'accepted',0.95,0.9,'[]')",
        (cid,),
    )
    return cid


def test_mark_read_explicit_run_id_attributes_rank_12_over_later_rank_1(database):
    with transaction() as con:
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM candidate_quality")
        target_id = _seed_candidate(con, title="Rank Twelve Book", author="Author Twelve", score=81.0)
        filler_ids = [
            _seed_candidate(con, title=f"Filler {idx}", author=f"Writer {idx}", score=95.0 - idx)
            for idx in range(1, 12)
        ]

    # Run 1: target is at rank 12.
    slate_1 = [
        {"id": cid, "score": 95.0 - idx, "status": "recommended", "propensity": 1.0}
        for idx, cid in enumerate(filler_ids, start=1)
    ] + [{"id": target_id, "score": 81.0, "status": "recommended", "propensity": 1.0}]
    run_rank_12 = create_recommendation_run(slate_1, status="recommended", limit=12, offset=0)

    # Later Run 2: target is promoted to rank 1.
    slate_2 = [{"id": target_id, "score": 99.0, "status": "recommended", "propensity": 1.0}]
    run_rank_1 = create_recommendation_run(slate_2, status="recommended", limit=12, offset=0)
    assert run_rank_1 != run_rank_12

    with TestClient(app, headers=authenticated_headers()) as client:
        # Invalid/unknown run_id is rejected with 400.
        bad = client.post(
            f"/api/recommendations/{target_id}/read",
            json={"rating": 5, "run_id": "nonexistent-run-id-0000"},
        )
        assert bad.status_code == 400

        res = client.post(
            f"/api/recommendations/{target_id}/read",
            json={"rating": 5, "run_id": run_rank_12},
        )
        assert res.status_code == 200

    outcome = row(
        "SELECT i.run_id, i.rank, o.label_kind, o.label "
        "FROM recommendation_outcomes o "
        "JOIN recommendation_impressions i ON i.id=o.impression_id "
        "WHERE i.candidate_id=?",
        (target_id,),
    )
    assert outcome == {
        "run_id": run_rank_12,
        "rank": 12,
        "label_kind": "rating_positive",
        "label": 1.0,
    }


@respx.mock
def test_shortlist_hydrates_active_save_run_id_and_attributes_librarr_import(database):
    with transaction() as con:
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM candidate_quality")
        con.execute(
            "INSERT OR REPLACE INTO settings(key,value) VALUES('librarr_url','http://librarr:5050')"
        )
        con.execute(
            "INSERT OR REPLACE INTO settings(key,value) VALUES('librarr_api_key','secret-key')"
        )
        target_id = _seed_candidate(con, title="Shortlist Origin Book", author="Origin Author", score=88.0)

    run_1 = create_recommendation_run(
        [{"id": target_id, "score": 88.0, "status": "recommended", "propensity": 1.0}],
        status="recommended",
        limit=10,
        offset=0,
    )
    run_2 = create_recommendation_run(
        [{"id": target_id, "score": 91.0, "status": "recommended", "propensity": 1.0}],
        status="recommended",
        limit=10,
        offset=0,
    )

    respx.post("http://librarr:5050/api/wishlist").mock(
        return_value=httpx.Response(200, json={"id": "wl-origin-1"})
    )

    with TestClient(app, headers=authenticated_headers()) as client:
        # Save from Run 1 (earlier than Run 2).
        save_res = client.post(
            f"/api/recommendations/{target_id}/feedback",
            json={"action": "save", "run_id": run_1},
        )
        assert save_res.status_code == 200

        # Both /api/overview?view=saved and /api/recommendations?status=saved hydrate run_1.
        saved_overview = client.get("/api/overview", params={"view": "saved"}).json()
        saved_item = next(item for item in saved_overview["recommendations"] if item["id"] == target_id)
        assert saved_item["recommendation_run_id"] == run_1

        saved_list = client.get("/api/recommendations", params={"status": "saved"}).json()
        saved_list_item = next(item for item in saved_list if item["id"] == target_id)
        assert saved_list_item["recommendation_run_id"] == run_1

        # Transfer to Librarr without explicit run_id still attributes to originating save run_1, not run_2.
        imp_res = client.post(f"/api/recommendations/{target_id}/import", json={})
        assert imp_res.status_code == 200

    librarr_outcome = row(
        "SELECT i.run_id, o.label_kind, o.label "
        "FROM recommendation_outcomes o "
        "JOIN recommendation_impressions i ON i.id=o.impression_id "
        "WHERE i.candidate_id=? AND o.label_kind='librarr_import'",
        (target_id,),
    )
    assert librarr_outcome == {
        "run_id": run_1,
        "label_kind": "librarr_import",
        "label": 1.0,
    }


def test_duplicate_handoff_requires_existing_librarr_import_outcome_row(database):
    with transaction() as con:
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM candidate_quality")
        target_id = _seed_candidate(con, title="Orphan Import Event", author="Author Orphan", score=84.0)

    run_1 = create_recommendation_run(
        [{"id": target_id, "score": 84.0, "status": "recommended", "propensity": 1.0}],
        status="recommended",
        limit=10,
        offset=0,
    )

    with transaction() as con:
        # Seed a librarr_import event WITHOUT a recommendation_outcomes row.
        con.execute(
            "INSERT INTO recommendation_events(event_key,run_id,candidate_id,event_type,source,occurred_at) "
            "VALUES(?,?,?,?,?,CURRENT_TIMESTAMP)",
            ("legacy-import-no-outcome", run_1, target_id, "librarr_import", "librarr"),
        )
        _record_librarr_import_in_connection(con, target_id, run_id=run_1, duplicate_handoff=True)

    outcome = row(
        "SELECT i.run_id, o.label_kind "
        "FROM recommendation_outcomes o "
        "JOIN recommendation_impressions i ON i.id=o.impression_id "
        "WHERE i.candidate_id=? AND o.label_kind='librarr_import'",
        (target_id,),
    )
    assert outcome == {"run_id": run_1, "label_kind": "librarr_import"}


def test_local_midnight_read_timezone_preserves_preceding_impression_and_rank_score(database):
    with transaction() as con:
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM candidate_quality")
        target_id = _seed_candidate(con, title="Pacific Evening Pick", author="West Coast Author", score=92.5)

    run_id = create_recommendation_run(
        [{"id": target_id, "score": 92.5, "status": "recommended", "propensity": 1.0}],
        status="recommended",
        limit=10,
        offset=0,
    )
    # 2026-12-04 18:00 PST == 2026-12-05T02:00:00Z
    with transaction() as con:
        con.execute(
            "UPDATE recommendation_impressions SET presented_at='2026-12-05T02:00:00+00:00', "
            "visible_at='2026-12-05T02:00:00+00:00' WHERE run_id=?",
            (run_id,),
        )

    # Unit check on cutoff helpers: UTC midnight excludes 02:00Z, America/Los_Angeles midnight (08:00Z) includes it.
    read_dt = datetime(2026, 12, 5, tzinfo=UTC)
    imp_row = {"presented_at": "2026-12-05T02:00:00+00:00"}
    assert _impression_precedes(imp_row, read_dt, True) is False
    assert _impression_precedes(imp_row, read_dt, True, read_timezone="America/Los_Angeles") is True
    assert _impression_cutoff_us(read_dt, True, read_timezone="America/Los_Angeles") > _impression_cutoff_us(
        read_dt, True
    )

    with TestClient(app, headers=authenticated_headers()) as client:
        mark_res = client.post(
            f"/api/recommendations/{target_id}/read",
            json={
                "rating": 5,
                "read_at": "2026-12-05",
                "timezone": "America/Los_Angeles",
                "run_id": run_id,
            },
        )
        assert mark_res.status_code == 200
        read_id = mark_res.json()["read_id"]

        # reads.read_at stays YYYY-MM-DD, metadata stores read_timezone.
        stored_read = row("SELECT read_at FROM reads WHERE id=?", (read_id,))
        assert stored_read["read_at"] == "2026-12-05"
        ev = row(
            "SELECT metadata FROM recommendation_events WHERE candidate_id=? AND event_type='read'",
            (target_id,),
        )
        assert json.loads(ev["metadata"])["read_timezone"] == "America/Los_Angeles"

        # Outcome is recorded.
        outcome = row(
            "SELECT i.run_id, o.label_kind FROM recommendation_outcomes o "
            "JOIN recommendation_impressions i ON i.id=o.impression_id WHERE o.read_id=?",
            (read_id,),
        )
        assert outcome == {"run_id": run_id, "label_kind": "rating_positive"}

        # Reading history preserves rank_score using stored read_timezone.
        history = client.get("/api/reading-history").json()
        entry = next(item for item in history if item["id"] == read_id)
        assert entry["rank_score"] == pytest.approx(92.5)


def test_digest_review_track_impressions_false_skips_run_and_marks_incomplete(database):
    with transaction() as con:
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM candidate_quality")
        ids = [
            _seed_candidate(con, title=f"Digest Book {idx}", author="Same Author", score=95.0 - idx)
            for idx in range(1, 5)
        ]
        # Reverse order relative to score.
        delivery_ids = [ids[3], ids[1], ids[2], ids[0]]
        con.execute(
            "INSERT INTO notification_deliveries(id,period_key,channel,status,recipient,candidate_ids) "
            "VALUES('del-w49','2026-W49','discord','sent','webhook',?)",
            (json.dumps(delivery_ids),),
        )

    with TestClient(app, headers=authenticated_headers()) as client:
        # Reload with track_impressions=false creates zero runs.
        reload_res = client.get(
            "/api/digest/review",
            params={"period": "2026-W49", "track_impressions": "false"},
        )
        assert reload_res.status_code == 200
        reload_body = reload_res.json()
        assert reload_body["recommendation_run_id"] == ""
        assert [item["id"] for item in reload_body["items"]] == delivery_ids
        assert row("SELECT COUNT(*) count FROM recommendation_runs")["count"] == 0

        # Tracked load creates one run with delivery_order ranks, no variety notes, incomplete evidence.
        tracked_res = client.get("/api/digest/review", params={"period": "2026-W49"})
        assert tracked_res.status_code == 200
        tracked_body = tracked_res.json()
        digest_run_id = tracked_body["recommendation_run_id"]
        assert digest_run_id
        assert [item["id"] for item in tracked_body["items"]] == delivery_ids
        for item in tracked_body["items"]:
            assert not any("Moved up for variety" in line for line in item["explanation"])

        logged_ranks = rows(
            "SELECT candidate_id, rank FROM recommendation_impressions WHERE run_id=? ORDER BY rank",
            (digest_run_id,),
        )
        assert [(r["candidate_id"], r["rank"]) for r in logged_ranks] == [
            (cid, rank) for rank, cid in enumerate(delivery_ids, start=1)
        ]
        with connect() as con:
            ev = load_decision_evidence(con, digest_run_id)
            assert ev is not None
            assert ev["capture_status"] == "incomplete"
            assert ev["reason"] == "digest_subset"


def test_api_v1_overview_untracked_undo_filters_and_telemetry_rejects_librarr_import(database):
    with transaction() as con:
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM candidate_quality")
        cid = _seed_candidate(con, title="API Poll Book", author="API Author", score=90.0)

    with TestClient(app, headers=authenticated_headers()) as client:
        token = client.post(
            "/api/settings/api-tokens",
            json={"name": "Poller", "scope": "read_write"},
        ).json()["token"]
        api_headers = {"Authorization": f"Bearer {token}"}

        # Polling /api/v1/overview logs zero runs.
        ov = client.get("/api/v1/overview", headers=api_headers)
        assert ov.status_code == 200
        assert ov.json()["recommendation_run_id"] == ""
        assert row("SELECT COUNT(*) count FROM recommendation_runs")["count"] == 0

        # GET /api/v1/recommendations stays tracked.
        recs = client.get("/api/v1/recommendations", headers=api_headers)
        assert recs.status_code == 200
        assert recs.json()[0]["recommendation_run_id"]
        assert row("SELECT COUNT(*) count FROM recommendation_runs")["count"] == 1

        # TelemetryEventIn rejects librarr_import with 422.
        tel = client.post(
            "/api/v1/telemetry/events",
            headers=api_headers,
            json={
                "events": [
                    {
                        "event_key": "telemetry-librarr-reject-1",
                        "candidate_id": cid,
                        "event_type": "librarr_import",
                    }
                ]
            },
        )
        assert tel.status_code == 422

    # Undo helpers exclude both ui_undo and api_v1_undo.
    assert is_undo_compensation_event({"event_key": "x", "source": "ui_undo"}) is True
    assert is_undo_compensation_event({"event_key": "x", "source": "api_v1_undo"}) is True
    assert is_undo_compensation_event({"event_key": "x", "source": "api_v1"}) is False
    assert eval_is_undo({"event_key": "x", "source": "ui_undo"}) is True
    assert eval_is_undo({"event_key": "x", "source": "api_v1_undo"}) is True
    assert eval_is_undo({"event_key": "x", "source": "api_v1"}) is False

    mem = sqlite3.connect(":memory:")
    mem.execute("CREATE TABLE recommendation_events(event_key TEXT, source TEXT)")
    mem.executemany(
        "INSERT INTO recommendation_events VALUES(?, ?)",
        [("k1", "ui"), ("k2", "ui_undo"), ("k3", "api_v1_undo"), ("k4", "api_v1")],
    )
    sql_clause = event_not_undo_compensation_sql("e", include_source=True)
    kept = [
        r[0]
        for r in mem.execute(
            f"SELECT e.event_key FROM recommendation_events e WHERE {sql_clause} ORDER BY e.event_key"
        ).fetchall()
    ]
    assert kept == ["k1", "k4"]


def test_attribute_read_outcomes_preserves_local_midnight_timezone_rank_score_and_evidence(database):
    with transaction() as con:
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM candidate_quality")
        target_id = _seed_candidate(
            con, title="Pacific Sync Survivor", author="West Coast Sync", score=91.5
        )

    run_id = create_recommendation_run(
        [{"id": target_id, "score": 91.5, "status": "recommended", "propensity": 1.0}],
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

    with TestClient(app, headers=authenticated_headers()) as client:
        mark_res = client.post(
            f"/api/recommendations/{target_id}/read",
            json={
                "rating": 5,
                "read_at": "2026-12-05",
                "timezone": "America/Los_Angeles",
                "run_id": run_id,
            },
        )
        assert mark_res.status_code == 200
        read_id = mark_res.json()["read_id"]

        before_ev_revs = row(
            "SELECT COUNT(*) count FROM recommendation_evidence_events"
        )["count"]
        before_out_revs = row(
            "SELECT COUNT(*) count FROM recommendation_evidence_outcomes"
        )["count"]

        summary = attribute_read_outcomes()
        assert summary["outcomes_created"] == 0
        assert summary["outcomes_updated"] == 0

        ev = row(
            "SELECT run_id, metadata FROM recommendation_events "
            "WHERE candidate_id=? AND event_type='read'",
            (target_id,),
        )
        assert ev["run_id"] == run_id
        assert json.loads(ev["metadata"])["read_timezone"] == "America/Los_Angeles"

        outcome = row(
            "SELECT i.run_id, o.label_kind FROM recommendation_outcomes o "
            "JOIN recommendation_impressions i ON i.id=o.impression_id WHERE o.read_id=?",
            (read_id,),
        )
        assert outcome == {"run_id": run_id, "label_kind": "rating_positive"}

        assert (
            row("SELECT COUNT(*) count FROM recommendation_evidence_events")["count"]
            == before_ev_revs
        )
        assert (
            row("SELECT COUNT(*) count FROM recommendation_evidence_outcomes")["count"]
            == before_out_revs
        )

        history = client.get("/api/reading-history").json()
        entry = next(item for item in history if item["id"] == read_id)
        assert entry["rank_score"] == pytest.approx(91.5)


def test_attribute_read_outcomes_preserves_explicit_manual_and_shortlist_run_provenance(database):
    with transaction() as con:
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM candidate_quality")
        manual_cid = _seed_candidate(
            con, title="Manual Provenance Book", author="Manual Author", score=82.0
        )
        shortlist_cid = _seed_candidate(
            con, title="Shortlist Provenance Book", author="Shortlist Author", score=86.0
        )

    run_1 = create_recommendation_run(
        [
            {"id": manual_cid, "score": 82.0, "status": "recommended", "propensity": 1.0},
            {"id": shortlist_cid, "score": 86.0, "status": "recommended", "propensity": 1.0},
        ],
        status="recommended",
        limit=10,
        offset=0,
    )
    run_2 = create_recommendation_run(
        [
            {"id": manual_cid, "score": 96.0, "status": "recommended", "propensity": 1.0},
            {"id": shortlist_cid, "score": 95.0, "status": "recommended", "propensity": 1.0},
        ],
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

    with TestClient(app, headers=authenticated_headers()) as client:
        # 1. Explicit-run manual read on run_1 even though run_2 is newer.
        mark_res = client.post(
            f"/api/recommendations/{manual_cid}/read",
            json={"rating": 5, "read_at": "2026-12-05", "run_id": run_1},
        )
        assert mark_res.status_code == 200
        manual_read_id = mark_res.json()["read_id"]

        # 2. Shortlist save from run_1, then synced read arrives (no manual-read event).
        save_res = client.post(
            f"/api/recommendations/{shortlist_cid}/feedback",
            json={"action": "save", "run_id": run_1},
        )
        assert save_res.status_code == 200

    with transaction() as con:
        shortlist_read_id = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) "
                "VALUES('Shortlist Provenance Book','Shortlist Author',5,'2026-12-05','goodreads_csv')"
            ).lastrowid
        )

    before_manual_ev = row(
        "SELECT COUNT(*) count FROM recommendation_evidence_events WHERE candidate_id=? AND event_type='read'",
        (manual_cid,),
    )["count"]

    first_summary = attribute_read_outcomes()
    assert first_summary["outcomes_created"] == 1
    assert first_summary["outcomes_updated"] == 0

    manual_outcome = row(
        "SELECT i.run_id FROM recommendation_outcomes o "
        "JOIN recommendation_impressions i ON i.id=o.impression_id WHERE o.read_id=?",
        (manual_read_id,),
    )
    assert manual_outcome == {"run_id": run_1}
    assert (
        row(
            "SELECT COUNT(*) count FROM recommendation_evidence_events WHERE candidate_id=? AND event_type='read'",
            (manual_cid,),
        )["count"]
        == before_manual_ev
    )

    shortlist_outcome = row(
        "SELECT i.run_id FROM recommendation_outcomes o "
        "JOIN recommendation_impressions i ON i.id=o.impression_id WHERE o.read_id=?",
        (shortlist_read_id,),
    )
    assert shortlist_outcome == {"run_id": run_1}

    # Second bulk attribution is completely idempotent with zero new evidence revisions.
    before_ev_total = row("SELECT COUNT(*) count FROM recommendation_evidence_events")["count"]
    before_out_total = row("SELECT COUNT(*) count FROM recommendation_evidence_outcomes")["count"]
    second_summary = attribute_read_outcomes()
    assert second_summary["outcomes_created"] == 0
    assert second_summary["outcomes_updated"] == 0
    assert row("SELECT COUNT(*) count FROM recommendation_evidence_events")["count"] == before_ev_total
    assert row("SELECT COUNT(*) count FROM recommendation_evidence_outcomes")["count"] == before_out_total


def test_reading_history_parses_three_part_read_event_key_timezone(database):
    with transaction() as con:
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM candidate_quality")
        target_id = _seed_candidate(
            con, title="Three Part Key Book", author="Key Author", score=88.5
        )

    run_id = create_recommendation_run(
        [{"id": target_id, "score": 88.5, "status": "recommended", "propensity": 1.0}],
        status="recommended",
        limit=10,
        offset=0,
    )
    with transaction() as con:
        con.execute(
            "UPDATE recommendation_impressions SET presented_at='2026-12-05T02:00:00+00:00', "
            "visible_at='2026-12-05T02:00:00+00:00' WHERE run_id=?",
            (run_id,),
        )
        read_id = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) "
                "VALUES('Three Part Key Book','Key Author',5,'2026-12-05','manual')"
            ).lastrowid
        )
        # Seed a 3-part read:<read_id>:<candidate_id> event without an outcome row
        # so reading_history must parse the 3-part event_key directly.
        con.execute(
            "INSERT INTO recommendation_events("
            "event_key,run_id,candidate_id,event_type,value,source,occurred_at,metadata"
            ") VALUES(?,?,?,?,?,?,?,?)",
            (
                f"read:{read_id:08d}:{target_id}",
                None,
                target_id,
                "read",
                5.0,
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

    with TestClient(app, headers=authenticated_headers()) as client:
        history = client.get("/api/reading-history").json()
        entry = next(item for item in history if item["id"] == read_id)
        assert entry["rank_score"] == pytest.approx(88.5)

