import asyncio
from datetime import UTC, datetime, timedelta
import json
from pathlib import Path
import uuid

import pytest
import respx
import httpx
from fastapi.testclient import TestClient

from auth_helpers import authenticated_headers
from afterword_engine import profiles
from afterword_engine.config import settings
from afterword_engine.database import MIGRATIONS, initialize, normalize_key, row, rows, transaction
from afterword_engine.decision_evidence import build_decision_evidence, persist_run_evidence
from afterword_engine.digest import digest_preview
from afterword_engine.embeddings import content_hash, vector_blob
from afterword_engine.impression_fatigue import (
    apply_impression_fatigue,
    load_unacted_visible_impression_counts,
)
from afterword_engine.ingestion import _read_date_value, scan_source
from afterword_engine.learning import _read_time, attribute_read_outcomes, create_recommendation_run
from afterword_engine.main import app
from afterword_engine.ranking import rank_candidates
from afterword_engine.read_dates import read_day
from afterword_engine.scoring import document, score_all
from afterword_engine.tenancy import profile_scope


@pytest.fixture()
def database(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "deferred-history.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    initialize(seed_demo=False)
    profiles.initialize_auth()
    return settings.db


def _insert_run_and_impression(
    con,
    candidate_id: int,
    *,
    visible_at: str,
    score: float = 84.0,
) -> str:
    run_id = str(uuid.uuid4())
    con.execute(
        "INSERT INTO recommendation_runs"
        "(id,policy,policy_version,session_id,candidate_count,metadata,created_at) "
        "VALUES(?,?,?,?,?,?,?)",
        (
            run_id,
            "deterministic",
            "v1",
            "",
            1,
            json.dumps({"status": "recommended", "limit": 24}),
            visible_at,
        ),
    )
    con.execute(
        "INSERT INTO recommendation_impressions"
        "(run_id,candidate_id,rank,score,propensity,presented_at,visible_at) "
        "VALUES(?,?,1,?,1.0,?,?)",
        (run_id, candidate_id, score, visible_at, visible_at),
    )
    return run_id


def _insert_accepted_candidate(
    con,
    *,
    title: str,
    author: str = "Reader Test",
    score: float = 75.0,
    status: str = "recommended",
    source_id: int | None = None,
    quality_status: str = "accepted",
    explanation: list[str] | None = None,
) -> int:
    if source_id is None:
        source_id = int(
            con.execute("SELECT id FROM sources WHERE is_default=1 ORDER BY id LIMIT 1").fetchone()[0]
        )
    key = normalize_key(title, author)
    candidate_id = int(
        con.execute(
            "INSERT INTO candidates(title,author,description,genres,score,explanation,status,source_id,normalized_key) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            (
                title,
                author,
                f"A novel titled {title}.",
                json.dumps(["Literary fiction"]),
                score,
                json.dumps(explanation or ["Initial match"]),
                status,
                source_id,
                key,
            ),
        ).lastrowid
    )
    con.execute(
        "UPDATE candidate_quality SET quality_status=?,quality_score=0.88,metadata_confidence=0.8 "
        "WHERE candidate_id=?",
        (quality_status, candidate_id),
    )
    return candidate_id


def test_partial_completion_dates_preserve_precision_across_import_and_api(database):
    assert read_day("2024") is not None
    assert read_day("2024").isoformat() == "2024-01-01"
    assert read_day("2024/06").isoformat() == "2024-06-01"
    assert _read_date_value("2024") == "2024"
    assert _read_date_value("2024/06") == "2024/06"
    assert _read_date_value("2024-13") is None
    assert _read_time("2024")[1] is True
    assert _read_time("2024-06")[0].isoformat() == "2024-06-01T00:00:00+00:00"

    with transaction() as con:
        candidate_id = _insert_accepted_candidate(
            con, title="Partial Date Read", author="Date Writer"
        )

    client = TestClient(app, headers=authenticated_headers())
    marked = client.post(
        f"/api/recommendations/{candidate_id}/read",
        json={"read_at": "2024"},
    )
    assert marked.status_code == 200
    read_id = marked.json()["read_id"]
    assert marked.json()["read_at"] == "2024"

    updated = client.put(
        f"/api/reading-history/{read_id}",
        json={"read_at": "2025/06", "timezone": "UTC"},
    )
    assert updated.status_code == 200
    assert updated.json()["read_at"] == "2025-06"
    assert row("SELECT read_at FROM reads WHERE id=?", (read_id,))["read_at"] == "2025-06"

    assert client.post(
        f"/api/recommendations/{candidate_id}/read",
        json={"read_at": "9999"},
    ).status_code == 400
    assert client.put(
        f"/api/reading-history/{read_id}",
        json={"read_at": "9999-12", "timezone": "UTC"},
    ).status_code == 400
    assert client.put(
        f"/api/reading-history/{read_id}", json={"read_at": "2024-13"}
    ).status_code == 400


def test_deferred_archive_orders_most_recent_decision_first_with_bounded_paging(database):
    headers = authenticated_headers()
    with transaction() as con:
        rejected_ids = [
            _insert_accepted_candidate(
                con,
                title=f"High Score Pass {idx:02d}",
                score=99.0 - idx * 0.5,
            )
            for idx in range(25)
        ]
        deferred_id = _insert_accepted_candidate(
            con,
            title="Quiet Deferred Gem",
            score=21.5,
        )

    client = TestClient(app, headers=headers)
    for cid in rejected_ids:
        resp = client.post(f"/api/recommendations/{cid}/feedback", json={"action": "reject"})
        assert resp.status_code == 200
    # Undo and re-defer one book to ensure undone pass rows do not leak into status=rejected.
    flipped_id = rejected_ids[0]
    decision_row = row(
        "SELECT id FROM feedback WHERE candidate_id=? AND undone_at IS NULL ORDER BY id DESC LIMIT 1",
        (flipped_id,),
    )
    assert client.post(
        f"/api/recommendations/{flipped_id}/undo",
        json={"decision_id": decision_row["id"]},
    ).status_code == 200
    assert client.post(
        f"/api/recommendations/{flipped_id}/feedback",
        json={"action": "maybe_later"},
    ).status_code == 200

    defer_resp = client.post(
        f"/api/recommendations/{deferred_id}/feedback",
        json={"action": "maybe_later"},
    )
    assert defer_resp.status_code == 200

    overview = client.get("/api/overview").json()
    assert overview["decisions_has_more"] is True
    assert len(overview["decisions"]) == 24
    assert overview["decisions"][0]["id"] == deferred_id
    assert overview["decisions"][0]["status"] == "maybe_later"
    assert overview["decisions"][1]["id"] == flipped_id
    assert overview["decisions"][1]["status"] == "maybe_later"

    decisions_page_1 = client.get("/api/recommendations?status=decisions&limit=24&offset=0").json()
    decisions_page_2 = client.get("/api/recommendations?status=decisions&limit=24&offset=24").json()
    assert [item["id"] for item in decisions_page_1[:2]] == [deferred_id, flipped_id]
    assert len(decisions_page_1) == 24
    assert len(decisions_page_2) == 2

    maybe_later = client.get("/api/recommendations?status=maybe_later&limit=24&offset=0").json()
    assert [item["id"] for item in maybe_later] == [deferred_id, flipped_id]

    rejected = client.get("/api/recommendations?status=rejected&limit=25&offset=0").json()
    assert len(rejected) == 24
    assert flipped_id not in {item["id"] for item in rejected}
    assert deferred_id not in {item["id"] for item in rejected}


def test_score_all_refreshes_maybe_later_without_promoting_to_discover_or_digest(database):
    headers = authenticated_headers()
    feed_url = "https://93.184.216.34/active.xml"
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source) VALUES(?,?,?,?,?)",
            ("Loved Anchor", "Anchor Writer", 5, "2026-04-01", "manual"),
        )
        enabled_source_id = int(
            con.execute(
                "INSERT INTO sources(name,url,kind,enabled,is_default) VALUES(?,?,?,?,0)",
                ("Active Custom Feed", feed_url, "rss", 1),
            ).lastrowid
        )
        disabled_source_id = int(
            con.execute(
                "INSERT INTO sources(name,url,kind,enabled,is_default) VALUES(?,?,?,?,0)",
                ("Paused Custom Feed", "https://93.184.216.34/paused.xml", "rss", 0),
            ).lastrowid
        )
        active_deferred_id = _insert_accepted_candidate(
            con,
            title="Deferred Active Book",
            author="Anchor Writer",
            score=11.0,
            status="maybe_later",
            source_id=enabled_source_id,
            explanation=["Stale reason"],
        )
        disabled_deferred_id = _insert_accepted_candidate(
            con,
            title="Deferred Disabled Book",
            author="Anchor Writer",
            score=12.0,
            status="maybe_later",
            source_id=disabled_source_id,
            explanation=["Paused reason"],
        )
        live_id = _insert_accepted_candidate(
            con,
            title="Live Discover Book",
            author="Anchor Writer",
            score=15.0,
            status="recommended",
            source_id=enabled_source_id,
        )

    asyncio.run(score_all())

    active_deferred = row("SELECT score,explanation,status FROM candidates WHERE id=?", (active_deferred_id,))
    disabled_deferred = row("SELECT score,explanation,status FROM candidates WHERE id=?", (disabled_deferred_id,))
    live_row = row("SELECT score,status FROM candidates WHERE id=?", (live_id,))

    assert active_deferred["status"] == "maybe_later"
    assert active_deferred["score"] != 11.0
    assert json.loads(active_deferred["explanation"]) != ["Stale reason"]
    assert disabled_deferred["status"] == "maybe_later"
    assert live_row["status"] == "recommended"

    client = TestClient(app, headers=headers)
    discover = client.get("/api/recommendations").json()
    assert {item["id"] for item in discover} == {live_id}

    preview = digest_preview()
    digest_ids = {item["id"] for item in preview.get("books", [])}
    assert active_deferred_id not in digest_ids
    assert disabled_deferred_id not in digest_ids

    rss_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel><title>Active Custom Feed</title>
      <item><title>Deferred Active Book — Anchor Writer</title><description>Updated synopsis</description></item>
    </channel></rss>"""
    source_record = row("SELECT * FROM sources WHERE id=?", (enabled_source_id,))
    with respx.mock(assert_all_called=False) as router:
        router.get(feed_url).mock(
            return_value=httpx.Response(200, text=rss_xml, headers={"content-type": "application/rss+xml"})
        )
        router.route().mock(return_value=httpx.Response(404))
        asyncio.run(scan_source(source_record))

    after_rescan = row("SELECT status FROM candidates WHERE id=?", (active_deferred_id,))
    assert after_rescan["status"] == "maybe_later"


def test_restoring_candidate_resets_prior_impression_fatigue_until_post_restore_days_accrue(database):
    headers = authenticated_headers()
    base_now = datetime.now(UTC)
    with transaction() as con:
        cid = _insert_accepted_candidate(con, title="Nine Day Veteran", score=84.0)
        for day_offset in range(10, 1, -1):
            visible_ts = (base_now - timedelta(days=day_offset)).strftime("%Y-%m-%dT%H:%M:%SZ")
            _insert_run_and_impression(con, cid, visible_at=visible_ts)
        prior_counts = load_unacted_visible_impression_counts(con, now=base_now)
        assert prior_counts[cid] == 9
        adjusted_prior, _ = apply_impression_fatigue(
            [{"id": cid, "status": "recommended", "score": 84.0}], prior_counts
        )
        assert adjusted_prior[0]["fatigue_penalty"] == 4.5

    client = TestClient(app, headers=headers)
    assert client.post(
        f"/api/recommendations/{cid}/feedback", json={"action": "maybe_later"}
    ).status_code == 200
    assert client.post(
        f"/api/recommendations/{cid}/feedback", json={"action": "restore"}
    ).status_code == 200

    with transaction() as con:
        after_restore_now = datetime.now(UTC) + timedelta(minutes=1)
        reset_counts = load_unacted_visible_impression_counts(con, now=after_restore_now)
        assert reset_counts.get(cid, 0) == 0
        adjusted_reset, meta_reset = apply_impression_fatigue(
            [{"id": cid, "status": "recommended", "score": 84.0}], reset_counts
        )
        assert meta_reset["max_penalty"] == 0.0
        assert adjusted_reset[0].get("fatigue_penalty", 0.0) == 0.0

        for day in range(1, 4):
            visible_ts = (after_restore_now + timedelta(days=day)).strftime("%Y-%m-%dT%H:%M:%SZ")
            _insert_run_and_impression(con, cid, visible_at=visible_ts)
        grace_now = after_restore_now + timedelta(days=3, hours=1)
        grace_counts = load_unacted_visible_impression_counts(con, now=grace_now)
        assert grace_counts[cid] == 3
        adjusted_grace, meta_grace = apply_impression_fatigue(
            [{"id": cid, "status": "recommended", "score": 84.0}], grace_counts
        )
        assert meta_grace["max_penalty"] == 0.0
        assert adjusted_grace[0].get("fatigue_penalty", 0.0) == 0.0

        fourth_ts = (after_restore_now + timedelta(days=4)).strftime("%Y-%m-%dT%H:%M:%SZ")
        _insert_run_and_impression(con, cid, visible_at=fourth_ts)
        decayed_now = after_restore_now + timedelta(days=4, hours=1)
        decayed_counts = load_unacted_visible_impression_counts(con, now=decayed_now)
        assert decayed_counts[cid] == 4
        adjusted_decayed, meta_decayed = apply_impression_fatigue(
            [{"id": cid, "status": "recommended", "score": 84.0}], decayed_counts
        )
        assert meta_decayed["max_penalty"] == 0.75
        assert adjusted_decayed[0]["fatigue_penalty"] == 0.75


def test_disabled_source_or_unaccepted_restore_returns_409_while_preserving_shortlist_and_mark_read(database):
    headers = authenticated_headers()
    with transaction() as con:
        disabled_source_id = int(
            con.execute(
                "INSERT INTO sources(name,url,kind,enabled,is_default) VALUES(?,?,?,?,0)",
                ("Disabled Custom Feed", "https://93.184.216.34/disabled.xml", "rss", 0),
            ).lastrowid
        )
        disabled_cid = _insert_accepted_candidate(
            con,
            title="Paused Source Deferral",
            status="maybe_later",
            source_id=disabled_source_id,
        )
        second_disabled_cid = _insert_accepted_candidate(
            con,
            title="Second Paused Source Deferral",
            status="maybe_later",
            source_id=disabled_source_id,
        )
        quarantined_cid = _insert_accepted_candidate(
            con,
            title="Quarantined Deferral",
            status="maybe_later",
            quality_status="quarantine",
        )
        enabled_cid = _insert_accepted_candidate(
            con,
            title="Enabled Source Deferral",
            status="maybe_later",
        )

    client = TestClient(app, headers=headers)
    maybe_later = client.get("/api/recommendations?status=maybe_later&limit=24&offset=0").json()
    by_id = {item["id"]: item for item in maybe_later}
    assert by_id[disabled_cid]["source_enabled"] is False
    assert by_id[enabled_cid]["source_enabled"] is True
    overview_by_id = {item["id"]: item for item in client.get("/api/overview").json()["decisions"]}
    assert overview_by_id[disabled_cid]["source_enabled"] is False
    assert overview_by_id[enabled_cid]["source_enabled"] is True

    blocked = client.post(
        f"/api/recommendations/{disabled_cid}/feedback",
        json={"action": "restore"},
    )
    assert blocked.status_code == 409
    detail = blocked.json()["detail"].lower()
    assert "is disabled" in detail
    assert "re-enable the source" in detail
    assert row("SELECT status FROM candidates WHERE id=?", (disabled_cid,))["status"] == "maybe_later"

    bulk_blocked = client.post(
        "/api/recommendations/bulk-feedback",
        json={"ids": [disabled_cid], "action": "restore"},
    )
    assert bulk_blocked.status_code == 409

    quarantine_blocked = client.post(
        f"/api/recommendations/{quarantined_cid}/feedback",
        json={"action": "restore"},
    )
    assert quarantine_blocked.status_code == 409
    assert "catalog quality checks" in quarantine_blocked.json()["detail"].lower()

    saved = client.post(
        f"/api/recommendations/{disabled_cid}/feedback",
        json={"action": "save"},
    )
    assert saved.status_code == 200
    assert row("SELECT status FROM candidates WHERE id=?", (disabled_cid,))["status"] == "saved"

    marked_read = client.post(
        f"/api/recommendations/{second_disabled_cid}/read",
        json={"rating": 4, "historical": True},
    )
    assert marked_read.status_code == 200
    assert row("SELECT status FROM candidates WHERE id=?", (second_disabled_cid,))["status"] == "read"


def test_historical_undated_mark_read_skips_outcomes_and_sorts_below_dated_reads(database):
    headers = authenticated_headers()
    with transaction() as con:
        historical_cid = _insert_accepted_candidate(con, title="Read Years Ago", author="Past Writer")
        dated_cid = _insert_accepted_candidate(con, title="Finished Yesterday", author="Recent Writer")
        _insert_run_and_impression(con, historical_cid, visible_at="2026-03-01T10:00:00Z")

    client = TestClient(app, headers=headers)
    bad_date = client.post(
        f"/api/recommendations/{historical_cid}/read",
        json={"read_at": "not-a-date"},
    )
    assert bad_date.status_code == 400

    future_date = client.post(
        f"/api/recommendations/{historical_cid}/read",
        json={"read_at": "2099-12-31"},
    )
    assert future_date.status_code == 400

    dated_resp = client.post(
        f"/api/recommendations/{dated_cid}/read",
        json={"rating": 5, "read_at": "2024-02-15"},
    )
    assert dated_resp.status_code == 200
    dated_read_id = dated_resp.json()["read_id"]

    hist_resp = client.post(
        f"/api/recommendations/{historical_cid}/read",
        json={"rating": 4, "historical": True},
    )
    assert hist_resp.status_code == 200
    hist_read_id = hist_resp.json()["read_id"]

    hist_read = row("SELECT * FROM reads WHERE id=?", (hist_read_id,))
    assert hist_read["source"] == "manual_history"
    assert hist_read["read_at"] is None
    assert hist_read["rating"] == 4

    attribute_read_outcomes()
    assert (
        row("SELECT COUNT(*) count FROM recommendation_outcomes WHERE read_id=?", (hist_read_id,))["count"]
        == 0
    )

    overview_titles = [item["title"] for item in client.get("/api/overview").json()["history"]]
    history_titles = [item["title"] for item in client.get("/api/reading-history").json()]
    scored_ids = [item["id"] for item in client.get("/api/reading-history/scores").json()]
    assert overview_titles == ["Finished Yesterday", "Read Years Ago"]
    assert history_titles == ["Finished Yesterday", "Read Years Ago"]
    assert scored_ids == [dated_read_id, hist_read_id]

    # Verify rank_candidates leaves read_at=None neutral on median neighbor age.
    undated_read = {"id": 1, "title": "Read Years Ago", "author": "Past Writer", "rating": 5, "read_at": None}
    no_date_key_read = {"id": 1, "title": "Read Years Ago", "author": "Past Writer", "rating": 5}
    candidate = {"id": 99, "title": "Neighbor Candidate", "author": "Other"}
    ranked_null = rank_candidates([undated_read], [[1.0, 0.0]], [candidate], [[1.0, 0.0]])[0]
    ranked_omitted = rank_candidates([no_date_key_read], [[1.0, 0.0]], [candidate], [[1.0, 0.0]])[0]
    assert ranked_null["score"] == ranked_omitted["score"]


def test_put_reading_history_updates_and_clears_fields_reconciles_outcomes_and_validates_payload(database):
    headers = authenticated_headers()
    with transaction() as con:
        cid = _insert_accepted_candidate(con, title="Reconciled Book", author="Outcome Writer")
        run_id = _insert_run_and_impression(con, cid, visible_at="2025-05-10T12:00:00Z", score=82.0)

    client = TestClient(app, headers=headers)
    token = client.post("/api/settings/api-tokens", json={"name": "History Test"}).json()["token"]
    v1_headers = {"Authorization": f"Bearer {token}"}

    root_endpoints = client.get("/api/v1", headers=v1_headers).json()["endpoints"]
    assert root_endpoints["mark_read"] == "POST /api/v1/recommendations/{id}/read"
    assert root_endpoints["reading_history"] == "GET /api/v1/reading-history"
    assert root_endpoints["reading_history_rating"] == "PUT /api/v1/reading-history/{id}"

    marked = client.post(
        f"/api/v1/recommendations/{cid}/read",
        headers=v1_headers,
        json={"rating": 5, "read_at": "2025-05-12"},
    )
    assert marked.status_code == 200
    read_id = marked.json()["read_id"]

    # Repeat mark_read updates rating (including quarter-star steps and explicit null clear)
    # and rejects blank/unsupported steps consistently with PUT /api/reading-history.
    assert client.post(f"/api/recommendations/{cid}/read", json={"rating": ""}).status_code == 400
    for invalid_mark_rating in (True, 3.3, 0.1, 0, 6):
        assert client.post(f"/api/recommendations/{cid}/read", json={"rating": invalid_mark_rating}).status_code == 422

    quarter_marked = client.post(
        f"/api/recommendations/{cid}/read",
        json={"rating": 4.25},
    )
    assert quarter_marked.status_code == 200
    assert quarter_marked.json()["rating"] == 4.25
    assert quarter_marked.json()["already_present"] is True

    cleared_via_mark = client.post(
        f"/api/recommendations/{cid}/read",
        json={"rating": None},
    )
    assert cleared_via_mark.status_code == 200
    assert cleared_via_mark.json()["rating"] is None

    remarked = client.post(
        f"/api/recommendations/{cid}/read",
        json={"rating": 4},
    )
    assert remarked.status_code == 200
    assert remarked.json()["rating"] == 4
    assert remarked.json()["already_present"] is True

    # PATCH and DELETE are not exposed on reading-history entries.
    assert client.patch(f"/api/reading-history/{read_id}", json={"rating": 3}).status_code == 405
    assert client.delete(f"/api/reading-history/{read_id}").status_code == 405
    assert client.delete(f"/api/v1/reading-history/{read_id}", headers=v1_headers).status_code == 405

    # Payload and ID validation (including rejecting empty strings with 400 so "" never silently clears).
    assert client.put(f"/api/reading-history/{read_id}", json={}).status_code == 422
    assert client.put(f"/api/reading-history/{read_id}", json={"rating": ""}).status_code == 400
    assert client.put(f"/api/reading-history/{read_id}", json={"read_at": ""}).status_code == 400
    assert client.put(f"/api/reading-history/{read_id}", json={"rating": True}).status_code == 422
    assert client.put(f"/api/reading-history/{read_id}", json={"rating": 3.3}).status_code == 422
    assert client.put(f"/api/reading-history/{read_id}", json={"rating": 0.1}).status_code == 422
    assert client.put(f"/api/reading-history/{read_id}", json={"rating": 0}).status_code == 422
    assert client.put(f"/api/reading-history/{read_id}", json={"rating": 6}).status_code == 422
    assert client.put("/api/reading-history/0", json={"rating": 4}).status_code == 404
    assert client.put("/api/reading-history/-1", json={"rating": 4}).status_code == 404

    outcome = row("SELECT label,label_kind FROM recommendation_outcomes WHERE read_id=?", (read_id,))
    assert outcome["label"] == 1.0
    assert outcome["label_kind"] == "rating_positive"

    quarter = client.put(f"/api/reading-history/{read_id}", json={"rating": 3.5})
    assert quarter.status_code == 200
    assert quarter.json()["rating"] == 3.5
    outcome = row("SELECT label,label_kind FROM recommendation_outcomes WHERE read_id=?", (read_id,))
    assert outcome["label"] == 0.75
    assert outcome["label_kind"] == "rating_positive"

    with transaction() as con:
        con.execute("DELETE FROM jobs")

    low = client.put(f"/api/reading-history/{read_id}", json={"rating": 2})
    assert low.status_code == 200
    assert low.json()["rating"] == 2
    outcome = row("SELECT label,label_kind FROM recommendation_outcomes WHERE read_id=?", (read_id,))
    assert outcome["label"] == 0.0
    assert outcome["label_kind"] == "rating_negative"

    cleared_rating = client.put(
        f"/api/v1/reading-history/{read_id}",
        headers=v1_headers,
        json={"rating": None},
    )
    assert cleared_rating.status_code == 200
    assert cleared_rating.json()["rating"] is None
    outcome = row("SELECT label,label_kind FROM recommendation_outcomes WHERE read_id=?", (read_id,))
    assert outcome["label"] == 0.75
    assert outcome["label_kind"] == "completed_unrated"

    queued_score_jobs = row(
        "SELECT COUNT(*) count FROM jobs WHERE kind='score' AND status='queued'"
    )["count"]
    assert queued_score_jobs == 1

    # Moving read_at earlier than the impression removes causal outcome attribution.
    pre_impression = client.put(
        f"/api/reading-history/{read_id}",
        json={"read_at": "2025-05-01"},
    )
    assert pre_impression.status_code == 200
    assert (
        row("SELECT COUNT(*) count FROM recommendation_outcomes WHERE read_id=?", (read_id,))["count"]
        == 0
    )

    # Moving read_at after the impression restores causal outcome attribution.
    post_impression = client.put(
        f"/api/reading-history/{read_id}",
        json={"read_at": "2025-05-15", "rating": 4},
    )
    assert post_impression.status_code == 200
    restored_outcome = row(
        "SELECT label,label_kind FROM recommendation_outcomes WHERE read_id=?",
        (read_id,),
    )
    assert restored_outcome["label"] == 1.0
    assert restored_outcome["label_kind"] == "rating_positive"

    # If live recommendation_impressions are missing, a rating-only PUT preserves stored run_id.
    with transaction() as con:
        con.execute("DELETE FROM recommendation_outcomes WHERE read_id=?", (read_id,))
        con.execute("DELETE FROM recommendation_impressions WHERE candidate_id=?", (cid,))
    rerated_without_live_impression = client.put(
        f"/api/reading-history/{read_id}",
        json={"rating": 5},
    )
    assert rerated_without_live_impression.status_code == 200
    stored_event = row(
        "SELECT run_id,value FROM recommendation_events WHERE event_key=?",
        (f"manual-read:{cid}:{read_id:08d}",),
    )
    assert stored_event["run_id"] == run_id
    assert stored_event["value"] == 5.0

    # Clearing read_at removes causal attribution and transitions manual -> manual_history.
    cleared_date = client.put(
        f"/api/reading-history/{read_id}",
        json={"read_at": None},
    )
    assert cleared_date.status_code == 200
    assert cleared_date.json()["read_at"] is None
    assert cleared_date.json()["source"] == "manual_history"
    assert (
        row("SELECT COUNT(*) count FROM recommendation_outcomes WHERE read_id=?", (read_id,))["count"]
        == 0
    )


def test_reconciling_read_in_multi_book_slate_preserves_other_slate_events_outcomes_and_append_only_evidence_and_isolates_profiles(database):
    headers = authenticated_headers()
    cand_rows: list[dict] = []
    cached_vecs: dict[int, list[float]] = {}
    with transaction() as con:
        con.execute("UPDATE settings SET value='local' WHERE key='embedding_backend'")
        con.execute("UPDATE settings SET value='hashing-768' WHERE key='embedding_model'")
        for idx, (title, author) in enumerate(
            [
                ("Target Slate Book", "Slate Writer A"),
                ("Shortlisted Slate Book", "Slate Writer B"),
                ("Sibling Read Slate Book", "Slate Writer C"),
            ]
        ):
            cid = _insert_accepted_candidate(con, title=title, author=author, score=88.0 - idx * 2)
            cand = dict(con.execute("SELECT * FROM candidates WHERE id=?", (cid,)).fetchone())
            cand["genres"] = ["Literary fiction"]
            cand["explanation"] = ["Initial match"]
            cand["source_name"] = "Default"
            cand["source_weight"] = 0.5
            cand["quality_status"] = "accepted"
            cand["quality_score"] = 0.88
            cand["metadata_confidence"] = 0.8
            vec = [1.0 if idx == 0 else 0.2, 1.0 if idx == 1 else 0.2, 1.0 if idx == 2 else 0.2, 0.0]
            con.execute(
                "INSERT OR REPLACE INTO embeddings(entity_type,entity_id,backend,model,vector,dimensions,content_hash) "
                "VALUES('candidate',?,'local','hashing-768',?,?,?)",
                (cid, vector_blob(vec), len(vec), content_hash(document(cand))),
            )
            cand_rows.append(cand)
            cached_vecs[cid] = vec

        evidence = build_decision_evidence(
            con,
            base_pool=cand_rows,
            personalized_pool=cand_rows,
            final_pool=cand_rows,
            interaction_events=[],
            cached_vectors=cached_vecs,
            ranking_metadata={"mode": "live"},
            discovery_slate_metadata={"applied": False},
            request_context={"status": "recommended", "limit": 24, "offset": 0},
        )

    target_cid, shortlist_cid, sibling_read_cid = [int(item["id"]) for item in cand_rows]
    shared_run_id = create_recommendation_run(cand_rows, decision_evidence=evidence)
    with transaction() as con:
        con.execute(
            "UPDATE recommendation_impressions SET presented_at='2025-06-01T10:00:00Z',"
            "visible_at='2025-06-01T10:00:00Z' WHERE run_id=?",
            (shared_run_id,),
        )

    client = TestClient(app, headers=headers)
    # Record explicit shortlist feedback and a separate read outcome in the same served run.
    saved_resp = client.post(
        f"/api/recommendations/{shortlist_cid}/feedback",
        json={"action": "save", "run_id": shared_run_id},
    )
    assert saved_resp.status_code == 200
    sibling_marked = client.post(
        f"/api/recommendations/{sibling_read_cid}/read",
        json={"rating": 5, "read_at": "2025-06-04"},
    )
    assert sibling_marked.status_code == 200
    sibling_read_id = sibling_marked.json()["read_id"]

    target_marked = client.post(
        f"/api/recommendations/{target_cid}/read",
        json={"rating": 5, "read_at": "2025-06-05"},
    )
    assert target_marked.status_code == 200
    target_read_id = target_marked.json()["read_id"]

    evidence_runs_before = row(
        "SELECT COUNT(*) count FROM recommendation_run_evidence WHERE run_id=?",
        (shared_run_id,),
    )["count"]
    evidence_exposures_before = row(
        "SELECT COUNT(*) count FROM recommendation_evidence_exposures WHERE run_id=?",
        (shared_run_id,),
    )["count"]
    evidence_events_before = row("SELECT COUNT(*) count FROM recommendation_evidence_events")["count"]
    evidence_outcomes_before = row("SELECT COUNT(*) count FROM recommendation_evidence_outcomes")["count"]
    assert evidence_runs_before == 1
    assert evidence_exposures_before == 3

    # Re-rate target read, clear its read_at (removing its live causal outcome), then restore read_at.
    assert client.put(f"/api/reading-history/{target_read_id}", json={"rating": 2}).status_code == 200
    assert client.put(f"/api/reading-history/{target_read_id}", json={"read_at": None}).status_code == 200
    assert (
        row("SELECT COUNT(*) count FROM recommendation_outcomes WHERE read_id=?", (target_read_id,))["count"]
        == 0
    )
    assert (
        client.put(
            f"/api/reading-history/{target_read_id}",
            json={"read_at": "2025-06-06", "rating": 4},
        ).status_code
        == 200
    )

    # Sibling books in the shared run keep their live runs, impressions, events, and outcomes intact.
    assert row("SELECT id FROM recommendation_runs WHERE id=?", (shared_run_id,)) is not None
    assert (
        row("SELECT COUNT(*) count FROM recommendation_impressions WHERE run_id=?", (shared_run_id,))["count"]
        == 3
    )
    shortlist_event = row(
        "SELECT id,run_id,event_type FROM recommendation_events WHERE candidate_id=? AND event_type='save'",
        (shortlist_cid,),
    )
    assert shortlist_event is not None
    assert shortlist_event["run_id"] == shared_run_id
    shortlist_outcome = row(
        "SELECT ro.label,ro.label_kind FROM recommendation_outcomes ro "
        "JOIN recommendation_impressions ri ON ri.id=ro.impression_id "
        "WHERE ri.run_id=? AND ri.candidate_id=?",
        (shared_run_id, shortlist_cid),
    )
    assert shortlist_outcome is not None
    assert shortlist_outcome["label"] == 1.0
    assert shortlist_outcome["label_kind"] == "explicit_feedback"

    sibling_event = row(
        "SELECT id,run_id,value FROM recommendation_events WHERE event_key=?",
        (f"manual-read:{sibling_read_cid}:{sibling_read_id:08d}",),
    )
    assert sibling_event is not None
    assert sibling_event["run_id"] == shared_run_id
    assert sibling_event["value"] == 5.0
    sibling_outcome = row(
        "SELECT label,label_kind FROM recommendation_outcomes WHERE read_id=?",
        (sibling_read_id,),
    )
    assert sibling_outcome is not None
    assert sibling_outcome["label"] == 1.0
    assert sibling_outcome["label_kind"] == "rating_positive"

    # Append-only evidence tables are never deleted; revisions only append.
    assert (
        row("SELECT COUNT(*) count FROM recommendation_run_evidence WHERE run_id=?", (shared_run_id,))["count"]
        == evidence_runs_before
    )
    assert (
        row("SELECT COUNT(*) count FROM recommendation_evidence_exposures WHERE run_id=?", (shared_run_id,))["count"]
        == evidence_exposures_before
    )
    assert row("SELECT COUNT(*) count FROM recommendation_evidence_events")["count"] > evidence_events_before
    assert row("SELECT COUNT(*) count FROM recommendation_evidence_outcomes")["count"] > evidence_outcomes_before
    for cid_check in (shortlist_cid, sibling_read_cid, target_cid):
        assert (
            row(
                "SELECT COUNT(*) count FROM recommendation_evidence_events WHERE candidate_id=?",
                (cid_check,),
            )["count"]
            >= 1
        )
        assert (
            row(
                "SELECT COUNT(*) count FROM recommendation_evidence_outcomes WHERE candidate_id=?",
                (cid_check,),
            )["count"]
            >= 1
        )

    # Multi-profile isolation: Alice cannot mutate Owner's read entry.
    with transaction() as con:
        owner_read_id = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) VALUES(?,?,?,?,?)",
                ("Owner Manual Book", "Owner Author", 5, "2026-01-10", "manual"),
            ).lastrowid
        )
    alice = profiles.create_account("alice-reader", "alice-password-with-enough-length")
    profiles.update_password(alice["id"], f"cred-{uuid.uuid4().hex}")
    with profile_scope(alice["profile_id"]):
        initialize(seed_demo=False)
    alice_session, _ = profiles.create_session(alice["id"])
    alice_client = TestClient(app, headers={"x-bookward-session": alice_session})
    assert alice_client.put(f"/api/reading-history/{owner_read_id}", json={"rating": 1}).status_code == 404

    assert row("SELECT rating FROM reads WHERE id=?", (owner_read_id,))["rating"] == 5
    assert [item["version"] for item in rows("SELECT version FROM schema_migrations ORDER BY version")] == [
        item[0] for item in MIGRATIONS
    ]


def test_passed_archive_requires_newest_non_undone_reject_and_excludes_quality_rejections(database):
    headers = authenticated_headers()
    with transaction() as con:
        restored_then_quality_rejected = _insert_accepted_candidate(
            con, title="Restored Then Quality Rejected"
        )
        restored_then_undone = _insert_accepted_candidate(
            con, title="Restored Then Restore Undone"
        )
        reject_undone_then_quality_rejected = _insert_accepted_candidate(
            con, title="Reject Undone Then Quality Rejected"
        )
        active_passed = _insert_accepted_candidate(
            con, title="Active Reader Pass"
        )

    client = TestClient(app, headers=headers)
    token = client.post("/api/settings/api-tokens", json={"name": "Archive Audit"}).json()["token"]
    v1_headers = {"Authorization": f"Bearer {token}"}

    # 1. Reader passes, restores to Discover, then catalog quality rejects the candidate.
    assert client.post(
        f"/api/recommendations/{restored_then_quality_rejected}/feedback",
        json={"action": "reject"},
    ).status_code == 200
    assert client.post(
        f"/api/recommendations/{restored_then_quality_rejected}/feedback",
        json={"action": "restore"},
    ).status_code == 200
    with transaction() as con:
        con.execute(
            "UPDATE candidates SET status='rejected', score=0, explanation='[]' WHERE id=?",
            (restored_then_quality_rejected,),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='rejected' WHERE candidate_id=?",
            (restored_then_quality_rejected,),
        )

    # 2. Reader passes, restores to Discover, then undoes the restore -> back to active Passed.
    assert client.post(
        f"/api/recommendations/{restored_then_undone}/feedback",
        json={"action": "reject"},
    ).status_code == 200
    restore_resp = client.post(
        f"/api/recommendations/{restored_then_undone}/feedback",
        json={"action": "restore"},
    )
    assert restore_resp.status_code == 200
    assert client.post(
        f"/api/recommendations/{restored_then_undone}/undo",
        json={"decision_id": restore_resp.json()["decision_id"]},
    ).status_code == 200

    # 3. Reader passes, undoes the pass, then catalog quality rejects the candidate.
    reject_resp = client.post(
        f"/api/recommendations/{reject_undone_then_quality_rejected}/feedback",
        json={"action": "reject"},
    )
    assert reject_resp.status_code == 200
    assert client.post(
        f"/api/recommendations/{reject_undone_then_quality_rejected}/undo",
        json={"decision_id": reject_resp.json()["decision_id"]},
    ).status_code == 200
    with transaction() as con:
        con.execute(
            "UPDATE candidates SET status='rejected', score=0, explanation='[]' WHERE id=?",
            (reject_undone_then_quality_rejected,),
        )

    # 4. Control: active reader pass.
    assert client.post(
        f"/api/recommendations/{active_passed}/feedback",
        json={"action": "reject"},
    ).status_code == 200

    overview = client.get("/api/overview").json()
    overview_decision_ids = {item["id"] for item in overview["decisions"]}
    decisions_ids = {
        item["id"]
        for item in client.get("/api/recommendations?status=decisions&limit=24&offset=0").json()
    }
    rejected_ids = {
        item["id"]
        for item in client.get("/api/recommendations?status=rejected&limit=24&offset=0").json()
    }
    v1_rejected_ids = {
        item["id"]
        for item in client.get(
            "/api/v1/recommendations?status=rejected&limit=24&offset=0",
            headers=v1_headers,
        ).json()
    }

    expected_passed = {restored_then_undone, active_passed}
    assert overview["counts"]["decision_candidates"] == len(decisions_ids)
    for actual in (overview_decision_ids, decisions_ids, rejected_ids, v1_rejected_ids):
        assert expected_passed.issubset(actual)
        assert restored_then_quality_rejected not in actual
        assert reject_undone_then_quality_rejected not in actual


def test_profile_local_undo_isolates_consecutive_book_decisions_across_profiles(database):
    from afterword_engine.interaction_personalization import load_interaction_events

    owner_headers = authenticated_headers()
    owner_client = TestClient(app, headers=owner_headers)

    alice = profiles.create_account("alice-undo", "alice-password-with-enough-length")
    profiles.update_password(alice["id"], f"cred-{uuid.uuid4().hex}")
    with profile_scope(alice["profile_id"]):
        initialize(seed_demo=False)
    alice_session, _ = profiles.create_session(alice["id"])
    alice_client = TestClient(app, headers={"x-bookward-session": alice_session})

    visible_iso = "2026-11-10T10:00:00+00:00"
    now_dt = datetime(2026, 11, 15, 12, 0, tzinfo=UTC)

    with transaction() as con:
        owner_cid = _insert_accepted_candidate(con, title="Shared Candidate Slot Owner")
        owner_extra_cid = _insert_accepted_candidate(con, title="Owner Extra Book")
        owner_run = _insert_run_and_impression(con, owner_cid, visible_at=visible_iso)

    with profile_scope(alice["profile_id"]):
        with transaction() as con:
            alice_cid = _insert_accepted_candidate(con, title="Shared Candidate Slot Alice")
            alice_run = _insert_run_and_impression(con, alice_cid, visible_at=visible_iso)

    # Both isolated SQLite profile DBs assign candidate id=1 and decision_ids 1 & 2.
    assert owner_cid == alice_cid == 1

    owner_save = owner_client.post(
        f"/api/recommendations/{owner_cid}/feedback",
        json={"action": "save", "run_id": owner_run},
    ).json()
    owner_reject = owner_client.post(
        f"/api/recommendations/{owner_cid}/feedback",
        json={"action": "reject", "run_id": owner_run},
    ).json()
    owner_extra_dec = owner_client.post(
        f"/api/recommendations/{owner_extra_cid}/feedback",
        json={"action": "save"},
    ).json()

    alice_save = alice_client.post(
        f"/api/recommendations/{alice_cid}/feedback",
        json={"action": "save", "run_id": alice_run},
    ).json()
    alice_reject = alice_client.post(
        f"/api/recommendations/{alice_cid}/feedback",
        json={"action": "reject", "run_id": alice_run},
    ).json()

    assert (owner_save["decision_id"], owner_reject["decision_id"]) == (
        alice_save["decision_id"],
        alice_reject["decision_id"],
    )

    # Alice cannot undo an Owner-only decision ID.
    assert (
        alice_client.post(
            f"/api/recommendations/{owner_extra_cid}/undo",
            json={"decision_id": owner_extra_dec["decision_id"]},
        ).status_code
        == 404
    )

    # Alice LIFO-undoes her reject -> saved, then undoes her save -> recommended.
    alice_undo_1 = alice_client.post(
        f"/api/recommendations/{alice_cid}/undo",
        json={"decision_id": alice_reject["decision_id"]},
    )
    assert alice_undo_1.status_code == 200
    assert alice_undo_1.json()["status"] == "saved"
    alice_overview_mid = alice_client.get("/api/overview").json()
    assert alice_overview_mid["decisions"] == []
    assert alice_overview_mid["counts"]["decision_candidates"] == 1

    alice_undo_2 = alice_client.post(
        f"/api/recommendations/{alice_cid}/undo",
        json={"decision_id": alice_save["decision_id"]},
    )
    assert alice_undo_2.status_code == 200
    assert alice_undo_2.json()["status"] == "recommended"
    assert alice_client.get("/api/overview").json()["counts"]["decision_candidates"] == 0

    # Verify Alice's profile state is fully unwound back to recommended + unacted impression.
    with profile_scope(alice["profile_id"]):
        assert row("SELECT status FROM candidates WHERE id=?", (alice_cid,))["status"] == "recommended"
        assert row("SELECT COUNT(*) count FROM recommendation_outcomes")["count"] == 0
        with transaction() as con:
            assert load_unacted_visible_impression_counts(con, window_days=21, now=now_dt) == {
                alice_cid: 1
            }

    # Verify Owner's profile state was completely untouched by Alice's same-ID undo operations.
    assert row("SELECT status FROM candidates WHERE id=?", (owner_cid,))["status"] == "rejected"
    assert row("SELECT status FROM candidates WHERE id=?", (owner_extra_cid,))["status"] == "saved"
    assert (
        row("SELECT undone_at FROM feedback WHERE id=?", (owner_reject["decision_id"],))["undone_at"]
        is None
    )
    assert (
        row("SELECT COUNT(*) count FROM recommendation_outcomes")["count"] == 2
    )
    owner_outcome = row(
        "SELECT ro.label, ro.label_kind FROM recommendation_outcomes ro "
        "JOIN recommendation_impressions ri ON ri.id = ro.impression_id "
        "WHERE ri.run_id=? AND ri.candidate_id=? "
        "ORDER BY ro.id DESC LIMIT 1",
        (owner_run, owner_cid),
    )
    assert owner_outcome == {"label": 0.0, "label_kind": "explicit_feedback"}
    owner_overview = owner_client.get("/api/overview").json()
    assert owner_cid in {item["id"] for item in owner_overview["decisions"]}
    assert owner_overview["counts"]["decision_candidates"] == 2
    owner_events = [
        (item["candidate_id"], item["event_type"])
        for item in load_interaction_events()
        if not str(item.get("event_key") or "").startswith("undo-feedback:")
    ]
    assert (owner_cid, "reject") in owner_events


def test_normalized_date_sql_storygraph_partial_ranges_and_recent_reads_order(
    database,
):
    from afterword_engine.database import connect
    from afterword_engine.ingestion import (
        _storygraph_completion_date_from_entry,
        import_csv,
    )
    from afterword_engine.read_dates import normalized_date_sql

    with connect() as con:
        sql_expr = normalized_date_sql(":val")
        assert con.execute(f"SELECT {sql_expr}", {"val": "2024"}).fetchone()[0] == "2024-01-01"
        assert con.execute(f"SELECT {sql_expr}", {"val": " 2024 "}).fetchone()[0] == "2024-01-01"
        assert con.execute(f"SELECT {sql_expr}", {"val": "2024/05"}).fetchone()[0] == "2024-05-01"
        assert con.execute(f"SELECT {sql_expr}", {"val": "2024-05"}).fetchone()[0] == "2024-05-01"
        assert con.execute(f"SELECT {sql_expr}", {"val": "2024/05/19"}).fetchone()[0] == "2024-05-19"
        assert con.execute(f"SELECT {sql_expr}", {"val": "2024-05-19"}).fetchone()[0] == "2024-05-19"
        assert con.execute(f"SELECT {sql_expr}", {"val": ""}).fetchone()[0] == ""
        assert con.execute(f"SELECT {sql_expr}", {"val": None}).fetchone()[0] is None

    assert _storygraph_completion_date_from_entry("2023/01-2023/04") == "2023/04"
    assert _storygraph_completion_date_from_entry("2024-01 - 2024-05") == "2024-05"
    assert _storygraph_completion_date_from_entry("2024/05/01-2024/05") == "2024/05"
    assert _storygraph_completion_date_from_entry("2022 - 2023-11") == "2023-11"

    sg_csv = (
        "Title,Authors,Read Status,Last Date Read,Dates Read,Star Rating\n"
        "Hyphen Month Range,Range Author,read,,2024-01 - 2024-05,4.25\n"
        "Slash Month Range,Range Author,read,,2023/01-2023/04,3.75\n"
        "Year Only Read,Positive Author,read,2023,,4.75\n"
        "Exact Day In May,Day Author,read,2024-05-19,,4.5\n"
    ).encode("utf-8")
    assert import_csv(sg_csv) == {"imported": 4, "source": "storygraph_csv"}

    assert row("SELECT read_at FROM reads WHERE title='Hyphen Month Range'")["read_at"] == "2024-05"
    assert row("SELECT read_at FROM reads WHERE title='Slash Month Range'")["read_at"] == "2023/04"

    client = TestClient(app, headers=authenticated_headers())
    history_items = client.get("/api/reading-history?limit=10").json()
    titles_in_order = [item["title"] for item in history_items]
    assert titles_in_order[:4] == [
        "Exact Day In May",
        "Hyphen Month Range",
        "Slash Month Range",
        "Year Only Read",
    ]


def test_year_only_and_month_only_dates_against_historical_outcome_attribution(database):
    import asyncio
    import sys

    scripts_dir = str(Path(__file__).resolve().parents[1] / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import audit_pipeline_history

    from afterword_engine.database import connect
    from afterword_engine.decision_evidence import build_decision_evidence
    from afterword_engine.embeddings import content_hash, vector_blob
    from afterword_engine.impression_fatigue import load_unacted_visible_impression_counts
    from afterword_engine.ingestion import import_csv, import_goodreads_csv
    from afterword_engine.interaction_personalization import (
        _parse_datetime,
        load_interaction_events,
    )
    from afterword_engine.learning import record_event_in_connection
    from afterword_engine.llm_reranker import (
        _event_chronological_key,
        _parse_datetime as _reranker_parse_datetime,
        _read_recency_key,
    )
    from afterword_engine.maintenance import prune_stale_and_dismissed_embeddings
    from afterword_engine.scoring import document, score_all

    headers = authenticated_headers()
    client = TestClient(app, headers=headers)

    exposure_specs = [
        # (key, title, author, exposure_timestamp, visible_timestamp, score)
        (
            "year_pre",
            "Year Pre Exposure",
            "Author Y1",
            "2023-12-31T23:59:59.999999Z",
            "2023-12-31T23:59:59.999999Z",
            86.5,
        ),
        (
            "year_jan1",
            "Year Jan1 Boundary",
            "Author Y2",
            "2024-01-01T00:00:00Z",
            "2023-12-31T23:59:55Z",
            85.0,
        ),
        (
            "year_mid",
            "Year Mid Period",
            "Author Y3",
            "2024-06-15T12:00:00Z",
            "2024-06-15T12:00:00Z",
            84.0,
        ),
        (
            "month_pre",
            "Month Pre Exposure",
            "Author M1",
            "2024-04-30T23:59:59.999999Z",
            "2024-04-30T23:59:59.999999Z",
            83.25,
        ),
        (
            "month_day1",
            "Month First Day Boundary",
            "Author M2",
            "2024-05-01T00:00:00Z",
            "2024-04-30T23:59:55Z",
            82.0,
        ),
        (
            "month_mid",
            "Month Mid Period",
            "Author M3",
            "2024-05-15T18:30:00Z",
            "2024-05-15T18:30:00Z",
            81.0,
        ),
        (
            "month_post",
            "Month Post Period",
            "Author M4",
            "2024-06-01T00:00:00Z",
            "2024-06-01T00:00:00Z",
            80.0,
        ),
        (
            "year_multi",
            "Year Multi Exposure",
            "Author YM",
            "2023-12-31T23:59:59Z",
            "2023-12-31T23:59:59Z",
            73.25,
        ),
        (
            "month_multi",
            "Month Multi Exposure",
            "Author MM",
            "2024-04-30T23:59:59Z",
            "2024-04-30T23:59:59Z",
            71.5,
        ),
        (
            "post_year_pre",
            "Manual Year Pre Exposure",
            "Author P1",
            "2023-11-10T10:00:00Z",
            "2023-11-10T10:00:00Z",
            78.0,
        ),
        (
            "post_year_mid",
            "Manual Year Mid Period",
            "Author P2",
            "2024-03-10T10:00:00Z",
            "2024-03-10T10:00:00Z",
            77.0,
        ),
        (
            "post_hist_pre",
            "Manual Historical Pre Exposure",
            "Author P3",
            "2023-11-10T10:00:00Z",
            "2023-11-10T10:00:00Z",
            76.0,
        ),
        (
            "tracker_mid",
            "BookWyrm Partial Mid Period",
            "Author B1",
            "2024-05-10T09:00:00Z",
            "2024-05-10T09:00:00Z",
            75.0,
        ),
        (
            "editable",
            "Editable Partial Date Book",
            "Author E1",
            "2024-06-15T12:00:00Z",
            "2024-06-15T12:00:00Z",
            74.0,
        ),
        (
            "fatigue_restored",
            "Restored Then Read Partial Year",
            "Author F1",
            "2024-07-20T12:00:00Z",
            "2024-07-20T12:00:00Z",
            72.0,
        ),
    ]

    cids: dict[str, int] = {}
    run_ids: dict[str, str] = {}
    with transaction() as con:
        for key, title, author, _ts, _vis, score in exposure_specs:
            cid = _insert_accepted_candidate(con, title=title, author=author, score=score)
            cids[key] = cid
            cand = dict(con.execute("SELECT * FROM candidates WHERE id=?", (cid,)).fetchone())
            cand["genres"] = ["Literary fiction"]
            cand["explanation"] = ["Initial match"]
            cand["source_name"] = "Default"
            cand["source_weight"] = 0.5
            cand["quality_status"] = "accepted"
            cand["quality_score"] = 0.88
            cand["metadata_confidence"] = 0.85
            vec = [1.0, 0.2, 0.1, 0.0]
            con.execute(
                "INSERT OR REPLACE INTO embeddings(entity_type,entity_id,backend,model,vector,dimensions,content_hash) "
                "VALUES('candidate',?,'local','hashing-768',?,?,?)",
                (cid, vector_blob(vec), len(vec), content_hash(document(cand))),
            )

    def _create_backdated_exposure(cid: int, presented_ts: str, visible_ts: str, score: float) -> str:
        with connect() as con:
            cand = dict(con.execute("SELECT * FROM candidates WHERE id=?", (cid,)).fetchone())
            cand["score"] = score
            cand["genres"] = ["Literary fiction"]
            cand["explanation"] = ["Initial match"]
            cand["source_name"] = "Default"
            cand["source_weight"] = 0.5
            cand["quality_status"] = "accepted"
            cand["quality_score"] = 0.88
            cand["metadata_confidence"] = 0.85
            evidence = build_decision_evidence(
                con,
                base_pool=[cand],
                personalized_pool=[cand],
                final_pool=[cand],
                interaction_events=[],
                cached_vectors={cid: [1.0, 0.2, 0.1, 0.0]},
                ranking_metadata={"mode": "live"},
                discovery_slate_metadata={"applied": False},
                request_context={"status": "recommended", "limit": 24, "offset": 0},
            )
        rid = create_recommendation_run([cand], decision_evidence=evidence)
        with transaction() as con:
            con.execute(
                "UPDATE recommendation_runs SET created_at=? WHERE id=?",
                (presented_ts, rid),
            )
            con.execute(
                "UPDATE recommendation_impressions SET presented_at=?, visible_at=?, score=? WHERE run_id=?",
                (presented_ts, visible_ts, score, rid),
            )
        return rid

    for key, _title, _author, exposure_ts, visible_ts, score in exposure_specs:
        run_ids[key] = _create_backdated_exposure(cids[key], exposure_ts, visible_ts, score)

    # Seed second exposures right at the start of the ambiguous partial periods on multi-exposure candidates.
    _create_backdated_exposure(
        cids["year_multi"], "2024-01-01T00:00:00Z", "2024-01-01T00:00:00Z", 89.5
    )
    _create_backdated_exposure(
        cids["month_multi"], "2024-05-01T00:00:00Z", "2024-05-01T00:00:00Z", 91.0
    )

    # 1. Historical CSV imports with year-only ("2024") and month-only ("2024/05", "2024-05") dates:
    #    Only impressions strictly before the start of the ambiguous partial period attribute!
    gr_csv = (
        "Title,Author,My Rating,Date Read,Date Added,Exclusive Shelf,ISBN13\n"
        "Year Pre Exposure,Author Y1,5,2024,2024/01/02,read,\n"
        "Year Jan1 Boundary,Author Y2,5,2024,2024/01/02,read,\n"
        "Month First Day Boundary,Author M2,2,2024/05,2024/05/02,read,\n"
        "Month Post Period,Author M4,4,2024/05,2024/05/02,read,\n"
        "Year Multi Exposure,Author YM,5,2024,2024/01/02,read,\n"
    ).encode("utf-8")
    assert import_goodreads_csv(gr_csv) == 5

    sg_csv = (
        "Title,Authors,Read Status,Last Date Read,Dates Read,Star Rating\n"
        "Year Mid Period,Author Y3,read,2024,,4.5\n"
        "Month Pre Exposure,Author M1,read,,2024/05/01-2024/05,4.75\n"
        "Month Mid Period,Author M3,read,2024-05,,1.0\n"
        "Month Multi Exposure,Author MM,read,2024-05,,4.5\n"
    ).encode("utf-8")
    assert import_csv(sg_csv) == {"imported": 4, "source": "storygraph_csv"}

    def outcome_for_candidate(cid: int):
        return row(
            "SELECT ro.label, ro.label_kind, ri.run_id, ri.score, re.occurred_at "
            "FROM recommendation_outcomes ro "
            "JOIN recommendation_impressions ri ON ri.id = ro.impression_id "
            "JOIN recommendation_events re ON re.id = ro.event_id "
            "WHERE ri.candidate_id = ?",
            (cid,),
        )

    year_pre_outcome = outcome_for_candidate(cids["year_pre"])
    assert year_pre_outcome is not None
    assert year_pre_outcome["label"] == 1.0
    assert year_pre_outcome["label_kind"] == "rating_positive"
    assert year_pre_outcome["run_id"] == run_ids["year_pre"]
    assert year_pre_outcome["occurred_at"] == "2024"

    # Exposures at 2024-01-01T00:00:00Z (even with clock-skewed visible_at) or mid-year do not attribute.
    assert outcome_for_candidate(cids["year_jan1"]) is None
    assert outcome_for_candidate(cids["year_mid"]) is None

    month_pre_outcome = outcome_for_candidate(cids["month_pre"])
    assert month_pre_outcome is not None
    assert month_pre_outcome["label"] == 1.0
    assert month_pre_outcome["label_kind"] == "rating_positive"
    assert month_pre_outcome["run_id"] == run_ids["month_pre"]
    assert month_pre_outcome["occurred_at"] == "2024/05"

    # Exposures at 2024-05-01T00:00:00Z (even with clock-skewed visible_at), mid-month, or post-month do not attribute.
    assert outcome_for_candidate(cids["month_day1"]) is None
    assert outcome_for_candidate(cids["month_mid"]) is None
    assert outcome_for_candidate(cids["month_post"]) is None

    # Multi-exposure candidates skip the exposure at the start of the ambiguous period and attribute to the prior one.
    year_multi_outcome = outcome_for_candidate(cids["year_multi"])
    assert year_multi_outcome is not None
    assert year_multi_outcome["run_id"] == run_ids["year_multi"]
    assert year_multi_outcome["score"] == 73.25

    month_multi_outcome = outcome_for_candidate(cids["month_multi"])
    assert month_multi_outcome is not None
    assert month_multi_outcome["run_id"] == run_ids["month_multi"]
    assert month_multi_outcome["score"] == 71.5

    # Served-score attribution in GET /api/reading-history matches the same conservative start-of-period cutoff.
    history_by_title = {
        item["title"]: item for item in client.get("/api/reading-history?limit=50").json()
    }
    assert history_by_title["Year Pre Exposure"]["rank_score"] == 86.5
    assert history_by_title["Year Jan1 Boundary"]["rank_score"] is None
    assert history_by_title["Year Mid Period"]["rank_score"] is None
    assert history_by_title["Month Pre Exposure"]["rank_score"] == 83.25
    assert history_by_title["Month First Day Boundary"]["rank_score"] is None
    assert history_by_title["Month Mid Period"]["rank_score"] is None
    assert history_by_title["Year Multi Exposure"]["rank_score"] == 73.25
    assert history_by_title["Month Multi Exposure"]["rank_score"] == 71.5

    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source) "
            "VALUES('BookWyrm Partial Mid Period', 'Author B1', 5.0, '2024-05', 'bookwyrm_csv')"
        )
    assert attribute_read_outcomes()["reads_attributed"] == 0
    assert outcome_for_candidate(cids["tracker_mid"]) is None

    # 2. Interactive POST /api/recommendations/{id}/read with partial dates:
    #    - historical=False attributes strictly prior impressions and skips ambiguous in-period impressions.
    #    - historical=True (manual_history) never attributes even when impression preceded the partial period.
    resp_p1 = client.post(
        f"/api/recommendations/{cids['post_year_pre']}/read",
        json={"rating": 5, "read_at": "2024", "historical": False},
    )
    assert resp_p1.status_code == 200
    assert outcome_for_candidate(cids["post_year_pre"]) is not None

    resp_p2 = client.post(
        f"/api/recommendations/{cids['post_year_mid']}/read",
        json={"rating": 5, "read_at": "2024", "historical": False},
    )
    assert resp_p2.status_code == 200
    assert outcome_for_candidate(cids["post_year_mid"]) is None
    p2_event = row(
        "SELECT run_id, occurred_at FROM recommendation_events WHERE candidate_id=? AND event_type='read'",
        (cids["post_year_mid"],),
    )
    assert p2_event is not None and p2_event["run_id"] is None and p2_event["occurred_at"] == "2024"

    resp_p3 = client.post(
        f"/api/recommendations/{cids['post_hist_pre']}/read",
        json={"rating": 5, "read_at": "2024/05", "historical": True},
    )
    assert resp_p3.status_code == 200
    assert outcome_for_candidate(cids["post_hist_pre"]) is None
    assert (
        row("SELECT source FROM reads WHERE id=?", (resp_p3.json()["read_id"],))["source"]
        == "manual_history"
    )

    # 3. Mutable PUT /api/reading-history/{id}: full date -> year-only / month-only retraction -> later month re-attribution.
    resp_e1 = client.post(
        f"/api/recommendations/{cids['editable']}/read",
        json={"rating": 5, "read_at": "2024-08-20", "historical": False},
    )
    assert resp_e1.status_code == 200
    editable_read_id = resp_e1.json()["read_id"]
    assert outcome_for_candidate(cids["editable"]) is not None
    evidence_outcomes_initial = row(
        "SELECT COUNT(*) count FROM recommendation_evidence_outcomes WHERE candidate_id=?",
        (cids["editable"],),
    )["count"]
    assert evidence_outcomes_initial == 1

    # Narrowing read_at from 2024-08-20 to ambiguous year "2024" retracts the 2024-06-15 exposure outcome!
    assert (
        client.put(f"/api/reading-history/{editable_read_id}", json={"read_at": "2024"}).status_code
        == 200
    )
    assert outcome_for_candidate(cids["editable"]) is None
    latest_ev_event = row(
        "SELECT run_id, occurred_at FROM recommendation_evidence_events "
        "WHERE candidate_id=? ORDER BY id DESC LIMIT 1",
        (cids["editable"],),
    )
    assert latest_ev_event["run_id"] is None
    assert latest_ev_event["occurred_at"] == "2024"

    # Month "2024-06" still encompasses 2024-06-15, so it remains unattributed.
    assert (
        client.put(
            f"/api/reading-history/{editable_read_id}", json={"read_at": "2024-06"}
        ).status_code
        == 200
    )
    assert outcome_for_candidate(cids["editable"]) is None

    # Moving read_at to "2024-07" (start 2024-07-01 > 2024-06-15) re-attributes the exposure!
    assert (
        client.put(
            f"/api/reading-history/{editable_read_id}", json={"read_at": "2024-07"}
        ).status_code
        == 200
    )
    reattributed = outcome_for_candidate(cids["editable"])
    assert reattributed is not None
    assert reattributed["label"] == 1.0
    assert reattributed["occurred_at"] == "2024-07"
    assert (
        row(
            "SELECT COUNT(*) count FROM recommendation_evidence_outcomes WHERE candidate_id=?",
            (cids["editable"],),
        )["count"]
        > evidence_outcomes_initial
    )

    # 4. Downstream SQL normalization & chronology consumers:
    #    - learning.record_event_in_connection orders partial "2024" read ahead of 2023 librarr_import
    #    - impression_fatigue excludes candidates acted on via partial-date read after an earlier restore
    #    - interaction_personalization, llm_reranker, score_all, maintenance, and audit_pipeline_history
    with transaction() as con:
        first_import = record_event_in_connection(
            con,
            event_key="librarr-pre-2023",
            candidate_id=cids["post_year_pre"],
            event_type="librarr_import",
            source="librarr",
            occurred_at="2023-11-01T12:00:00Z",
        )
        second_import = record_event_in_connection(
            con,
            event_key="librarr-post-2024",
            candidate_id=cids["post_year_pre"],
            event_type="librarr_import",
            source="librarr",
            occurred_at="2024-09-01T12:00:00Z",
        )
        assert second_import["duplicate"] is False
        assert second_import["id"] != first_import["id"]

        record_event_in_connection(
            con,
            event_key="restore-fatigue-2023",
            candidate_id=cids["fatigue_restored"],
            event_type="restore",
            source="ui",
            occurred_at="2023-11-15T10:00:00Z",
        )
        record_event_in_connection(
            con,
            event_key="read-fatigue-partial-2024",
            candidate_id=cids["fatigue_restored"],
            event_type="read",
            value=4.5,
            source="read_import",
            occurred_at="2024",
        )

    with connect() as con:
        events = load_interaction_events(con)
        partial_events = [
            ev
            for ev in events
            if ev.get("occurred_at") in {"2024", "2024/05", "2024-05", "2024-07"}
        ]
        assert len(partial_events) >= 4
        assert all(_parse_datetime(ev.get("occurred_at")) is not None for ev in partial_events)
        assert all(
            _reranker_parse_datetime(ev.get("occurred_at")) is not None
            for ev in partial_events
        )
        occurred_order = [ev.get("occurred_at") for ev in events]
        assert occurred_order.index("2024-07") < occurred_order.index("2024/05")
        assert occurred_order.index("2024/05") < occurred_order.index("2024")
        assert occurred_order.index("2024") < occurred_order.index("2023-11-15T10:00:00Z")

        ev_keys = [
            _event_chronological_key(idx, {"id": idx + 1, "occurred_at": raw_ts})
            for idx, raw_ts in enumerate(["2024", "2024/05", "2024-05-15"])
        ]
        assert all(key[0] == 1 for key in ev_keys)
        assert ev_keys[0] < ev_keys[1] < ev_keys[2]

        read_keys = [
            _read_recency_key(idx, {"id": idx + 1, "read_at": raw_ts})
            for idx, raw_ts in enumerate(["2024", "2024-05", "2024-05-15"])
        ]
        assert all(key[0] == 1 for key in read_keys)
        assert read_keys[0] < read_keys[1] < read_keys[2]

        fatigue_counts = load_unacted_visible_impression_counts(
            con,
            window_days=3650,
            now=datetime(2024, 8, 1, tzinfo=UTC),
        )
        assert cids["editable"] not in fatigue_counts
        assert cids["fatigue_restored"] not in fatigue_counts

        export_tables = {
            table: [dict(r) for r in con.execute(f"SELECT * FROM {table}").fetchall()]
            for table in (
                "recommendation_runs",
                "recommendation_impressions",
                "recommendation_events",
                "recommendation_outcomes",
                "reads",
                "feedback",
                "candidates",
                "candidate_quality",
                "settings",
            )
        }

    with transaction() as con:
        con.execute("DELETE FROM embeddings")
    asyncio.run(score_all("local", "hashing-768"))
    assert (
        row(
            "SELECT dimensions FROM embeddings WHERE entity_type='candidate' AND entity_id=?",
            (cids["post_year_pre"],),
        )["dimensions"]
        == 768
    )
    prune_stats = prune_stale_and_dismissed_embeddings()
    assert prune_stats["removed_dismissed"] >= 0

    audit_report = audit_pipeline_history.build_report(export_tables)
    chronology_counts = audit_report["outcome_telemetry"]["event_vs_presentation_time"]
    assert chronology_counts.get("day_strictly_after", 0) == 6
    assert chronology_counts.get("missing_or_invalid_time", 0) == 0
    assert chronology_counts.get("same_utc_day", 0) == 0
    assert chronology_counts.get("day_before", 0) == 0


