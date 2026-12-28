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
from afterword_engine.decision_evidence import build_decision_evidence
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
        json={"action": "maybe_later", "defer_until": "2199-01-01"},
    ).status_code == 200

    defer_resp = client.post(
        f"/api/recommendations/{deferred_id}/feedback",
        json={"action": "maybe_later", "defer_until": "2199-01-01"},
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
        f"/api/recommendations/{cid}/feedback", json={"action": "maybe_later", "defer_until": "2199-01-01"}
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
    token = client.post(
        "/api/settings/api-tokens", json={"name": "History Test", "scope": "read_write"}
    ).json()["token"]
    v1_headers = {"Authorization": f"Bearer {token}"}

    root_endpoints = client.get("/api/v1", headers=v1_headers).json()["endpoints"]
    assert root_endpoints["mark_read"] == "POST /api/v1/recommendations/{candidate_id}/read"
    assert root_endpoints["reading_history"] == "GET /api/v1/reading-history"
    assert root_endpoints["reading_history_rating"] == "PUT /api/v1/reading-history/{read_id}"
    assert root_endpoints["reading_history_delete"] == "DELETE /api/v1/reading-history/{read_id}"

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

    # PATCH is not exposed on reading-history entries; DELETE validates IDs and target_status.
    assert client.patch(f"/api/reading-history/{read_id}", json={"rating": 3}).status_code == 405
    assert client.delete("/api/reading-history/0").status_code == 404
    assert client.delete("/api/reading-history/-1").status_code == 404
    assert client.delete("/api/reading-history/999999").status_code == 404
    assert client.delete("/api/v1/reading-history/999999", headers=v1_headers).status_code == 404
    assert (
        client.request(
            "DELETE",
            f"/api/reading-history/{read_id}?target_status=discover",
            json={"target_status": "shortlist"},
        ).status_code
        == 400
    )
    assert (
        client.request(
            "DELETE",
            f"/api/reading-history/{read_id}",
            json={"target_status": "invalid"},
        ).status_code
        == 422
    )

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


def test_reconcile_read_outcomes_ignores_legacy_non_discovery_runs_on_date_and_rating_edits(database):
    headers = authenticated_headers()
    with transaction() as con:
        cid = _insert_accepted_candidate(con, title="Legacy Shortlist Exposure", author="Merge Author")
        non_discovery_run_id = str(uuid.uuid4())
        con.execute(
            "INSERT INTO recommendation_runs"
            "(id,policy,policy_version,session_id,candidate_count,metadata,created_at) "
            "VALUES(?,?,?,?,?,?,?)",
            (
                non_discovery_run_id,
                "deterministic",
                "v1",
                "",
                1,
                json.dumps({"status": "saved", "limit": 24}),
                "2025-04-01T10:00:00Z",
            ),
        )
        con.execute(
            "INSERT INTO recommendation_impressions"
            "(run_id,candidate_id,rank,score,propensity,presented_at,visible_at) "
            "VALUES(?,?,1,81.0,1.0,?,?)",
            (
                non_discovery_run_id,
                cid,
                "2025-04-01T10:00:00Z",
                "2025-04-01T10:00:00Z",
            ),
        )

    client = TestClient(app, headers=headers)
    marked = client.post(
        f"/api/recommendations/{cid}/read",
        json={"rating": 5, "read_at": "2025-04-05"},
    )
    assert marked.status_code == 200
    read_id = marked.json()["read_id"]
    assert (
        row("SELECT COUNT(*) count FROM recommendation_outcomes WHERE read_id=?", (read_id,))["count"]
        == 0
    )

    # Rating-only edit (sync_read_rating_in_connection) and date edit (reconcile_read_outcomes_in_connection)
    # must both continue ignoring the legacy non-discovery shortlist run.
    assert client.put(f"/api/reading-history/{read_id}", json={"rating": 3}).status_code == 200
    assert client.put(f"/api/reading-history/{read_id}", json={"read_at": "2025-04-10"}).status_code == 200
    assert (
        row("SELECT COUNT(*) count FROM recommendation_outcomes WHERE read_id=?", (read_id,))["count"]
        == 0
    )
    assert (
        row(
            "SELECT COUNT(*) count FROM recommendation_evidence_events WHERE run_id=?",
            (non_discovery_run_id,),
        )["count"]
        == 0
    )

    # Once a genuine discovery impression precedes read_at, reconciliation attributes cleanly.
    with transaction() as con:
        discovery_run_id = _insert_run_and_impression(
            con, cid, visible_at="2025-04-08T09:00:00Z", score=86.0
        )
    updated = client.put(
        f"/api/reading-history/{read_id}",
        json={"read_at": "2025-04-12", "rating": 5},
    )
    assert updated.status_code == 200
    attributed = row(
        "SELECT ro.label,ro.label_kind,ri.run_id "
        "FROM recommendation_outcomes ro "
        "JOIN recommendation_impressions ri ON ri.id=ro.impression_id "
        "WHERE ro.read_id=?",
        (read_id,),
    )
    assert attributed is not None
    assert attributed["run_id"] == discovery_run_id
    assert attributed["label"] == 1.0
    assert attributed["label_kind"] == "rating_positive"


def test_delete_reading_history_purges_per_read_evidence_outcomes_metadata_and_restores_discover(database):
    headers = authenticated_headers()
    client = TestClient(app, headers=headers)

    with transaction() as con:
        con.execute("UPDATE settings SET value='local' WHERE key='embedding_backend'")
        con.execute("UPDATE settings SET value='hashing-768' WHERE key='embedding_model'")
        disabled_source_id = int(
            con.execute(
                "INSERT INTO sources(name,url,enabled,kind,is_default) "
                "VALUES('Disabled Source','https://example.test/disabled',0,'web',0)"
            ).lastrowid
        )
        accepted_cid = _insert_accepted_candidate(
            con,
            title="Accidental CSV Import",
            author="Unique Deleted Author",
            score=82.5,
            status="recommended",
            quality_status="accepted",
        )
        quarantined_cid = _insert_accepted_candidate(
            con,
            title="Accidental CSV Import (Paperback Edition)",
            author="Unique Deleted Author",
            score=64.0,
            status="read",
            source_id=disabled_source_id,
            quality_status="quarantine",
            explanation=["Old explanation"],
        )
        con.execute(
            "UPDATE candidate_quality SET work_id='/works/OL90001W', provider='openlibrary' WHERE candidate_id IN (?,?)",
            (accepted_cid, quarantined_cid),
        )
        other_author_cid = _insert_accepted_candidate(
            con,
            title="Second Book By Deleted Author",
            author="Unique Deleted Author",
            score=77.0,
            status="recommended",
            explanation=[
                "You rated a book by this author highly",
                "Closest highly rated title: Accidental CSV Import",
                "From Default",
            ],
        )
        sibling_cid = _insert_accepted_candidate(
            con,
            title="Kept Beloved Book",
            author="Kept Favorite Author",
            score=91.0,
            status="recommended",
        )
        fresh_discover_cid = _insert_accepted_candidate(
            con,
            title="Fresh Space Opera",
            author="Kept Favorite Author",
            score=79.0,
            status="recommended",
        )
        target_run_id = _insert_run_and_impression(
            con,
            accepted_cid,
            visible_at="2026-02-01T10:00:00+00:00",
            score=82.5,
        )
        sibling_run_id = _insert_run_and_impression(
            con,
            sibling_cid,
            visible_at="2026-02-02T10:00:00+00:00",
            score=91.0,
        )

    marked_target = client.post(
        f"/api/recommendations/{accepted_cid}/read",
        json={"rating": 5, "read_at": "2026-02-05"},
    )
    assert marked_target.status_code == 200
    target_read_id = int(marked_target.json()["read_id"])

    marked_sibling = client.post(
        f"/api/recommendations/{sibling_cid}/read",
        json={"rating": 5, "read_at": "2026-02-06"},
    )
    assert marked_sibling.status_code == 200
    sibling_read_id = int(marked_sibling.json()["read_id"])

    # Run scoring so real scoring_batches, scoring_batch_reads, and read embeddings are persisted.
    asyncio.run(score_all(backend="local", model="hashing-768"))

    from afterword_engine.ingestion import read_metadata_identity_hash

    with transaction() as con:
        # Attach per-read metadata, provenance, and association_evidence on both reads.
        for rid, work_id in ((target_read_id, "/works/OL90001W"), (sibling_read_id, "/works/OL90002W")):
            read_row = dict(con.execute("SELECT * FROM reads WHERE id=?", (rid,)).fetchone())
            con.execute(
                "INSERT OR REPLACE INTO read_metadata"
                "(read_id,verified_work_id,identity_provider,identity_provider_id,identity_hash,description) "
                "VALUES(?,?,'openlibrary',?,?,'Enriched summary')",
                (rid, work_id, work_id, read_metadata_identity_hash(read_row)),
            )
            con.execute(
                "INSERT OR REPLACE INTO metadata_field_provenance"
                "(entity_type,entity_id,field,provider,provider_id,confidence) "
                "VALUES('read',?,'description','openlibrary',?,0.95)",
                (rid, work_id),
            )
        assoc_run_id = "assoc-run-1"
        con.execute(
            "INSERT INTO association_runs(id,provider,status,seed_count) VALUES(?,'openlibrary_lists','complete',2)",
            (assoc_run_id,),
        )
        con.execute(
            "INSERT INTO association_evidence"
            "(provider,seed_read_id,candidate_id,external_id,run_id) "
            "VALUES('openlibrary_lists',?,?,'ext-target',?)",
            (target_read_id, fresh_discover_cid, assoc_run_id),
        )
        con.execute(
            "INSERT INTO association_evidence"
            "(provider,seed_read_id,candidate_id,external_id,run_id) "
            "VALUES('openlibrary_lists',?,?,'ext-sibling',?)",
            (sibling_read_id, fresh_discover_cid, assoc_run_id),
        )
        # Re-set custom stale explanation bullets on other_author_cid to verify immediate explanation scrubbing.
        con.execute(
            "UPDATE candidates SET explanation=? WHERE id=?",
            (
                json.dumps(
                    [
                        "You rated a book by this author highly",
                        "Closest highly rated title: Accidental CSV Import",
                        "From Default",
                    ]
                ),
                other_author_cid,
            ),
        )
        con.execute("DELETE FROM jobs")

    assert row("SELECT COUNT(*) count FROM scoring_batch_reads WHERE read_id=?", (target_read_id,))["count"] >= 1
    assert row("SELECT COUNT(*) count FROM embeddings WHERE entity_type='read' AND entity_id=?", (target_read_id,))["count"] >= 1
    assert row("SELECT COUNT(*) count FROM recommendation_outcomes WHERE read_id=?", (target_read_id,))["count"] == 1

    # Before deletion, accepted_cid is suppressed from Discover and digest_preview.
    pre_recs = client.get("/api/recommendations?status=recommended").json()
    assert accepted_cid not in {item["id"] for item in pre_recs}
    pre_digest_ids = {item["id"] for item in digest_preview()["items"]}
    assert accepted_cid not in pre_digest_ids

    deleted = client.delete(f"/api/reading-history/{target_read_id}")
    assert deleted.status_code == 200
    payload = deleted.json()
    assert payload["deleted_id"] == target_read_id
    assert payload["id"] == target_read_id
    assert payload["target_status"] == "discover"
    assert set(payload["updated_candidate_ids"]) == {accepted_cid, quarantined_cid}
    assert {item["id"]: item["status"] for item in payload["restored_candidates"]} == {
        accepted_cid: "recommended",
        quarantined_cid: "new",
    }
    assert payload["still_suppressed_by_other_read"] is False
    assert payload["job_id"]

    # Target read and ALL derived artifacts are completely erased without leaving NULL read_id outcomes.
    assert row("SELECT * FROM reads WHERE id=?", (target_read_id,)) is None
    assert row("SELECT COUNT(*) count FROM scoring_batch_reads WHERE read_id=?", (target_read_id,))["count"] == 0
    assert row("SELECT COUNT(*) count FROM recommendation_outcomes WHERE read_id=?", (target_read_id,))["count"] == 0
    assert (
        row(
            "SELECT COUNT(*) count FROM recommendation_outcomes "
            "WHERE read_id IS NULL AND label_kind NOT IN ('explicit_feedback','librarr_import')"
        )["count"]
        == 0
    )
    assert (
        row(
            "SELECT COUNT(*) count FROM recommendation_events WHERE event_key LIKE ?",
            (f"%{target_read_id:08d}%",),
        )["count"]
        == 0
    )
    assert (
        row(
            "SELECT COUNT(*) count FROM recommendation_evidence_outcomes WHERE event_key LIKE ?",
            (f"%{target_read_id:08d}%",),
        )["count"]
        == 0
    )
    assert (
        row(
            "SELECT COUNT(*) count FROM recommendation_evidence_events WHERE event_key LIKE ?",
            (f"%{target_read_id:08d}%",),
        )["count"]
        == 0
    )
    assert row("SELECT COUNT(*) count FROM read_metadata WHERE read_id=?", (target_read_id,))["count"] == 0
    assert (
        row(
            "SELECT COUNT(*) count FROM metadata_field_provenance WHERE entity_type='read' AND entity_id=?",
            (target_read_id,),
        )["count"]
        == 0
    )
    assert row("SELECT COUNT(*) count FROM association_evidence WHERE seed_read_id=?", (target_read_id,))["count"] == 0
    assert (
        row(
            "SELECT COUNT(*) count FROM embeddings WHERE entity_type='read' AND entity_id=?",
            (target_read_id,),
        )["count"]
        == 0
    )
    assert row("SELECT COUNT(*) count FROM recommendation_run_evidence WHERE run_id=?", (target_run_id,))["count"] == 0
    assert row("SELECT COUNT(*) count FROM recommendation_runs WHERE id=?", (target_run_id,))["count"] == 1

    # Stale explanation strings citing only the deleted read/author are scrubbed immediately.
    scrubbed_expl = json.loads(
        row("SELECT explanation FROM candidates WHERE id=?", (other_author_cid,))["explanation"]
    )
    assert scrubbed_expl == ["From Default"]

    # Quarantined/disabled candidate resets to 'new' with zero score and empty explanation.
    quarantined_after = row("SELECT status,score,explanation,score_batch_id FROM candidates WHERE id=?", (quarantined_cid,))
    assert quarantined_after["status"] == "new"
    assert quarantined_after["score"] == 0
    assert quarantined_after["explanation"] == "[]"
    assert quarantined_after["score_batch_id"] is None

    # Sibling read entry and its metadata/provenance/outcomes/associations remain intact.
    assert row("SELECT id FROM reads WHERE id=?", (sibling_read_id,)) is not None
    assert row("SELECT COUNT(*) count FROM read_metadata WHERE read_id=?", (sibling_read_id,))["count"] == 1
    assert (
        row(
            "SELECT COUNT(*) count FROM metadata_field_provenance WHERE entity_type='read' AND entity_id=?",
            (sibling_read_id,),
        )["count"]
        == 1
    )
    assert row("SELECT COUNT(*) count FROM association_evidence WHERE seed_read_id=?", (sibling_read_id,))["count"] == 1
    assert row("SELECT COUNT(*) count FROM recommendation_outcomes WHERE read_id=?", (sibling_read_id,))["count"] == 1
    assert row("SELECT COUNT(*) count FROM recommendation_runs WHERE id=?", (sibling_run_id,))["count"] == 1

    # ReadIdentityIndex suppression is lifted across recommendations, scoring, and digest_preview.
    asyncio.run(score_all(backend="local", model="hashing-768"))
    with transaction() as con:
        con.execute("UPDATE candidates SET score=95.0 WHERE id=?", (accepted_cid,))
        con.execute("UPDATE settings SET value='50' WHERE key='digest_minimum_score'")
        con.execute("UPDATE settings SET value='10' WHERE key='digest_maximum_books'")
        con.execute("UPDATE settings SET value='0' WHERE key='digest_only_new'")

    post_recs = client.get("/api/recommendations?status=recommended").json()
    assert accepted_cid in {item["id"] for item in post_recs}
    post_digest_ids = {item["id"] for item in digest_preview()["items"]}
    assert accepted_cid in post_digest_ids

    # Queued score job is deduplicated across back-to-back deletes.
    with transaction() as con:
        extra_r1 = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,source) VALUES('Extra One','Writer X',4,'goodreads_csv')"
            ).lastrowid
        )
        extra_r2 = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,source) VALUES('Extra Two','Writer Y',3,'goodreads_csv')"
            ).lastrowid
        )
    d1 = client.delete(f"/api/reading-history/{extra_r1}")
    d2 = client.delete(f"/api/reading-history/{extra_r2}")
    assert d1.status_code == 200 and d2.status_code == 200
    assert d1.json()["job_id"] == d2.json()["job_id"]
    assert row("SELECT COUNT(*) count FROM jobs WHERE kind='score' AND status='queued'")["count"] == 1


def test_delete_reading_history_move_to_shortlist_multi_edition_suppression_and_v1_isolation(database):
    headers = authenticated_headers()
    client = TestClient(app, headers=headers)
    token_res = client.post(
        "/api/settings/api-tokens",
        json={"name": "delete-history-script", "scope": "read_write"},
    )
    assert token_res.status_code == 200
    v1_headers = {"authorization": f"Bearer {token_res.json()['token']}"}

    # Unauthenticated v1 DELETE is rejected.
    unauth_client = TestClient(app)
    assert unauth_client.delete("/api/v1/reading-history/1").status_code == 401

    with transaction() as con:
        saved_cid = _insert_accepted_candidate(
            con,
            title="Mistakenly Marked Read",
            author="Shortlist Author",
            score=89.0,
            status="saved",
        )
        imported_cid = _insert_accepted_candidate(
            con,
            title="Librarr Imported Book",
            author="Librarr Author",
            score=92.0,
            status="imported",
        )
        con.execute(
            "INSERT INTO librarr_imports(candidate_id,idempotency_key,status,remote_id) "
            "VALUES(?,'librarr-import-test-1','complete','remote-1')",
            (imported_cid,),
        )
        multi_ed_cid = _insert_accepted_candidate(
            con,
            title="The Left Hand of Darkness",
            author="Ursula K. Le Guin",
            score=94.0,
            status="recommended",
        )
        con.execute(
            "UPDATE candidates SET isbn13='9780441478125' WHERE id=?",
            (multi_ed_cid,),
        )
        con.execute("UPDATE candidate_quality SET work_id='/works/OL59864W', provider='openlibrary' WHERE candidate_id=?", (multi_ed_cid,))

    saved_read = client.post(f"/api/recommendations/{saved_cid}/read", json={"rating": 4}).json()
    imported_read = client.post(f"/api/recommendations/{imported_cid}/read", json={"rating": 5}).json()

    # 1. Move to Shortlist via v1 JSON body restores status='saved' and records save feedback + explicit outcome.
    res_saved = unauth_client.request(
        "DELETE",
        f"/api/v1/reading-history/{saved_read['read_id']}",
        headers=v1_headers,
        json={"target_status": "shortlist"},
    )
    assert res_saved.status_code == 200
    body_saved = res_saved.json()
    assert body_saved["target_status"] == "shortlist"
    assert body_saved["updated_candidate_ids"] == [saved_cid]
    assert body_saved["restored_candidates"] == [{"id": saved_cid, "status": "saved"}]
    assert row("SELECT status FROM candidates WHERE id=?", (saved_cid,))["status"] == "saved"
    fb_saved = row(
        "SELECT id,action,previous_status FROM feedback WHERE candidate_id=? ORDER BY id DESC LIMIT 1",
        (saved_cid,),
    )
    assert fb_saved["action"] == "save"
    assert fb_saved["previous_status"] == "read"
    save_event = row(
        "SELECT event_type,source FROM recommendation_events WHERE event_key=?",
        (f"feedback:{fb_saved['id']}",),
    )
    assert save_event is not None
    assert save_event["event_type"] == "save"

    # 2. Move to Shortlist via v1 query param restores Librarr book to status='imported'.
    res_imported = unauth_client.delete(
        f"/api/v1/reading-history/{imported_read['read_id']}?target_status=shortlist",
        headers=v1_headers,
    )
    assert res_imported.status_code == 200
    assert res_imported.json()["restored_candidates"] == [{"id": imported_cid, "status": "imported"}]
    assert row("SELECT status FROM candidates WHERE id=?", (imported_cid,))["status"] == "imported"

    # 3. Multi-edition suppression: two read rows matching the same work keep candidate suppressed until both are deleted.
    marked_ed1 = client.post(
        f"/api/recommendations/{multi_ed_cid}/read",
        json={"rating": 5},
    ).json()
    ed1_read_id = int(marked_ed1["read_id"])
    with transaction() as con:
        con.execute(
            "UPDATE reads SET isbn='9780441478125', openlibrary_work_id='/works/OL59864W' WHERE id=?",
            (ed1_read_id,),
        )
        ed2_read_id = int(
            con.execute(
                "INSERT INTO reads(title,author,isbn,openlibrary_work_id,rating,source) "
                "VALUES('The Left Hand of Darkness (50th Anniversary Edition)','Ursula K. Le Guin','9780441007318','/works/OL59864W',4,'goodreads_csv')"
            ).lastrowid
        )

    del_ed1 = client.delete(f"/api/reading-history/{ed1_read_id}")
    assert del_ed1.status_code == 200
    assert del_ed1.json()["updated_candidate_ids"] == []
    assert del_ed1.json()["still_suppressed_by_other_read"] is True
    assert row("SELECT status FROM candidates WHERE id=?", (multi_ed_cid,))["status"] == "read"
    assert multi_ed_cid not in {item["id"] for item in client.get("/api/recommendations?status=recommended").json()}

    # Deleting the second edition lifts suppression and restores the candidate to Discover!
    del_ed2 = client.delete(f"/api/reading-history/{ed2_read_id}")
    assert del_ed2.status_code == 200
    assert del_ed2.json()["updated_candidate_ids"] == [multi_ed_cid]
    assert del_ed2.json()["still_suppressed_by_other_read"] is False
    assert row("SELECT status FROM candidates WHERE id=?", (multi_ed_cid,))["status"] == "recommended"
    assert multi_ed_cid in {item["id"] for item in client.get("/api/recommendations?status=recommended").json()}

    # 3b. Decoupled Open Library work IDs + read_metadata match across editions while unverified v6 catalog ISBN bags do not collide.
    from afterword_engine.ingestion import read_metadata_identity_hash

    with transaction() as con:
        decoupled_cid = _insert_accepted_candidate(
            con,
            title="Translated Edition Title",
            author="Different Pen Name",
            score=87.0,
            status="read",
        )
        con.execute(
            "UPDATE candidate_quality SET provider='google_books', work_id='gb-work-777', "
            "openlibrary_work_id='/works/OL77777W', audit_version='candidate-quality-v6' "
            "WHERE candidate_id=?",
            (decoupled_cid,),
        )
        unverified_bag_cid = _insert_accepted_candidate(
            con,
            title="Unrelated Anthology",
            author="Unrelated Editor",
            score=81.0,
            status="read",
        )
        con.execute(
            "UPDATE candidate_quality SET isbn13='9780140449136', isbn_verified=0, "
            "audit_version='candidate-quality-v6' WHERE candidate_id=?",
            (unverified_bag_cid,),
        )
        decoupled_read_id = int(
            con.execute(
                "INSERT INTO reads(title,author,isbn,rating,source) "
                "VALUES('Original Edition Title','Original Author','9780140449136',5,'goodreads_csv')"
            ).lastrowid
        )
        decoupled_read_row = dict(
            con.execute("SELECT * FROM reads WHERE id=?", (decoupled_read_id,)).fetchone()
        )
        con.execute(
            "INSERT OR REPLACE INTO read_metadata"
            "(read_id,verified_work_id,identity_provider,identity_provider_id,identity_hash) "
            "VALUES(?,'/works/OL77777W','openlibrary','/works/OL77777W',?)",
            (decoupled_read_id, read_metadata_identity_hash(decoupled_read_row)),
        )

    del_decoupled = client.delete(f"/api/reading-history/{decoupled_read_id}")
    assert del_decoupled.status_code == 200
    assert del_decoupled.json()["updated_candidate_ids"] == [decoupled_cid]
    assert row("SELECT status FROM candidates WHERE id=?", (decoupled_cid,))["status"] == "recommended"
    assert row("SELECT status FROM candidates WHERE id=?", (unverified_bag_cid,))["status"] == "read"

    # 3c. Multi-source candidate_sources (#446) and per-source genre filter exclusions (#447):
    # - A candidate whose primary source_id is disabled still restores to 'recommended' when linked
    #   to another enabled source in candidate_sources.
    # - A candidate whose only enabled source now excludes its genres resets to 'new' instead of 'recommended'.
    with transaction() as con:
        disabled_src_id = int(
            con.execute(
                "INSERT INTO sources(name,url,kind,enabled,filters) "
                "VALUES('Disabled Primary','https://example.com/disabled','rss',0,'{}')"
            ).lastrowid
        )
        enabled_secondary_src_id = int(
            con.execute(
                "INSERT INTO sources(name,url,kind,enabled,filters) "
                "VALUES('Enabled Secondary','https://example.com/enabled','rss',1,'{}')"
            ).lastrowid
        )
        filtered_src_id = int(
            con.execute(
                "INSERT INTO sources(name,url,kind,enabled,filters) "
                "VALUES('Filtered Source','https://example.com/filtered','rss',1,?)",
                (json.dumps({"include_genres": [], "exclude_genres": ["Horror"]}),),
            ).lastrowid
        )
        shared_cid = _insert_accepted_candidate(
            con,
            title="Shared Multi-Source Book",
            author="Shared Author",
            score=88.0,
            status="read",
            source_id=disabled_src_id,
        )
        con.execute(
            "INSERT OR IGNORE INTO candidate_sources(candidate_id, source_id) VALUES(?, ?), (?, ?)",
            (shared_cid, disabled_src_id, shared_cid, enabled_secondary_src_id),
        )
        shared_read_id = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,source) VALUES('Shared Multi-Source Book','Shared Author',4,'manual')"
            ).lastrowid
        )
        excluded_cid = _insert_accepted_candidate(
            con,
            title="Genre Excluded Book",
            author="Excluded Author",
            score=84.0,
            status="read",
            source_id=filtered_src_id,
        )
        con.execute(
            "UPDATE candidates SET genres=? WHERE id=?",
            (json.dumps(["Horror"]), excluded_cid),
        )
        con.execute(
            "INSERT OR IGNORE INTO candidate_sources(candidate_id, source_id) VALUES(?, ?)",
            (excluded_cid, filtered_src_id),
        )
        excluded_read_id = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,source) VALUES('Genre Excluded Book','Excluded Author',4,'manual')"
            ).lastrowid
        )

    del_shared = client.delete(f"/api/reading-history/{shared_read_id}")
    assert del_shared.status_code == 200
    assert del_shared.json()["restored_candidates"] == [{"id": shared_cid, "status": "recommended"}]
    assert row("SELECT status FROM candidates WHERE id=?", (shared_cid,))["status"] == "recommended"
    assert shared_cid in {item["id"] for item in client.get("/api/recommendations?status=recommended").json()}

    del_excluded = client.delete(f"/api/reading-history/{excluded_read_id}")
    assert del_excluded.status_code == 200
    assert del_excluded.json()["restored_candidates"] == [{"id": excluded_cid, "status": "new"}]
    assert row("SELECT status, score FROM candidates WHERE id=?", (excluded_cid,))["status"] == "new"

    # 4. Tenant isolation on DELETE (both browser session and v1 bearer token).
    with transaction() as con:
        owner_secret_read_id = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,source) VALUES('Owner Private Read','Private Writer',5,'manual')"
            ).lastrowid
        )
    bob = profiles.create_account("bob-reader", "bob-password-with-enough-length")
    profiles.update_password(bob["id"], "bob-password-with-enough-length")
    with profile_scope(bob["profile_id"]):
        initialize(seed_demo=False)
    bob_session, _ = profiles.create_session(bob["id"])
    bob_client = TestClient(app, headers={"x-bookward-session": bob_session})
    bob_token = bob_client.post(
        "/api/settings/api-tokens", json={"name": "bob-script", "scope": "read_write"}
    ).json()["token"]
    bob_v1_headers = {"authorization": f"Bearer {bob_token}"}

    assert bob_client.delete(f"/api/reading-history/{owner_secret_read_id}").status_code == 404
    assert unauth_client.delete(f"/api/v1/reading-history/{owner_secret_read_id}", headers=bob_v1_headers).status_code == 404
    assert row("SELECT title FROM reads WHERE id=?", (owner_secret_read_id,))["title"] == "Owner Private Read"


def test_delete_reading_history_coordinates_shared_runs_exact_candidate_states_and_librarr(database):
    from datetime import UTC, datetime
    from afterword_engine.interaction_personalization import (
        _latest_observations,
        load_interaction_events,
    )
    from afterword_engine.learning import create_recommendation_run, record_events
    from afterword_engine.main import _record_librarr_import_in_connection

    headers = authenticated_headers()
    client = TestClient(app, headers=headers)

    with transaction() as con:
        disabled_src_id = int(
            con.execute(
                "INSERT INTO sources(name,url,kind,enabled,filters) "
                "VALUES('Disabled Archive Source','https://example.test/disabled-archive','rss',0,'{}')"
            ).lastrowid
        )
        sibling_shortlisted_cid = _insert_accepted_candidate(
            con,
            title="Sibling Slate Keeper",
            author="Slate Author One",
            score=93.0,
            status="recommended",
        )
        discover_saved_cid = _insert_accepted_candidate(
            con,
            title="Return To Discover After Save And Import",
            author="Slate Author Two",
            score=86.0,
            status="recommended",
            explanation=["Matches your space opera history", "From Default"],
        )
        discover_dormant_cid = _insert_accepted_candidate(
            con,
            title="Return To Dormant New On Paused Source",
            author="Slate Author Dormant",
            score=79.5,
            status="recommended",
            source_id=disabled_src_id,
            explanation=["Paused source match"],
        )
        shortlist_saved_cid = _insert_accepted_candidate(
            con,
            title="Keep High Confidence Save",
            author="Slate Author Three",
            score=88.0,
            status="recommended",
            explanation=["Strong prose match"],
        )
        shortlist_imported_cid = _insert_accepted_candidate(
            con,
            title="Keep Librarr Import Outcome",
            author="Slate Author Four",
            score=90.0,
            status="recommended",
            explanation=["Award shortlist match"],
        )
        retracted_import_cid = _insert_accepted_candidate(
            con,
            title="Restored After Import Then Re-Saved",
            author="Slate Author Five",
            score=84.5,
            status="recommended",
        )
        rejected_then_read_cid = _insert_accepted_candidate(
            con,
            title="Rejected Before Reading",
            author="Slate Author Six",
            score=81.0,
            status="recommended",
        )
        csv_maybe_later_cid = _insert_accepted_candidate(
            con,
            title="Deferred Disabled Source Book",
            author="Catalog Author Seven",
            score=76.0,
            status="maybe_later",
            source_id=disabled_src_id,
            quality_status="pending",
        )
        csv_already_saved_cid = _insert_accepted_candidate(
            con,
            title="Already Shortlisted Catalog Book",
            author="Catalog Author Eight",
            score=85.0,
            status="saved",
        )

    slate_ids = [
        sibling_shortlisted_cid,
        discover_saved_cid,
        shortlist_saved_cid,
        shortlist_imported_cid,
        retracted_import_cid,
        rejected_then_read_cid,
    ]
    slate_rows = [
        dict(row("SELECT * FROM candidates WHERE id=?", (cid,)))
        for cid in slate_ids
    ]
    shared_run_id = create_recommendation_run(
        slate_rows,
        session_id="session-shared-slate",
    )
    assert shared_run_id is not None
    record_events(
        [
            {
                "event_key": f"vis-shared-{cid}",
                "run_id": shared_run_id,
                "candidate_id": cid,
                "event_type": "visible",
                "occurred_at": "2026-03-01T10:00:00+00:00",
            }
            for cid in slate_ids
        ]
    )

    # 1. Sibling book on the shared run is shortlisted (0.8 explicit_feedback outcome).
    sib_fb = client.post(
        f"/api/recommendations/{sibling_shortlisted_cid}/feedback",
        json={"action": "save", "run_id": shared_run_id},
    )
    assert sib_fb.status_code == 200

    # 2. discover_saved_cid (#426 + #400 + #481 coordination):
    # save (0.8) + librarr_imports (complete + pending/failed history) + 0.7 librarr_import outcome
    # -> mark read -> delete("discover"):
    # - Restores exact candidate state status='recommended', score=86.0, scrubbed explanation, score_batch_id=None
    # - Retracts explicit_feedback save and purges read outcome while preserving librarr_imports rows,
    #   the 0.7-confidence librarr_import row in recommendation_outcomes (#426), and point-in-time
    #   outcomes before the restore cutoff, while clearing active shortlist/import state at cutoff=None (#481)
    # - Records non-undoable restore feedback (previous_status='read'), excludes from Passed (#400),
    #   and leaves neutral latest observation in interaction_personalization.
    disc_fb = client.post(
        f"/api/recommendations/{discover_saved_cid}/feedback",
        json={"action": "save", "run_id": shared_run_id},
    )
    assert disc_fb.status_code == 200
    with transaction() as con:
        con.execute(
            "UPDATE recommendation_events SET occurred_at='2026-03-02T10:00:00+00:00' "
            "WHERE candidate_id=? AND event_type='save'",
            (discover_saved_cid,),
        )
        con.execute(
            "INSERT INTO librarr_imports(candidate_id,idempotency_key,status,remote_id) "
            "VALUES(?,'imp-disc-complete','complete','rem-disc-1'),"
            "(?,'imp-disc-failed','failed','')",
            (discover_saved_cid, discover_saved_cid),
        )
        con.execute(
            "UPDATE candidates SET status='imported' WHERE id=?",
            (discover_saved_cid,),
        )
        _record_librarr_import_in_connection(con, discover_saved_cid, run_id=shared_run_id)
        con.execute(
            "UPDATE recommendation_events SET occurred_at='2026-03-03T10:00:00+00:00' "
            "WHERE candidate_id=? AND event_type='librarr_import'",
            (discover_saved_cid,),
        )
    disc_read_id = int(
        client.post(
            f"/api/recommendations/{discover_saved_cid}/read",
            json={"rating": 5},
        ).json()["read_id"]
    )
    del_disc = client.delete(f"/api/reading-history/{disc_read_id}")
    assert del_disc.status_code == 200
    assert del_disc.json()["restored_candidates"] == [
        {"id": discover_saved_cid, "status": "recommended"}
    ]

    disc_cand_after = row(
        "SELECT status,score,explanation,score_batch_id FROM candidates WHERE id=?",
        (discover_saved_cid,),
    )
    assert disc_cand_after["status"] == "recommended"
    assert disc_cand_after["score"] == 86.0
    assert json.loads(disc_cand_after["explanation"]) == [
        "Matches your space opera history",
        "From Default",
    ]
    assert disc_cand_after["score_batch_id"] is None

    # librarr_imports rows remain intact, while explicit_feedback, librarr_import, & read outcomes are cleared on restore.
    assert (
        row(
            "SELECT COUNT(*) count FROM librarr_imports WHERE candidate_id=?",
            (discover_saved_cid,),
        )["count"]
        == 2
    )
    disc_outcomes = rows(
        "SELECT ro.label,ro.label_kind,ro.confidence FROM recommendation_outcomes ro "
        "JOIN recommendation_impressions ri ON ri.id=ro.impression_id "
        "WHERE ri.candidate_id=?",
        (discover_saved_cid,),
    )
    assert disc_outcomes == []

    disc_latest_fb = row(
        "SELECT id,action,previous_status FROM feedback WHERE candidate_id=? ORDER BY id DESC LIMIT 1",
        (discover_saved_cid,),
    )
    assert disc_latest_fb["action"] == "restore"
    assert disc_latest_fb["previous_status"] == "read"
    assert (
        client.post(
            f"/api/recommendations/{discover_saved_cid}/undo",
            json={"decision_id": int(disc_latest_fb["id"])},
        ).status_code
        == 404
    )
    decisions_ids = {
        item["id"] for item in client.get("/api/recommendations?status=decisions").json()
    }
    assert discover_saved_cid not in decisions_ids

    active_obs_ids = {
        obs["candidate_id"]
        for obs in _latest_observations(
            load_interaction_events(),
            now=datetime.now(UTC),
        )
    }
    assert discover_saved_cid not in active_obs_ids
    assert sibling_shortlisted_cid in active_obs_ids

    # 2b. Dormant Discover restoration (paused source) resets candidate to exact status='new', score=0, explanation='[]', score_batch_id=None.
    dormant_read_id = int(
        client.post(
            f"/api/recommendations/{discover_dormant_cid}/read",
            json={"rating": 4},
        ).json()["read_id"]
    )
    del_dormant = client.delete(f"/api/reading-history/{dormant_read_id}")
    assert del_dormant.status_code == 200
    assert del_dormant.json()["restored_candidates"] == [
        {"id": discover_dormant_cid, "status": "new"}
    ]
    dormant_after = row(
        "SELECT status,score,explanation,score_batch_id FROM candidates WHERE id=?",
        (discover_dormant_cid,),
    )
    assert dormant_after["status"] == "new"
    assert dormant_after["score"] == 0
    assert dormant_after["explanation"] == "[]"
    assert dormant_after["score_batch_id"] is None

    # Shared run, impressions, and sibling 0.8 explicit_feedback outcome remain intact!
    assert row("SELECT COUNT(*) count FROM recommendation_runs WHERE id=?", (shared_run_id,))["count"] == 1
    assert (
        row(
            "SELECT COUNT(*) count FROM recommendation_impressions WHERE run_id=? AND candidate_id=?",
            (shared_run_id, sibling_shortlisted_cid),
        )["count"]
        == 1
    )
    sib_outcome = row(
        "SELECT ro.label,ro.label_kind,ro.confidence FROM recommendation_outcomes ro "
        "JOIN recommendation_impressions ri ON ri.id=ro.impression_id "
        "WHERE ri.run_id=? AND ri.candidate_id=?",
        (shared_run_id, sibling_shortlisted_cid),
    )
    assert sib_outcome is not None
    assert sib_outcome["label"] == 1.0
    assert sib_outcome["label_kind"] == "explicit_feedback"
    assert sib_outcome["confidence"] == 0.8

    # 3. shortlist_saved_cid: shortlisted on Discover (0.8 confidence) -> read -> delete("shortlist")
    # preserves 0.8 confidence outcome without duplicating a 0.5 row and blocks undo.
    save_fb = client.post(
        f"/api/recommendations/{shortlist_saved_cid}/feedback",
        json={"action": "save", "run_id": shared_run_id},
    )
    assert save_fb.status_code == 200
    pre_read_decision_id = int(save_fb.json()["decision_id"])
    shortlist_saved_read_id = int(
        client.post(
            f"/api/recommendations/{shortlist_saved_cid}/read",
            json={"rating": 4},
        ).json()["read_id"]
    )
    del_shortlist_saved = client.request(
        "DELETE",
        f"/api/reading-history/{shortlist_saved_read_id}",
        json={"target_status": "shortlist"},
    )
    assert del_shortlist_saved.status_code == 200
    assert del_shortlist_saved.json()["restored_candidates"] == [
        {"id": shortlist_saved_cid, "status": "saved"}
    ]
    saved_cand_after = row(
        "SELECT status,score,explanation,score_batch_id FROM candidates WHERE id=?",
        (shortlist_saved_cid,),
    )
    assert saved_cand_after["status"] == "saved"
    assert saved_cand_after["score"] == 88.0
    assert json.loads(saved_cand_after["explanation"]) == ["Strong prose match"]
    assert saved_cand_after["score_batch_id"] is None
    saved_outcomes = rows(
        "SELECT ro.label,ro.label_kind,ro.confidence FROM recommendation_outcomes ro "
        "JOIN recommendation_impressions ri ON ri.id=ro.impression_id "
        "WHERE ri.candidate_id=?",
        (shortlist_saved_cid,),
    )
    assert len(saved_outcomes) == 1
    assert saved_outcomes[0]["label"] == 1.0
    assert saved_outcomes[0]["label_kind"] == "explicit_feedback"
    assert saved_outcomes[0]["confidence"] == 0.8
    assert (
        client.post(
            f"/api/recommendations/{shortlist_saved_cid}/undo",
            json={"decision_id": pre_read_decision_id},
        ).status_code
        == 409
    )

    # 4. shortlist_imported_cid (#397): imported (0.7 librarr_import outcome) -> read -> delete("shortlist")
    # restores status='imported', score=90.0, explanation, score_batch_id=None and preserves 0.7 librarr_import
    # outcome without creating a synthetic explicit_feedback save outcome!
    with transaction() as con:
        con.execute(
            "INSERT INTO librarr_imports(candidate_id,idempotency_key,status,remote_id) "
            "VALUES(?,'imp-keep-1','complete','rem-keep-1')",
            (shortlist_imported_cid,),
        )
        con.execute(
            "UPDATE candidates SET status='imported' WHERE id=?",
            (shortlist_imported_cid,),
        )
        _record_librarr_import_in_connection(
            con, shortlist_imported_cid, run_id=shared_run_id
        )
    shortlist_imported_read_id = int(
        client.post(
            f"/api/recommendations/{shortlist_imported_cid}/read",
            json={"rating": 5},
        ).json()["read_id"]
    )
    del_shortlist_imp = client.request(
        "DELETE",
        f"/api/reading-history/{shortlist_imported_read_id}",
        json={"target_status": "shortlist"},
    )
    assert del_shortlist_imp.status_code == 200
    assert del_shortlist_imp.json()["restored_candidates"] == [
        {"id": shortlist_imported_cid, "status": "imported"}
    ]
    imp_cand_after = row(
        "SELECT status,score,explanation,score_batch_id FROM candidates WHERE id=?",
        (shortlist_imported_cid,),
    )
    assert imp_cand_after["status"] == "imported"
    assert imp_cand_after["score"] == 90.0
    assert json.loads(imp_cand_after["explanation"]) == ["Award shortlist match"]
    assert imp_cand_after["score_batch_id"] is None
    imp_outcomes = rows(
        "SELECT ro.label,ro.label_kind,ro.confidence FROM recommendation_outcomes ro "
        "JOIN recommendation_impressions ri ON ri.id=ro.impression_id "
        "WHERE ri.candidate_id=?",
        (shortlist_imported_cid,),
    )
    assert len(imp_outcomes) == 1
    assert imp_outcomes[0]["label"] == 1.0
    assert imp_outcomes[0]["label_kind"] == "librarr_import"
    assert imp_outcomes[0]["confidence"] == 0.7
    assert (
        row(
            "SELECT COUNT(*) count FROM recommendation_events WHERE event_key LIKE ?",
            (f"%{shortlist_imported_read_id:08d}%",),
        )["count"]
        == 0
    )

    # 4b. Undone shortlist restore (#397 / #400 undo-feedback:* compensation) before Mark Read
    # still restores status='imported' and preserves 0.7 librarr_import outcome on Move to Shortlist.
    assert (
        client.post(
            f"/api/recommendations/{shortlist_imported_cid}/feedback",
            json={"action": "restore"},
        ).status_code
        == 200
    )
    restore_fb = row(
        "SELECT id FROM feedback WHERE candidate_id=? ORDER BY id DESC LIMIT 1",
        (shortlist_imported_cid,),
    )
    assert (
        client.post(
            f"/api/recommendations/{shortlist_imported_cid}/undo",
            json={"decision_id": int(restore_fb["id"])},
        ).status_code
        == 200
    )
    undone_imp_read_id = int(
        client.post(
            f"/api/recommendations/{shortlist_imported_cid}/read",
            json={"rating": 4},
        ).json()["read_id"]
    )
    del_undone_imp = client.request(
        "DELETE",
        f"/api/reading-history/{undone_imp_read_id}",
        json={"target_status": "shortlist"},
    )
    assert del_undone_imp.status_code == 200
    assert del_undone_imp.json()["restored_candidates"] == [
        {"id": shortlist_imported_cid, "status": "imported"}
    ]
    assert row("SELECT status FROM candidates WHERE id=?", (shortlist_imported_cid,))["status"] == "imported"

    # 5. Candidate whose earlier Librarr import was followed by 'restore' and re-'save' before reading
    # moves to 'saved' (not stale 'imported') with the 0.8 save outcome (restore cleared the earlier librarr_import outcome).
    with transaction() as con:
        con.execute(
            "INSERT INTO librarr_imports(candidate_id,idempotency_key,status,remote_id) "
            "VALUES(?,'imp-restored-1','complete','rem-restored-1')",
            (retracted_import_cid,),
        )
        _record_librarr_import_in_connection(
            con, retracted_import_cid, run_id=shared_run_id
        )
    assert (
        client.post(
            f"/api/recommendations/{retracted_import_cid}/feedback",
            json={"action": "restore"},
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/recommendations/{retracted_import_cid}/feedback",
            json={"action": "save", "run_id": shared_run_id},
        ).status_code
        == 200
    )
    retracted_read_id = int(
        client.post(
            f"/api/recommendations/{retracted_import_cid}/read",
            json={"rating": 3},
        ).json()["read_id"]
    )
    del_retracted = client.request(
        "DELETE",
        f"/api/reading-history/{retracted_read_id}",
        json={"target_status": "shortlist"},
    )
    assert del_retracted.status_code == 200
    assert del_retracted.json()["restored_candidates"] == [
        {"id": retracted_import_cid, "status": "saved"}
    ]
    assert row("SELECT status FROM candidates WHERE id=?", (retracted_import_cid,))["status"] == "saved"
    retracted_outcomes = rows(
        "SELECT ro.label,ro.label_kind,ro.confidence FROM recommendation_outcomes ro "
        "JOIN recommendation_impressions ri ON ri.id=ro.impression_id "
        "WHERE ri.candidate_id=? ORDER BY ro.confidence DESC",
        (retracted_import_cid,),
    )
    assert [(o["label_kind"], o["confidence"]) for o in retracted_outcomes] == [
        ("explicit_feedback", 0.8),
    ]

    # 6. Candidate rejected (0.0 explicit_feedback) before reading has its negative outcome retracted
    # and replaced by a positive 1.0 (0.5 confidence) explicit_feedback save outcome on Move to Shortlist,
    # and does not appear in Passed (#400).
    assert (
        client.post(
            f"/api/recommendations/{rejected_then_read_cid}/feedback",
            json={"action": "reject", "run_id": shared_run_id},
        ).status_code
        == 200
    )
    rej_read_id = int(
        client.post(
            f"/api/recommendations/{rejected_then_read_cid}/read",
            json={"rating": 2},
        ).json()["read_id"]
    )
    del_rej = client.request(
        "DELETE",
        f"/api/reading-history/{rej_read_id}",
        json={"target_status": "shortlist"},
    )
    assert del_rej.status_code == 200
    assert del_rej.json()["restored_candidates"] == [
        {"id": rejected_then_read_cid, "status": "saved"}
    ]
    rej_outcomes_after = rows(
        "SELECT ro.label,ro.label_kind,ro.confidence FROM recommendation_outcomes ro "
        "JOIN recommendation_impressions ri ON ri.id=ro.impression_id "
        "WHERE ri.candidate_id=?",
        (rejected_then_read_cid,),
    )
    assert len(rej_outcomes_after) == 1
    assert rej_outcomes_after[0]["label"] == 1.0
    assert rej_outcomes_after[0]["label_kind"] == "explicit_feedback"
    assert rej_outcomes_after[0]["confidence"] == 0.5
    assert rejected_then_read_cid not in {
        item["id"] for item in client.get("/api/recommendations?status=decisions").json()
    }

    # 6b. #400/#426 undo-chain before quarter-star read:
    # save(shared_run_id, 0.8) -> restore -> undo -> quarter-star read(4.25) -> delete("shortlist")
    # preserves original shared_run_id and 0.8 explicit_feedback confidence without affecting sibling events.
    with transaction() as con:
        undo_chain_saved_cid = _insert_accepted_candidate(
            con,
            title="Undo Chain Saved Candidate",
            author="Author Nine",
            score=87.5,
            status="recommended",
        )
        unattributed_saved_cid = _insert_accepted_candidate(
            con,
            title="Unattributed Saved Candidate",
            author="Author Ten",
            score=81.0,
            status="recommended",
        )
        seeded_undo_saved_cid = _insert_accepted_candidate(
            con,
            title="Seeded Saved Restored Then Undone",
            author="Author Eleven",
            score=83.0,
            status="saved",
        )
        for extra_rank, extra_cid in enumerate(
            (undo_chain_saved_cid, unattributed_saved_cid, seeded_undo_saved_cid),
            start=10,
        ):
            con.execute(
                "INSERT INTO recommendation_impressions(run_id,candidate_id,rank,score,propensity,presented_at,visible_at) "
                "VALUES(?,?,?,?,0.5,'2026-02-01T10:00:00+00:00','2026-02-01T10:00:05+00:00')",
                (shared_run_id, extra_cid, extra_rank, 85.0),
            )

    assert (
        client.post(
            f"/api/recommendations/{undo_chain_saved_cid}/feedback",
            json={"action": "save", "run_id": shared_run_id},
        ).status_code
        == 200
    )
    undo_chain_restore = client.post(
        f"/api/recommendations/{undo_chain_saved_cid}/feedback",
        json={"action": "restore"},
    )
    assert undo_chain_restore.status_code == 200
    assert (
        client.post(
            f"/api/recommendations/{undo_chain_saved_cid}/undo",
            json={"decision_id": int(undo_chain_restore.json()["decision_id"])},
        ).status_code
        == 200
    )
    undo_chain_read_id = int(
        client.post(
            f"/api/recommendations/{undo_chain_saved_cid}/read",
            json={"rating": 4.25},
        ).json()["read_id"]
    )
    assert (
        client.request(
            "DELETE",
            f"/api/reading-history/{undo_chain_read_id}",
            json={"target_status": "shortlist"},
        ).status_code
        == 200
    )

    # Seeded saved candidate -> restore(shared_run_id) -> undo -> read -> delete("shortlist")
    # preserves shared_run_id and 0.8 confidence via undo-feedback:* compensation.
    seeded_restore = client.post(
        f"/api/recommendations/{seeded_undo_saved_cid}/feedback",
        json={"action": "restore", "run_id": shared_run_id},
    )
    assert seeded_restore.status_code == 200
    assert (
        client.post(
            f"/api/recommendations/{seeded_undo_saved_cid}/undo",
            json={"decision_id": int(seeded_restore.json()["decision_id"])},
        ).status_code
        == 200
    )
    seeded_read_id = int(
        client.post(
            f"/api/recommendations/{seeded_undo_saved_cid}/read",
            json={"rating": 3.75},
        ).json()["read_id"]
    )
    assert (
        client.request(
            "DELETE",
            f"/api/reading-history/{seeded_read_id}",
            json={"target_status": "shortlist"},
        ).status_code
        == 200
    )

    # Unattributed prior save (run_id=None -> 0.5 confidence) stays 0.5 on shared_run_id
    # even when a chronologically newer run exposes the candidate before deletion!
    assert (
        client.post(
            f"/api/recommendations/{unattributed_saved_cid}/feedback",
            json={"action": "save"},
        ).status_code
        == 200
    )
    with transaction() as con:
        newer_ts = datetime.now(UTC).isoformat()
        later_run_id = _insert_run_and_impression(
            con,
            shortlist_saved_cid,
            visible_at=newer_ts,
            score=88.0,
        )
        con.execute(
            "INSERT INTO recommendation_impressions"
            "(run_id,candidate_id,rank,score,propensity,presented_at,visible_at) "
            "VALUES(?,?,2,81.0,1.0,?,?)",
            (later_run_id, unattributed_saved_cid, newer_ts, newer_ts),
        )
    # Re-read and delete shortlist_saved_cid as well after later_run_id exists to prove
    # attributed 0.8 provenance also never shifts onto chronologically newer runs.
    shortlist_saved_read_2 = int(
        client.post(
            f"/api/recommendations/{shortlist_saved_cid}/read",
            json={"rating": 4.5},
        ).json()["read_id"]
    )
    assert (
        client.request(
            "DELETE",
            f"/api/reading-history/{shortlist_saved_read_2}",
            json={"target_status": "shortlist"},
        ).status_code
        == 200
    )
    unattr_read_id = int(
        client.post(
            f"/api/recommendations/{unattributed_saved_cid}/read",
            json={"rating": 2.75},
        ).json()["read_id"]
    )
    assert (
        client.request(
            "DELETE",
            f"/api/reading-history/{unattr_read_id}",
            json={"target_status": "shortlist"},
        ).status_code
        == 200
    )

    # Verify sibling events on shared_run_id were never altered or duplicated.
    sibling_events = rows(
        "SELECT event_key, run_id, event_type FROM recommendation_events "
        "WHERE candidate_id=? ORDER BY id",
        (sibling_shortlisted_cid,),
    )
    assert [(item["event_type"], item["run_id"]) for item in sibling_events] == [
        ("visible", shared_run_id),
        ("save", shared_run_id),
    ]

    shortlist_saved_events = rows(
        "SELECT run_id, event_type FROM recommendation_events "
        "WHERE candidate_id=? ORDER BY id",
        (shortlist_saved_cid,),
    )
    assert [(item["event_type"], item["run_id"]) for item in shortlist_saved_events] == [
        ("visible", shared_run_id),
        ("save", shared_run_id),
        ("save", shared_run_id),
        ("save", shared_run_id),
    ]

    # Verify evaluation.load_rows sees the exact reconciled primary outcome for every choice on shared_run_id,
    # and does NOT shift shortlist_saved_cid or unattributed_saved_cid onto later_run_id.
    from afterword_engine.database import profile_database_path
    from afterword_engine.evaluation import _censor_row, load_rows

    all_eval_rows = load_rows(profile_database_path())
    eval_by_cid = {
        int(item["candidate_id"]): item
        for item in all_eval_rows
        if item["run_id"] == shared_run_id
    }
    later_eval_by_cid = {
        int(item["candidate_id"]): item
        for item in all_eval_rows
        if item["run_id"] == later_run_id
    }
    assert later_eval_by_cid[shortlist_saved_cid]["label_kind"] is None
    assert later_eval_by_cid[unattributed_saved_cid]["label_kind"] is None
    assert (
        eval_by_cid[sibling_shortlisted_cid]["label_kind"],
        eval_by_cid[sibling_shortlisted_cid]["label"],
        eval_by_cid[sibling_shortlisted_cid]["confidence"],
    ) == ("explicit_feedback", 1.0, 0.8)
    assert (
        eval_by_cid[discover_saved_cid]["label_kind"],
        eval_by_cid[discover_saved_cid]["label"],
        eval_by_cid[discover_saved_cid]["confidence"],
    ) == (None, None, None)
    disc_before_restore = _censor_row(
        eval_by_cid[discover_saved_cid],
        datetime(2026, 3, 4, tzinfo=UTC),
    )
    assert {
        (item["label_kind"], item["label"], item["confidence"])
        for item in disc_before_restore["observed_outcomes"]
    } == {
        ("explicit_feedback", 1.0, 0.8),
        ("librarr_import", 1.0, 0.7),
    }
    assert (
        eval_by_cid[shortlist_saved_cid]["label_kind"],
        eval_by_cid[shortlist_saved_cid]["label"],
        eval_by_cid[shortlist_saved_cid]["confidence"],
    ) == ("explicit_feedback", 1.0, 0.8)
    censored_before = _censor_row(
        eval_by_cid[shortlist_saved_cid],
        datetime(2026, 1, 15, tzinfo=UTC),
    )
    assert censored_before["label_kind"] is None
    assert censored_before["confidence"] is None
    censored_after = _censor_row(
        eval_by_cid[shortlist_saved_cid],
        datetime.now(UTC) + timedelta(days=1),
    )
    assert (
        censored_after["label_kind"],
        censored_after["label"],
        censored_after["confidence"],
    ) == ("explicit_feedback", 1.0, 0.8)
    assert (
        eval_by_cid[shortlist_imported_cid]["label_kind"],
        eval_by_cid[shortlist_imported_cid]["label"],
        eval_by_cid[shortlist_imported_cid]["confidence"],
    ) == ("librarr_import", 1.0, 0.7)
    assert (
        eval_by_cid[retracted_import_cid]["label_kind"],
        eval_by_cid[retracted_import_cid]["label"],
        eval_by_cid[retracted_import_cid]["confidence"],
    ) == ("explicit_feedback", 1.0, 0.8)
    assert (
        eval_by_cid[rejected_then_read_cid]["label_kind"],
        eval_by_cid[rejected_then_read_cid]["label"],
        eval_by_cid[rejected_then_read_cid]["confidence"],
    ) == ("explicit_feedback", 1.0, 0.5)
    assert (
        eval_by_cid[undo_chain_saved_cid]["label_kind"],
        eval_by_cid[undo_chain_saved_cid]["label"],
        eval_by_cid[undo_chain_saved_cid]["confidence"],
    ) == ("explicit_feedback", 1.0, 0.8)
    assert (
        eval_by_cid[seeded_undo_saved_cid]["label_kind"],
        eval_by_cid[seeded_undo_saved_cid]["label"],
        eval_by_cid[seeded_undo_saved_cid]["confidence"],
    ) == ("explicit_feedback", 1.0, 0.8)
    assert (
        eval_by_cid[unattributed_saved_cid]["label_kind"],
        eval_by_cid[unattributed_saved_cid]["label"],
        eval_by_cid[unattributed_saved_cid]["confidence"],
    ) == ("explicit_feedback", 1.0, 0.5)

    # 7. CSV reads with no status='read' candidate promote non-eligible maybe_later catalog rows
    # (recording non-undoable previous_status='read' and removing from Passed) and surface already-shortlisted rows.
    with transaction() as con:
        csv_read_promote = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,source) "
                "VALUES('Deferred Disabled Source Book','Catalog Author Seven',4,'goodreads_csv')"
            ).lastrowid
        )
        csv_read_already_saved = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,source) "
                "VALUES('Already Shortlisted Catalog Book','Catalog Author Eight',4,'goodreads_csv')"
            ).lastrowid
        )
        fb_before_already = int(
            con.execute(
                "SELECT COUNT(*) count FROM feedback WHERE candidate_id=?",
                (csv_already_saved_cid,),
            ).fetchone()["count"]
        )

    res_promote = client.request(
        "DELETE",
        f"/api/reading-history/{csv_read_promote}",
        json={"target_status": "shortlist"},
    )
    assert res_promote.status_code == 200
    assert res_promote.json()["restored_candidates"] == [
        {"id": csv_maybe_later_cid, "status": "saved"}
    ]
    assert row("SELECT status,score,score_batch_id FROM candidates WHERE id=?", (csv_maybe_later_cid,))["status"] == "saved"
    promoted_fb = row(
        "SELECT id,action,previous_status FROM feedback WHERE candidate_id=? ORDER BY id DESC LIMIT 1",
        (csv_maybe_later_cid,),
    )
    assert promoted_fb["action"] == "save"
    assert promoted_fb["previous_status"] == "read"
    assert (
        client.post(
            f"/api/recommendations/{csv_maybe_later_cid}/undo",
            json={"decision_id": int(promoted_fb["id"])},
        ).status_code
        == 404
    )
    assert csv_maybe_later_cid not in {
        item["id"] for item in client.get("/api/recommendations?status=decisions").json()
    }

    res_already = client.request(
        "DELETE",
        f"/api/reading-history/{csv_read_already_saved}",
        json={"target_status": "shortlist"},
    )
    assert res_already.status_code == 200
    assert res_already.json()["restored_candidates"] == [
        {"id": csv_already_saved_cid, "status": "saved"}
    ]
    assert (
        row(
            "SELECT COUNT(*) count FROM feedback WHERE candidate_id=?",
            (csv_already_saved_cid,),
        )["count"]
        == fb_before_already
    )


def test_delete_reading_history_rolls_back_read_outcomes_evidence_and_candidates_on_failure(
    database, monkeypatch
):
    import afterword_engine.main as engine_main
    from afterword_engine.ingestion import read_metadata_identity_hash
    from afterword_engine.learning import create_recommendation_run, record_events

    headers = authenticated_headers()
    client = TestClient(app, headers=headers)

    with transaction() as con:
        con.execute("UPDATE settings SET value='local' WHERE key='embedding_backend'")
        con.execute("UPDATE settings SET value='hashing-768' WHERE key='embedding_model'")
        rollback_cid = _insert_accepted_candidate(
            con,
            title="Atomic Rollback Verification Book",
            author="Transactional Author",
            score=91.5,
            status="recommended",
            explanation=["Matches your recent favorites"],
        )
        _insert_accepted_candidate(
            con,
            title="Scorable Companion Candidate",
            author="Companion Author",
            score=80.0,
            status="recommended",
        )

    cand_row = dict(row("SELECT * FROM candidates WHERE id=?", (rollback_cid,)))
    run_id = create_recommendation_run(
        [cand_row], session_id="session-rollback"
    )
    assert run_id is not None
    record_events(
        [
            {
                "event_key": f"vis-rollback-{rollback_cid}",
                "run_id": run_id,
                "candidate_id": rollback_cid,
                "event_type": "visible",
            }
        ]
    )
    assert (
        client.post(
            f"/api/recommendations/{rollback_cid}/feedback",
            json={"action": "save", "run_id": run_id},
        ).status_code
        == 200
    )
    with transaction() as con:
        con.execute(
            "INSERT INTO librarr_imports(candidate_id,idempotency_key,status,remote_id) "
            "VALUES(?,'imp-rollback-1','complete','rem-rollback-1')",
            (rollback_cid,),
        )
    read_id = int(
        client.post(
            f"/api/recommendations/{rollback_cid}/read",
            json={"rating": 5},
        ).json()["read_id"]
    )
    asyncio.run(score_all(backend="local", model="hashing-768"))

    with transaction() as con:
        rdict = dict(con.execute("SELECT * FROM reads WHERE id=?", (read_id,)).fetchone())
        con.execute(
            "INSERT OR REPLACE INTO read_metadata"
            "(read_id,verified_work_id,identity_provider,identity_provider_id,identity_hash,description) "
            "VALUES(?,'/works/OL88888W','openlibrary','/works/OL88888W',?,'Summary')",
            (read_id, read_metadata_identity_hash(rdict)),
        )
        con.execute(
            "INSERT OR REPLACE INTO metadata_field_provenance"
            "(entity_type,entity_id,field,provider,provider_id,confidence) "
            "VALUES('read',?,'description','openlibrary','/works/OL88888W',0.9)",
            (read_id,),
        )
        con.execute("DELETE FROM jobs")

    def snapshot_db():
        return {
            "reads": rows("SELECT * FROM reads ORDER BY id"),
            "read_metadata": rows("SELECT * FROM read_metadata ORDER BY read_id"),
            "provenance": rows(
                "SELECT * FROM metadata_field_provenance WHERE entity_type='read' ORDER BY entity_id,field"
            ),
            "embeddings": rows(
                "SELECT entity_id,dimensions,content_hash FROM embeddings WHERE entity_type='read' ORDER BY entity_id"
            ),
            "scoring_batches": rows("SELECT id FROM scoring_batches ORDER BY id"),
            "scoring_batch_reads": rows(
                "SELECT batch_id,read_id FROM scoring_batch_reads ORDER BY batch_id,read_id"
            ),
            "runs": rows("SELECT id FROM recommendation_runs ORDER BY id"),
            "run_evidence": rows("SELECT run_id FROM recommendation_run_evidence ORDER BY run_id"),
            "outcomes": rows(
                "SELECT id,impression_id,event_id,read_id,label,label_kind,confidence FROM recommendation_outcomes ORDER BY id"
            ),
            "events": rows(
                "SELECT id,event_key,run_id,candidate_id,event_type,value FROM recommendation_events ORDER BY id"
            ),
            "evidence_outcomes": rows(
                "SELECT id,event_key,event_revision,label,label_kind,confidence FROM recommendation_evidence_outcomes ORDER BY id"
            ),
            "evidence_events": rows(
                "SELECT id,event_key,revision,event_type FROM recommendation_evidence_events ORDER BY id"
            ),
            "feedback": rows(
                "SELECT id,candidate_id,action,previous_status,undone_at FROM feedback ORDER BY id"
            ),
            "librarr_imports": rows(
                "SELECT id,candidate_id,idempotency_key,status,remote_id FROM librarr_imports ORDER BY id"
            ),
            "candidates": rows(
                "SELECT id,status,score,explanation,score_batch_id FROM candidates WHERE id=?",
                (rollback_cid,),
            ),
            "jobs": rows("SELECT id,kind,status FROM jobs ORDER BY id"),
        }

    before = snapshot_db()
    assert len(before["reads"]) == 1
    assert len(before["scoring_batch_reads"]) >= 1
    assert len(before["outcomes"]) == 2  # explicit_feedback save + rated_read_positive

    def fail_late_in_transaction(*args, **kwargs):
        raise RuntimeError("simulated late failure after read and evidence deletion")

    monkeypatch.setattr(engine_main, "record_event_in_connection", fail_late_in_transaction)
    err_client = TestClient(app, headers=headers, raise_server_exceptions=False)

    for choice in ("discover", "shortlist"):
        failed = err_client.request(
            "DELETE",
            f"/api/reading-history/{read_id}",
            json={"target_status": choice},
        )
        assert failed.status_code == 500
        assert snapshot_db() == before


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
    from afterword_engine.event_reversals import parse_event_datetime
    from afterword_engine.impression_fatigue import load_unacted_visible_impression_counts
    from afterword_engine.ingestion import import_csv, import_goodreads_csv
    from afterword_engine.interaction_personalization import load_interaction_events
    from afterword_engine.learning import record_event_in_connection
    from afterword_engine.llm_reranker import (
        _event_chronological_key,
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
        assert all(parse_event_datetime(ev.get("occurred_at")) is not None for ev in partial_events)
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


def test_decision_archive_attribution_and_restoration_guardrails_across_single_and_bulk_actions(database):
    headers = authenticated_headers()
    with transaction() as con:
        disabled_primary_id = int(
            con.execute(
                "INSERT INTO sources(name,url,kind,enabled,is_default,weight,filters) "
                "VALUES(?,?,?,?,0,?,?)",
                (
                    "Paused Primary Feed",
                    "https://93.184.216.34/paused-primary.xml",
                    "rss",
                    0,
                    1.0,
                    json.dumps({"include_genres": [], "exclude_genres": []}),
                ),
            ).lastrowid
        )
        filtered_active_id = int(
            con.execute(
                "INSERT INTO sources(name,url,kind,enabled,is_default,weight,filters) "
                "VALUES(?,?,?,?,0,?,?)",
                (
                    "Filtered Sci-Fi Feed",
                    "https://93.184.216.34/filtered-scifi.xml",
                    "rss",
                    1,
                    1.2,
                    json.dumps(
                        {
                            "include_genres": ["Science Fiction"],
                            "exclude_genres": ["Horror"],
                        }
                    ),
                ),
            ).lastrowid
        )
        eligible_secondary_id = int(
            con.execute(
                "INSERT INTO sources(name,url,kind,enabled,is_default,weight,filters) "
                "VALUES(?,?,?,?,0,?,?)",
                (
                    "Eligible Speculative Feed",
                    "https://93.184.216.34/eligible-speculative.xml",
                    "rss",
                    1,
                    1.1,
                    json.dumps(
                        {
                            "include_genres": ["Speculative"],
                            "exclude_genres": [],
                        }
                    ),
                ),
            ).lastrowid
        )

        unaudited_passed_id = _insert_accepted_candidate(
            con,
            title="Unaudited Passed Book",
            source_id=eligible_secondary_id,
        )
        con.execute(
            "UPDATE candidates SET genres=? WHERE id=?",
            (json.dumps(["Speculative Fiction"]), unaudited_passed_id),
        )

        filtered_single_id = _insert_accepted_candidate(
            con,
            title="Filtered Single Source Book",
            source_id=filtered_active_id,
        )
        con.execute(
            "UPDATE candidates SET genres=? WHERE id=?",
            (json.dumps(["Science Fiction", "Cosmic Horror"]), filtered_single_id),
        )

        shared_restorable_id = _insert_accepted_candidate(
            con,
            title="Shared Secondary Eligible Book",
            source_id=disabled_primary_id,
            explanation=["From Paused Primary Feed", "Matches your high ratings"],
        )
        con.execute(
            "UPDATE candidates SET genres=? WHERE id=?",
            (json.dumps(["Speculative Fiction"]), shared_restorable_id),
        )
        con.executemany(
            "INSERT OR IGNORE INTO candidate_sources(candidate_id,source_id,source_url) VALUES(?,?,?)",
            [
                (
                    shared_restorable_id,
                    disabled_primary_id,
                    "https://93.184.216.34/paused-primary/shared-1",
                ),
                (
                    shared_restorable_id,
                    eligible_secondary_id,
                    "https://93.184.216.34/eligible-speculative/shared-1",
                ),
            ],
        )

        shared_filtered_id = _insert_accepted_candidate(
            con,
            title="Shared Secondary Filtered Book",
            source_id=disabled_primary_id,
            explanation=["From Paused Primary Feed"],
        )
        con.execute(
            "UPDATE candidates SET genres=? WHERE id=?",
            (json.dumps(["Historical Romance"]), shared_filtered_id),
        )
        con.executemany(
            "INSERT OR IGNORE INTO candidate_sources(candidate_id,source_id,source_url) VALUES(?,?,?)",
            [
                (
                    shared_filtered_id,
                    disabled_primary_id,
                    "https://93.184.216.34/paused-primary/shared-2",
                ),
                (
                    shared_filtered_id,
                    filtered_active_id,
                    "https://93.184.216.34/filtered-scifi/shared-2",
                ),
            ],
        )

    client = TestClient(app, headers=headers)
    assert (
        client.post(
            f"/api/recommendations/{unaudited_passed_id}/feedback",
            json={"action": "reject"},
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/recommendations/{filtered_single_id}/feedback",
            json={"action": "maybe_later", "defer_until": "2199-01-01"},
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/recommendations/{shared_restorable_id}/feedback",
            json={"action": "reject"},
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/recommendations/{shared_filtered_id}/feedback",
            json={"action": "maybe_later", "defer_until": "2199-01-01"},
        ).status_code
        == 200
    )

    # Remove candidate_quality row so LEFT JOIN produces NULL quality_status.
    with transaction() as con:
        con.execute(
            "DELETE FROM candidate_quality WHERE candidate_id=?",
            (unaudited_passed_id,),
        )

    overview_decisions = {
        item["id"]: item for item in client.get("/api/overview").json()["decisions"]
    }
    scoped_decisions = {
        item["id"]: item
        for item in client.get("/api/overview?view=decisions&filter=all").json()[
            "decisions"
        ]
    }
    list_decisions = {
        item["id"]: item
        for item in client.get(
            "/api/recommendations?status=decisions&limit=24&offset=0"
        ).json()
    }
    rejected_list = {
        item["id"]: item
        for item in client.get(
            "/api/recommendations?status=rejected&limit=24&offset=0"
        ).json()
    }
    maybe_later_list = {
        item["id"]: item
        for item in client.get(
            "/api/recommendations?status=maybe_later&limit=24&offset=0"
        ).json()
    }

    for payload_map in (overview_decisions, scoped_decisions, list_decisions):
        assert {
            unaudited_passed_id,
            filtered_single_id,
            shared_restorable_id,
            shared_filtered_id,
        }.issubset(payload_map)

        # Null quality_status coalesces to "pending" instead of None.
        assert payload_map[unaudited_passed_id]["quality_status"] == "pending"
        assert payload_map[unaudited_passed_id]["source_id"] == eligible_secondary_id
        assert payload_map[unaudited_passed_id]["source_enabled"] is True
        assert payload_map[unaudited_passed_id]["source_filter_eligible"] is True

        # Filtered single-source book remains visible in archive with its enabled source.
        assert payload_map[filtered_single_id]["source_id"] == filtered_active_id
        assert payload_map[filtered_single_id]["source_enabled"] is True
        assert payload_map[filtered_single_id]["source_filter_eligible"] is False
        assert payload_map[filtered_single_id]["quality_status"] == "accepted"

        # Shared book with eligible secondary source attributes to that active source.
        assert payload_map[shared_restorable_id]["source_id"] == eligible_secondary_id
        assert (
            payload_map[shared_restorable_id]["source_name"]
            == "Eligible Speculative Feed"
        )
        assert payload_map[shared_restorable_id]["source_enabled"] is True
        assert payload_map[shared_restorable_id]["source_filter_eligible"] is True
        assert (
            "From Eligible Speculative Feed"
            in payload_map[shared_restorable_id]["explanation"]
        )

        # Shared book blocked by filters still attributes to the enabled candidate_sources row.
        assert payload_map[shared_filtered_id]["source_id"] == filtered_active_id
        assert (
            payload_map[shared_filtered_id]["source_name"] == "Filtered Sci-Fi Feed"
        )
        assert payload_map[shared_filtered_id]["source_enabled"] is True
        assert payload_map[shared_filtered_id]["source_filter_eligible"] is False
        assert (
            "From Filtered Sci-Fi Feed"
            in payload_map[shared_filtered_id]["explanation"]
        )

    assert rejected_list[unaudited_passed_id]["quality_status"] == "pending"
    assert rejected_list[shared_restorable_id]["source_id"] == eligible_secondary_id
    assert maybe_later_list[filtered_single_id]["source_id"] == filtered_active_id
    assert maybe_later_list[shared_filtered_id]["source_id"] == filtered_active_id
    assert maybe_later_list[shared_filtered_id]["source_enabled"] is True

    # Single and bulk restore reject unaudited and genre-filtered archive rows with HTTP 409.
    unaudited_restore = client.post(
        f"/api/recommendations/{unaudited_passed_id}/feedback",
        json={"action": "restore"},
    )
    assert unaudited_restore.status_code == 409
    assert "catalog quality checks" in unaudited_restore.json()["detail"]

    filtered_restore = client.post(
        f"/api/recommendations/{filtered_single_id}/feedback",
        json={"action": "restore"},
    )
    assert filtered_restore.status_code == 409
    assert (
        "Filtered Sci-Fi Feed filters exclude its genres"
        in filtered_restore.json()["detail"]
    )

    shared_filtered_restore = client.post(
        f"/api/recommendations/{shared_filtered_id}/feedback",
        json={"action": "restore"},
    )
    assert shared_filtered_restore.status_code == 409
    assert (
        "Filtered Sci-Fi Feed filters exclude its genres"
        in shared_filtered_restore.json()["detail"]
    )

    for blocked_id in (unaudited_passed_id, filtered_single_id, shared_filtered_id):
        bulk_blocked = client.post(
            "/api/recommendations/bulk-feedback",
            json={"action": "restore", "ids": [shared_restorable_id, blocked_id]},
        )
        assert bulk_blocked.status_code == 409
        assert (
            row("SELECT status FROM candidates WHERE id=?", (shared_restorable_id,))[
                "status"
            ]
            == "rejected"
        )

    # Shared book with secondary eligible source restores cleanly via bulk_feedback and single feedback.
    bulk_restored = client.post(
        "/api/recommendations/bulk-feedback",
        json={"action": "restore", "ids": [shared_restorable_id]},
    )
    assert bulk_restored.status_code == 200
    assert bulk_restored.json()["status"] == "recommended"
    assert (
        row("SELECT status FROM candidates WHERE id=?", (shared_restorable_id,))[
            "status"
        ]
        == "recommended"
    )
    undo_shared_restore = client.post(
        f"/api/recommendations/{shared_restorable_id}/undo",
        json={"decision_id": bulk_restored.json()["decisions"][0]["decision_id"]},
    )
    assert undo_shared_restore.status_code == 200
    assert undo_shared_restore.json()["status"] == "rejected"
    assert (
        client.post(
            f"/api/recommendations/{shared_restorable_id}/feedback",
            json={"action": "restore"},
        ).status_code
        == 200
    )

    # Passed and deferred books remain directly actionable via save, bulk save, and read in one step.
    direct_save = client.post(
        f"/api/recommendations/{unaudited_passed_id}/feedback",
        json={"action": "save"},
    )
    assert direct_save.status_code == 200
    assert direct_save.json()["status"] == "saved"

    bulk_save = client.post(
        "/api/recommendations/bulk-feedback",
        json={"action": "save", "ids": [shared_filtered_id]},
    )
    assert bulk_save.status_code == 200
    assert bulk_save.json()["status"] == "saved"

    direct_read = client.post(
        f"/api/recommendations/{filtered_single_id}/read",
        json={"rating": 4, "read_at": "2026-06-01"},
    )
    assert direct_read.status_code == 200
    assert direct_read.json()["status"] == "read"


def test_unicode_casefold_source_filter_eligibility_and_live_source_mutation_patches(
    database,
):
    headers = authenticated_headers()
    with transaction() as con:
        german_source_id = int(
            con.execute(
                "INSERT INTO sources(name,url,kind,enabled,is_default,lifecycle,weight,filters) "
                "VALUES(?,?,?,?,0,'permanent',?,?)",
                (
                    "Berliner Literatur",
                    "https://93.184.216.34/berliner-literatur.xml",
                    "web",
                    1,
                    1.2,
                    json.dumps(
                        {
                            "include_genres": ["Strasse"],
                            "exclude_genres": [],
                        }
                    ),
                ),
            ).lastrowid
        )
        backup_source_id = int(
            con.execute(
                "INSERT INTO sources(name,url,kind,enabled,is_default,lifecycle,weight,filters) "
                "VALUES(?,?,?,?,0,'permanent',?,?)",
                (
                    "Zweite Quelle",
                    "https://93.184.216.34/zweite-quelle.xml",
                    "web",
                    0,
                    1.0,
                    json.dumps(
                        {
                            "include_genres": ["Roman"],
                            "exclude_genres": [],
                        }
                    ),
                ),
            ).lastrowid
        )

        strasse_book_id = _insert_accepted_candidate(
            con,
            title="Schatten der Straße",
            source_id=german_source_id,
            explanation=["From Berliner Literatur"],
        )
        con.execute(
            "UPDATE candidates SET genres=? WHERE id=?",
            (json.dumps(["Historische Straße", "Roman"]), strasse_book_id),
        )
        con.executemany(
            "INSERT OR IGNORE INTO candidate_sources(candidate_id,source_id,source_url) VALUES(?,?,?)",
            [
                (
                    strasse_book_id,
                    german_source_id,
                    "https://93.184.216.34/berliner-literatur/strasse-1",
                ),
                (
                    strasse_book_id,
                    backup_source_id,
                    "https://93.184.216.34/zweite-quelle/strasse-1",
                ),
            ],
        )

        untagged_book_id = _insert_accepted_candidate(
            con,
            title="Ohne Schlagwort",
            source_id=german_source_id,
        )
        con.execute(
            "UPDATE candidates SET genres='[]' WHERE id=?",
            (untagged_book_id,),
        )

    client = TestClient(app, headers=headers)
    assert (
        client.post(
            f"/api/recommendations/{strasse_book_id}/feedback",
            json={"action": "reject"},
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/recommendations/{untagged_book_id}/feedback",
            json={"action": "maybe_later", "defer_until": "2199-01-01"},
        ).status_code
        == 200
    )

    # Initial load: Python NFKC + casefold matches "Strasse" against "Historische Straße".
    overview_items = {
        item["id"]: item for item in client.get("/api/overview").json()["decisions"]
    }
    scoped_items = {
        item["id"]: item
        for item in client.get("/api/overview?view=decisions&filter=all").json()[
            "decisions"
        ]
    }
    paged_items = {
        item["id"]: item
        for item in client.get(
            "/api/recommendations?status=decisions&limit=24&offset=0"
        ).json()
    }
    for mapping in (overview_items, scoped_items, paged_items):
        assert mapping[strasse_book_id]["source_filter_eligible"] is True
        assert mapping[strasse_book_id]["source_enabled"] is True
        assert mapping[untagged_book_id]["source_filter_eligible"] is False

    # Restore succeeds for "Straße" book, then pass it again to test live source mutations.
    assert (
        client.post(
            f"/api/recommendations/{strasse_book_id}/feedback",
            json={"action": "restore"},
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/recommendations/{strasse_book_id}/feedback",
            json={"action": "reject"},
        ).status_code
        == 200
    )

    runs_before = row("SELECT COUNT(*) count FROM recommendation_runs")["count"]

    # Live edit #1: exclude "STRASSE" -> casefold blocks "Historische Straße" in candidate_eligibility.
    block_resp = client.put(
        f"/api/sources/{german_source_id}",
        json={
            "filters": {
                "include_genres": ["Strasse"],
                "exclude_genres": ["STRASSE"],
            }
        },
    )
    assert block_resp.status_code == 200
    blocked_patches = {
        item["id"]: item for item in block_resp.json()["candidate_eligibility"]
    }
    assert blocked_patches[strasse_book_id]["source_filter_eligible"] is False
    assert blocked_patches[strasse_book_id]["source_id"] == german_source_id
    assert blocked_patches[strasse_book_id]["source_enabled"] is True
    assert blocked_patches[untagged_book_id]["source_filter_eligible"] is False
    assert (
        client.post(
            f"/api/recommendations/{strasse_book_id}/feedback",
            json={"action": "restore"},
        ).status_code
        == 409
    )

    # Live toggle: enabling backup_source_id ("Roman" include filter) makes shared strasse_book_id eligible via Zweite Quelle!
    toggle_resp = client.put(f"/api/sources/{backup_source_id}/toggle")
    assert toggle_resp.status_code == 200
    assert toggle_resp.json()["enabled"] == 1
    toggle_patches = {
        item["id"]: item for item in toggle_resp.json()["candidate_eligibility"]
    }
    assert toggle_patches[strasse_book_id]["source_filter_eligible"] is True
    assert toggle_patches[strasse_book_id]["source_id"] == backup_source_id
    assert toggle_patches[strasse_book_id]["source_name"] == "Zweite Quelle"
    assert toggle_patches[strasse_book_id]["source_enabled"] is True
    assert "From Zweite Quelle" in toggle_patches[strasse_book_id]["explanation"]

    # Disable backup_source_id again and clear filters on german_source_id -> both strasse_book_id and untagged_book_id become eligible.
    assert client.put(f"/api/sources/{backup_source_id}/toggle").status_code == 200
    clear_resp = client.put(
        f"/api/sources/{german_source_id}",
        json={"filters": {"include_genres": [], "exclude_genres": []}},
    )
    assert clear_resp.status_code == 200
    cleared_patches = {
        item["id"]: item for item in clear_resp.json()["candidate_eligibility"]
    }
    assert cleared_patches[strasse_book_id]["source_filter_eligible"] is True
    assert cleared_patches[strasse_book_id]["source_id"] == german_source_id
    assert cleared_patches[untagged_book_id]["source_filter_eligible"] is True
    assert row("SELECT COUNT(*) count FROM recommendation_runs")["count"] == runs_before
    assert (
        client.post(
            f"/api/recommendations/{strasse_book_id}/feedback",
            json={"action": "restore"},
        ).status_code
        == 200
    )


def test_delete_csv_imported_read_reconciles_hidden_editions_and_blocks_rejected_box_sets(
    database,
):
    from afterword_engine.ingestion import import_csv

    client = TestClient(app, headers=authenticated_headers())

    with transaction() as con:
        con.execute("DELETE FROM reads")
        con.execute("DELETE FROM candidates")
        alt_source_id = int(
            con.execute(
                "INSERT INTO sources(name,kind,url,enabled,weight,is_default) "
                "VALUES('Second Feed','rss','https://example.invalid/feed2.xml',1,0.5,0)"
            ).lastrowid
        )
        def _upsert_quality(
            cid: int,
            *,
            q_status: str = "accepted",
            q_score: float = 0.88,
            flags: list[str] | None = None,
            ol_work_id: str = "",
        ) -> None:
            con.execute(
                "INSERT INTO candidate_quality("
                "candidate_id, quality_status, quality_score, metadata_confidence, flags_json, openlibrary_work_id"
                ") VALUES(?, ?, ?, 0.8, ?, ?) "
                "ON CONFLICT(candidate_id) DO UPDATE SET "
                "quality_status=excluded.quality_status, "
                "quality_score=excluded.quality_score, "
                "flags_json=excluded.flags_json, "
                "openlibrary_work_id=excluded.openlibrary_work_id",
                (
                    cid,
                    q_status,
                    q_score,
                    json.dumps(flags or [], separators=(",", ":")),
                    ol_work_id,
                ),
            )

        # Book A: clean hidden edition + lower-score sibling edition + rejected box-set twin (discover target)
        discover_clean_cid = _insert_accepted_candidate(
            con,
            title="The Left Hand of Darkness",
            author="Ursula K. Le Guin",
            score=89.0,
            status="recommended",
        )
        discover_dup_cid = _insert_accepted_candidate(
            con,
            title="The Left Hand of Darkness: A Novel",
            author="Ursula K. Le Guin",
            score=74.0,
            status="recommended",
            source_id=alt_source_id,
        )
        discover_box_set_cid = _insert_accepted_candidate(
            con,
            title="The Left Hand of Darkness: Box Set",
            author="Ursula K. Le Guin",
            score=0.0,
            status="rejected",
            quality_status="rejected",
            source_id=alt_source_id,
        )
        _upsert_quality(discover_clean_cid, ol_work_id="/works/OL59863W")
        _upsert_quality(discover_dup_cid, ol_work_id="/works/OL59863W")
        _upsert_quality(
            discover_box_set_cid,
            q_status="rejected",
            q_score=0.0,
            flags=["box_set"],
            ol_work_id="/works/OL59863W",
        )

        # Book B: clean hidden edition + lower-score sibling edition + rejected box-set twin (shortlist target)
        shortlist_clean_cid = _insert_accepted_candidate(
            con,
            title="Hyperion",
            author="Dan Simmons",
            score=91.0,
            status="recommended",
        )
        shortlist_dup_cid = _insert_accepted_candidate(
            con,
            title="Hyperion: A Novel",
            author="Dan Simmons",
            score=76.0,
            status="recommended",
            source_id=alt_source_id,
        )
        shortlist_box_set_cid = _insert_accepted_candidate(
            con,
            title="Hyperion: Box Set",
            author="Dan Simmons",
            score=0.0,
            status="rejected",
            quality_status="rejected",
            source_id=alt_source_id,
        )
        _upsert_quality(shortlist_clean_cid, ol_work_id="/works/OL1963268W")
        _upsert_quality(shortlist_dup_cid, ol_work_id="/works/OL1963268W")
        _upsert_quality(
            shortlist_box_set_cid,
            q_status="rejected",
            q_score=0.0,
            flags=["box_set"],
            ol_work_id="/works/OL1963268W",
        )

        # Book C: matches ONLY a quality_status='rejected' box set
        only_rejected_cid = _insert_accepted_candidate(
            con,
            title="Earthsea Complete Box Set",
            author="Ursula K. Le Guin",
            score=0.0,
            status="rejected",
            quality_status="rejected",
        )
        _upsert_quality(
            only_rejected_cid,
            q_status="rejected",
            q_score=0.0,
            flags=["box_set"],
        )

        # Book D: matches ONLY an intrinsic local-defect candidate (unknown_author without ISBN)
        local_defect_cid = _insert_accepted_candidate(
            con,
            title="Orphaned Defect Title",
            author="Unknown",
            score=0.0,
            status="new",
            quality_status="pending",
        )
        _upsert_quality(local_defect_cid, q_status="pending", q_score=0.2)

    csv_bytes = (
        "Title,Author,My Rating,Date Read,Exclusive Shelf\n"
        "The Left Hand of Darkness,Ursula K. Le Guin,5,2025/04/10,read\n"
        "Hyperion,Dan Simmons,4,2025/04/11,read\n"
        "Earthsea Complete Box Set,Ursula K. Le Guin,4,2025/04/12,read\n"
        "Orphaned Defect Title,Unknown,3,2025/04/13,read\n"
    ).encode("utf-8")
    assert import_csv(csv_bytes) == {"imported": 4, "source": "goodreads_csv"}

    for hidden_cid in (
        discover_clean_cid,
        discover_dup_cid,
        shortlist_clean_cid,
        shortlist_dup_cid,
    ):
        cand_state = row(
            "SELECT c.status, q.flags_json FROM candidates c "
            "JOIN candidate_quality q ON q.candidate_id=c.id WHERE c.id=?",
            (hidden_cid,),
        )
        assert cand_state["status"] == "hidden"
        assert "read_overlap" in json.loads(cand_state["flags_json"])

    read_id_by_title = {
        r["title"]: int(r["id"])
        for r in rows("SELECT id, title FROM reads")
    }

    # 1. Deleting CSV-imported Book A with target_status='discover' restores the clean hidden
    #    edition to 'recommended', keeps the duplicate hidden, and keeps the box set rejected.
    del_discover = client.request(
        "DELETE",
        f"/api/reading-history/{read_id_by_title['The Left Hand of Darkness']}",
        json={"target_status": "discover"},
    )
    assert del_discover.status_code == 200
    body_discover = del_discover.json()
    assert body_discover["restored_candidates"] == [
        {"id": discover_clean_cid, "status": "recommended"}
    ]
    assert body_discover["updated_candidate_ids"] == [discover_clean_cid]
    assert row(
        "SELECT c.status, q.flags_json FROM candidates c "
        "JOIN candidate_quality q ON q.candidate_id=c.id WHERE c.id=?",
        (discover_clean_cid,),
    ) == {"status": "recommended", "flags_json": "[]"}
    assert row(
        "SELECT c.status, q.flags_json FROM candidates c "
        "JOIN candidate_quality q ON q.candidate_id=c.id WHERE c.id=?",
        (discover_dup_cid,),
    ) == {"status": "hidden", "flags_json": '["duplicate_identity"]'}
    assert row(
        "SELECT c.status, q.quality_status, q.flags_json FROM candidates c "
        "JOIN candidate_quality q ON q.candidate_id=c.id WHERE c.id=?",
        (discover_box_set_cid,),
    ) == {
        "status": "rejected",
        "quality_status": "rejected",
        "flags_json": '["box_set"]',
    }

    # 2. Deleting CSV-imported Book B with target_status='shortlist' promotes the clean hidden
    #    accepted edition to 'saved', updates sibling overlap flags to shortlisted_overlap,
    #    and leaves the box-set twin rejected.
    del_shortlist = client.request(
        "DELETE",
        f"/api/reading-history/{read_id_by_title['Hyperion']}",
        json={"target_status": "shortlist"},
    )
    assert del_shortlist.status_code == 200
    body_shortlist = del_shortlist.json()
    assert body_shortlist["restored_candidates"] == [
        {"id": shortlist_clean_cid, "status": "saved"}
    ]
    assert body_shortlist["updated_candidate_ids"] == [shortlist_clean_cid]
    assert row(
        "SELECT c.status, q.flags_json FROM candidates c "
        "JOIN candidate_quality q ON q.candidate_id=c.id WHERE c.id=?",
        (shortlist_clean_cid,),
    ) == {"status": "saved", "flags_json": "[]"}
    assert row(
        "SELECT c.status, q.flags_json FROM candidates c "
        "JOIN candidate_quality q ON q.candidate_id=c.id WHERE c.id=?",
        (shortlist_dup_cid,),
    ) == {"status": "hidden", "flags_json": '["shortlisted_overlap"]'}
    assert row(
        "SELECT c.status, q.quality_status, q.flags_json FROM candidates c "
        "JOIN candidate_quality q ON q.candidate_id=c.id WHERE c.id=?",
        (shortlist_box_set_cid,),
    ) == {
        "status": "rejected",
        "quality_status": "rejected",
        "flags_json": '["box_set"]',
    }

    # 3. Deleting a read matching ONLY a quality_status='rejected' or local-defect candidate
    #    with target_status='shortlist' promotes zero candidates and returns restored_candidates=[].
    for rejected_title in ("Earthsea Complete Box Set", "Orphaned Defect Title"):
        del_rej = client.request(
            "DELETE",
            f"/api/reading-history/{read_id_by_title[rejected_title]}",
            json={"target_status": "shortlist"},
        )
        assert del_rej.status_code == 200
        rej_body = del_rej.json()
        assert rej_body["restored_candidates"] == []
        assert rej_body["updated_candidate_ids"] == []

    assert row("SELECT status FROM candidates WHERE id=?", (only_rejected_cid,)) == {
        "status": "rejected"
    }
    assert (
        row("SELECT COUNT(*) count FROM candidates WHERE status IN ('saved', 'imported')")["count"]
        == 1
    )


def test_moving_historical_read_to_shortlist_records_save_without_fabricating_outcomes(
    database,
):
    from afterword_engine.ingestion import import_csv
    from afterword_engine.main import tracked_recommendations

    client = TestClient(app, headers=authenticated_headers())

    with transaction() as con:
        con.execute("DELETE FROM reads")
        con.execute("DELETE FROM candidates")
        hist_modal_cid = _insert_accepted_candidate(
            con,
            title="Kindred",
            author="Octavia E. Butler",
            score=88.0,
            status="recommended",
        )
        csv_past_cid = _insert_accepted_candidate(
            con,
            title="Parable of the Sower",
            author="Octavia E. Butler",
            score=86.0,
            status="recommended",
        )
        prior_saved_hist_cid = _insert_accepted_candidate(
            con,
            title="Wild Seed",
            author="Octavia E. Butler",
            score=84.0,
            status="recommended",
        )
        for cid in (hist_modal_cid, csv_past_cid, prior_saved_hist_cid):
            con.execute(
                "INSERT INTO candidate_quality("
                "candidate_id, quality_status, quality_score, metadata_confidence, flags_json"
                ") VALUES(?, 'accepted', 0.88, 0.8, '[]') "
                "ON CONFLICT(candidate_id) DO UPDATE SET quality_status='accepted'",
                (cid,),
            )

    _, run_id = tracked_recommendations(
        status="recommended", limit=10, offset=0
    )
    assert run_id is not None
    with transaction() as con:
        now_iso = datetime.now(UTC).isoformat()
        con.execute(
            "UPDATE recommendation_impressions SET visible_at=? WHERE run_id=?",
            (now_iso, run_id),
        )

    for cid in (hist_modal_cid, csv_past_cid, prior_saved_hist_cid):
        assert (
            row(
                "SELECT COUNT(*) count FROM recommendation_impressions WHERE candidate_id=?",
                (cid,),
            )["count"]
            == 1
        )

    # Save prior_saved_hist_cid on Discover first so prior_was_saved=True has real save provenance,
    # then log it as a historical read.
    assert (
        client.post(
            f"/api/recommendations/{prior_saved_hist_cid}/feedback",
            json={"action": "save", "run_id": run_id},
        ).status_code
        == 200
    )
    prior_saved_read_id = int(
        client.post(
            f"/api/recommendations/{prior_saved_hist_cid}/read",
            json={"historical": True, "rating": 4},
        ).json()["read_id"]
    )

    # Log hist_modal_cid via MarkReadModal "Read in the past" (historical=True).
    mark_hist = client.post(
        f"/api/recommendations/{hist_modal_cid}/read",
        json={"historical": True, "rating": 5},
    )
    assert mark_hist.status_code == 200
    hist_read_id = int(mark_hist.json()["read_id"])
    assert (
        row(
            "SELECT COUNT(*) count FROM recommendation_outcomes o "
            "JOIN recommendation_impressions i ON i.id=o.impression_id WHERE i.candidate_id=?",
            (hist_modal_cid,),
        )["count"]
        == 0
    )

    # Import an unattributed historical CSV read for csv_past_cid (no date / pre-impression).
    csv_hist = (
        "Title,Author,My Rating,Date Read,Exclusive Shelf\n"
        "Parable of the Sower,Octavia E. Butler,5,2018/05/01,read\n"
    ).encode("utf-8")
    assert import_csv(csv_hist) == {"imported": 1, "source": "goodreads_csv"}
    csv_read_id = int(
        row("SELECT id FROM reads WHERE title='Parable of the Sower'")["id"]
    )

    # 1. Moving historical=True read to Shortlist records feedback + save event while leaving
    #    recommendation_outcomes empty on the prior Discover impression.
    move_hist = client.request(
        "DELETE",
        f"/api/reading-history/{hist_read_id}",
        json={"target_status": "shortlist"},
    )
    assert move_hist.status_code == 200
    assert move_hist.json()["restored_candidates"] == [
        {"id": hist_modal_cid, "status": "saved"}
    ]
    assert row("SELECT status FROM candidates WHERE id=?", (hist_modal_cid,)) == {
        "status": "saved"
    }
    assert (
        row(
            "SELECT action, previous_status FROM feedback WHERE candidate_id=? ORDER BY id DESC LIMIT 1",
            (hist_modal_cid,),
        )
        == {"action": "save", "previous_status": "read"}
    )
    assert (
        row(
            "SELECT event_type, source FROM recommendation_events WHERE candidate_id=? ORDER BY id DESC LIMIT 1",
            (hist_modal_cid,),
        )
        == {"event_type": "save", "source": "ui"}
    )
    assert (
        rows(
            "SELECT o.* FROM recommendation_outcomes o "
            "LEFT JOIN recommendation_impressions i ON i.id=o.impression_id "
            "LEFT JOIN recommendation_events e ON e.id=o.event_id "
            "WHERE i.candidate_id=? OR e.candidate_id=?",
            (hist_modal_cid, hist_modal_cid),
        )
        == []
    )
    assert (
        rows(
            "SELECT * FROM recommendation_evidence_outcomes WHERE candidate_id=?",
            (hist_modal_cid,),
        )
        == []
    )

    # 2. Moving unattributed CSV historical read to Shortlist (via /api/v1 alias) also leaves
    #    prior Discover impressions free of fabricated outcomes.
    api_token = profiles.create_profile_api_token(
        "legacy", "v1-hist-delete", scope="read_write"
    )["token"]
    move_csv = TestClient(app).delete(
        f"/api/v1/reading-history/{csv_read_id}?target_status=shortlist",
        headers={"Authorization": f"Bearer {api_token}"},
    )
    assert move_csv.status_code == 200
    assert move_csv.json()["restored_candidates"] == [
        {"id": csv_past_cid, "status": "saved"}
    ]
    assert (
        rows(
            "SELECT o.* FROM recommendation_outcomes o "
            "LEFT JOIN recommendation_impressions i ON i.id=o.impression_id "
            "LEFT JOIN recommendation_events e ON e.id=o.event_id "
            "WHERE i.candidate_id=? OR e.candidate_id=?",
            (csv_past_cid, csv_past_cid),
        )
        == []
    )

    # 3. A candidate that WAS genuinely saved before historical=True read still retains its
    #    prior save outcome provenance when moved back to Shortlist.
    move_prior_saved = client.request(
        "DELETE",
        f"/api/reading-history/{prior_saved_read_id}",
        json={"target_status": "shortlist"},
    )
    assert move_prior_saved.status_code == 200
    preserved_outcomes = rows(
        "SELECT o.label, o.label_kind, o.confidence FROM recommendation_outcomes o "
        "JOIN recommendation_impressions i ON i.id=o.impression_id WHERE i.candidate_id=?",
        (prior_saved_hist_cid,),
    )
    assert preserved_outcomes == [
        {"label": 1.0, "label_kind": "explicit_feedback", "confidence": 0.8}
    ]


def test_delete_imported_and_synced_reads_to_shortlist_promotes_hidden_matches_and_keeps_shortlist_after_score_all(
    database,
):
    from afterword_engine.learning import record_event_in_connection
    from afterword_engine.quality import QUALITY_VERSION, reconcile_hidden_candidates

    client = TestClient(app, headers=authenticated_headers())

    with transaction() as con:
        src_id = int(
            con.execute(
                "INSERT INTO sources(name,url,kind,enabled) VALUES('Catalog Feed','https://example.com/cat','rss',1) RETURNING id"
            ).fetchone()[0]
        )
        # Seed a baseline rated read so score_all produces positive scores.
        con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source) "
            "VALUES('Piranesi','Susanna Clarke',5,'2025-01-10','manual')"
        )

        # 1) Imported CSV read whose two catalog editions were hidden via read_overlap.
        csv_read_id = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,isbn,source) "
                "VALUES('Station Eleven','Emily St. John Mandel',4,'2025-02-01','9780804172448','goodreads_csv') RETURNING id"
            ).fetchone()[0]
        )
        csv_primary_cid = _insert_accepted_candidate(
            con,
            title="Station Eleven",
            author="Emily St. John Mandel",
            score=0.0,
            status="hidden",
            source_id=src_id,
            explanation=[],
        )
        csv_secondary_cid = _insert_accepted_candidate(
            con,
            title="Station Eleven (Deluxe Paperback)",
            author="Emily St. John Mandel",
            score=0.0,
            status="hidden",
            source_id=src_id,
            explanation=[],
        )
        for cid, qscore in ((csv_primary_cid, 0.94), (csv_secondary_cid, 0.81)):
            con.execute(
                "INSERT OR IGNORE INTO candidate_sources(candidate_id,source_id,source_url) VALUES(?,?,?)",
                (cid, src_id, f"https://example.com/cat/{cid}"),
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',quality_score=?,flags_json='[\"read_overlap\"]',"
                "provider='openlibrary',work_id='/works/OL17080615W',audit_version=? WHERE candidate_id=?",
                (qscore, QUALITY_VERSION, cid),
            )

        # 2) Synced Goodreads RSS read whose catalog match was previously imported from Librarr and hidden via read_overlap.
        rss_read_id = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) "
                "VALUES('Ancillary Justice','Ann Leckie',5,'2025-02-15','goodreads_rss') RETURNING id"
            ).fetchone()[0]
        )
        rss_imported_cid = _insert_accepted_candidate(
            con,
            title="Ancillary Justice",
            author="Ann Leckie",
            score=0.0,
            status="hidden",
            source_id=src_id,
            explanation=[],
        )
        con.execute(
            "INSERT OR IGNORE INTO candidate_sources(candidate_id,source_id,source_url) VALUES(?,?,?)",
            (rss_imported_cid, src_id, f"https://example.com/cat/{rss_imported_cid}"),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.92,flags_json='[\"read_overlap\"]',"
            "provider='openlibrary',work_id='/works/OL16804668W',audit_version=? WHERE candidate_id=?",
            (QUALITY_VERSION, rss_imported_cid),
        )
        record_event_in_connection(
            con,
            event_key=f"librarr:import:{rss_imported_cid}",
            candidate_id=rss_imported_cid,
            event_type="librarr_import",
            source="librarr",
            label=1.0,
            label_kind="librarr_import",
            confidence=0.7,
        )
        reconcile_hidden_candidates(con)

    # Move CSV read to Shortlist -> best hidden edition becomes 'saved', read_overlap stripped, sibling becomes shortlisted_overlap.
    del_csv = client.delete(
        f"/api/reading-history/{csv_read_id}?target_status=shortlist"
    )
    assert del_csv.status_code == 200
    csv_payload = del_csv.json()
    assert csv_payload["target_status"] == "shortlist"
    assert csv_payload["still_suppressed_by_other_read"] is False
    assert csv_payload["restored_candidates"] == [
        {"id": csv_primary_cid, "status": "saved"}
    ]
    assert csv_primary_cid in csv_payload["updated_candidate_ids"]
    assert row("SELECT status FROM candidates WHERE id=?", (csv_primary_cid,))["status"] == "saved"
    assert (
        json.loads(
            row(
                "SELECT flags_json FROM candidate_quality WHERE candidate_id=?",
                (csv_primary_cid,),
            )["flags_json"]
        )
        == []
    )
    assert row("SELECT status FROM candidates WHERE id=?", (csv_secondary_cid,))["status"] == "hidden"
    assert json.loads(
        row(
            "SELECT flags_json FROM candidate_quality WHERE candidate_id=?",
            (csv_secondary_cid,),
        )["flags_json"]
    ) == ["shortlisted_overlap"]
    assert (
        row(
            "SELECT action, previous_status FROM feedback WHERE candidate_id=? ORDER BY id DESC LIMIT 1",
            (csv_primary_cid,),
        )
        == {"action": "save", "previous_status": "read"}
    )

    # Move synced RSS read to Shortlist -> Librarr-provenance hidden edition becomes 'imported' with read_overlap stripped.
    del_rss = client.request(
        "DELETE",
        f"/api/reading-history/{rss_read_id}",
        json={"target_status": "shortlist"},
    )
    assert del_rss.status_code == 200
    rss_payload = del_rss.json()
    assert rss_payload["restored_candidates"] == [
        {"id": rss_imported_cid, "status": "imported"}
    ]
    assert row("SELECT status FROM candidates WHERE id=?", (rss_imported_cid,))["status"] == "imported"
    assert (
        json.loads(
            row(
                "SELECT flags_json FROM candidate_quality WHERE candidate_id=?",
                (rss_imported_cid,),
            )["flags_json"]
        )
        == []
    )

    # Running score_all keeps both books on Shortlist and populates scores without regressing status.
    assert asyncio.run(score_all("local", "hashing-768")) >= 2
    assert row("SELECT status FROM candidates WHERE id=?", (csv_primary_cid,))["status"] == "saved"
    assert row("SELECT status FROM candidates WHERE id=?", (rss_imported_cid,))["status"] == "imported"
    assert float(row("SELECT score FROM candidates WHERE id=?", (csv_primary_cid,))["score"]) > 0
    assert float(row("SELECT score FROM candidates WHERE id=?", (rss_imported_cid,))["score"]) > 0
    shortlist_ids = {
        item["id"]
        for item in client.get("/api/recommendations?status=saved").json()
    }
    assert {csv_primary_cid, rss_imported_cid} <= shortlist_ids


def test_delete_read_to_discover_after_edition_pass_and_paused_source_restores_once_scored(
    database,
):
    from afterword_engine.quality import QUALITY_VERSION, reconcile_hidden_candidates

    client = TestClient(app, headers=authenticated_headers())

    with transaction() as con:
        enabled_src = int(
            con.execute(
                "INSERT INTO sources(name,url,kind,enabled) VALUES('Enabled Feed','https://example.com/en','rss',1) RETURNING id"
            ).fetchone()[0]
        )
        paused_src = int(
            con.execute(
                "INSERT INTO sources(name,url,kind,enabled) VALUES('Paused Feed','https://example.com/paused','rss',0) RETURNING id"
            ).fetchone()[0]
        )
        con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source) "
            "VALUES('The Left Hand of Darkness','Ursula K. Le Guin',5,'2025-01-05','manual')"
        )

        # Work A: earlier edition was passed ('reject'), while catalog edition on enabled_src was hidden by an imported read (unscored).
        passed_ed_cid = _insert_accepted_candidate(
            con,
            title="A Memory Called Empire (ARC)",
            author="Arkady Martine",
            score=0.0,
            status="rejected",
            source_id=enabled_src,
            explanation=[],
        )
        hidden_ed_cid = _insert_accepted_candidate(
            con,
            title="A Memory Called Empire",
            author="Arkady Martine",
            score=0.0,
            status="hidden",
            source_id=enabled_src,
            explanation=[],
        )
        for cid, qscore in ((passed_ed_cid, 0.80), (hidden_ed_cid, 0.95)):
            con.execute(
                "INSERT OR IGNORE INTO candidate_sources(candidate_id,source_id,source_url) VALUES(?,?,?)",
                (cid, enabled_src, f"https://example.com/en/{cid}"),
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',quality_score=?,provider='openlibrary',"
                "work_id='/works/OL20091234W',audit_version=? WHERE candidate_id=?",
                (qscore, QUALITY_VERSION, cid),
            )
        con.execute(
            "INSERT INTO feedback(candidate_id,action,previous_status) VALUES(?,?,?)",
            (passed_ed_cid, "reject", "recommended"),
        )
        read_a_id = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) "
                "VALUES('A Memory Called Empire','Arkady Martine',5,'2025-02-10','goodreads_csv') RETURNING id"
            ).fetchone()[0]
        )

        # Work B: primary edition was marked read on paused_src after an earlier maybe_later on another edition,
        # while a sibling edition on enabled_src was hidden as read_overlap with score=0.
        deferred_ed_cid = _insert_accepted_candidate(
            con,
            title="Children of Time (UK)",
            author="Adrian Tchaikovsky",
            score=0.0,
            status="maybe_later",
            source_id=enabled_src,
            explanation=[],
        )
        paused_read_cid = _insert_accepted_candidate(
            con,
            title="Children of Time",
            author="Adrian Tchaikovsky",
            score=82.0,
            status="read",
            source_id=paused_src,
        )
        enabled_sibling_cid = _insert_accepted_candidate(
            con,
            title="Children of Time (Paperback)",
            author="Adrian Tchaikovsky",
            score=0.0,
            status="hidden",
            source_id=enabled_src,
            explanation=[],
        )
        for cid, sid, qscore in (
            (deferred_ed_cid, enabled_src, 0.79),
            (paused_read_cid, paused_src, 0.90),
            (enabled_sibling_cid, enabled_src, 0.91),
        ):
            con.execute(
                "INSERT OR IGNORE INTO candidate_sources(candidate_id,source_id,source_url) VALUES(?,?,?)",
                (cid, sid, f"https://example.com/src/{sid}/{cid}"),
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',quality_score=?,provider='openlibrary',"
                "work_id='/works/OL19741234W',audit_version=? WHERE candidate_id=?",
                (qscore, QUALITY_VERSION, cid),
            )
        con.execute(
            "INSERT INTO feedback(candidate_id,action,previous_status) VALUES(?,?,?)",
            (deferred_ed_cid, "maybe_later", "recommended"),
        )
        read_b_id = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) "
                "VALUES('Children of Time','Adrian Tchaikovsky',4,'2025-02-12','manual') RETURNING id"
            ).fetchone()[0]
        )

        # Work C: scored restorable hidden edition returns immediately to 'recommended'.
        scored_hidden_cid = _insert_accepted_candidate(
            con,
            title="The City & The City",
            author="China Mieville",
            score=88.5,
            status="hidden",
            source_id=enabled_src,
            explanation=["Matches speculative mystery reads"],
        )
        con.execute(
            "INSERT OR IGNORE INTO candidate_sources(candidate_id,source_id,source_url) VALUES(?,?,?)",
            (scored_hidden_cid, enabled_src, f"https://example.com/en/{scored_hidden_cid}"),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.93,flags_json='[\"read_overlap\"]',"
            "provider='openlibrary',work_id='/works/OL6045694W',audit_version=? WHERE candidate_id=?",
            (QUALITY_VERSION, scored_hidden_cid),
        )
        read_c_id = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) "
                "VALUES('The City & The City','China Mieville',5,'2025-02-14','goodreads_csv') RETURNING id"
            ).fetchone()[0]
        )

        # Work D: unscored hidden edition on enabled_src behind a paused_src read (no active sibling decision)
        # waits in status='new' and promotes once score_all runs.
        paused_read_d_cid = _insert_accepted_candidate(
            con,
            title="Piranesi",
            author="Susanna Clarke",
            score=80.0,
            status="read",
            source_id=paused_src,
        )
        enabled_unscored_d_cid = _insert_accepted_candidate(
            con,
            title="Piranesi (Hardcover)",
            author="Susanna Clarke",
            score=0.0,
            status="hidden",
            source_id=enabled_src,
            explanation=[],
        )
        for cid, sid, qscore in (
            (paused_read_d_cid, paused_src, 0.88),
            (enabled_unscored_d_cid, enabled_src, 0.94),
        ):
            con.execute(
                "INSERT OR IGNORE INTO candidate_sources(candidate_id,source_id,source_url) VALUES(?,?,?)",
                (cid, sid, f"https://example.com/src/{sid}/{cid}"),
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',quality_score=?,provider='openlibrary',"
                "work_id='/works/OL20832864W',audit_version=? WHERE candidate_id=?",
                (qscore, QUALITY_VERSION, cid),
            )
        read_d_id = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) "
                "VALUES('Piranesi','Susanna Clarke',5,'2025-02-16','manual') RETURNING id"
            ).fetchone()[0]
        )

        reconcile_hidden_candidates(con)

    # Delete Work A read -> active 'reject' sibling keeps hidden_ed_cid suppressed without writing restore feedback.
    res_a = client.delete(f"/api/reading-history/{read_a_id}?target_status=discover")
    assert res_a.status_code == 200
    assert res_a.json()["restored_candidates"] == []
    assert row("SELECT status FROM candidates WHERE id=?", (hidden_ed_cid,))["status"] == "hidden"
    assert json.loads(
        row("SELECT flags_json FROM candidate_quality WHERE candidate_id=?", (hidden_ed_cid,))["flags_json"]
    ) == []
    assert (
        row(
            "SELECT COUNT(*) count FROM feedback WHERE candidate_id=? AND action='restore'",
            (hidden_ed_cid,),
        )["count"]
        == 0
    )

    # Delete Work B read -> active 'maybe_later' sibling transitions paused_read_cid to hidden and keeps
    # enabled_sibling_cid suppressed without writing restore feedback.
    res_b = client.delete(f"/api/reading-history/{read_b_id}?target_status=discover")
    assert res_b.status_code == 200
    assert res_b.json()["restored_candidates"] == []
    assert paused_read_cid in res_b.json()["updated_candidate_ids"]
    assert row("SELECT status FROM candidates WHERE id=?", (paused_read_cid,))["status"] == "hidden"
    assert row("SELECT status FROM candidates WHERE id=?", (enabled_sibling_cid,))["status"] == "hidden"
    assert (
        row(
            "SELECT COUNT(*) count FROM feedback WHERE candidate_id IN (?,?) AND action='restore'",
            (paused_read_cid, enabled_sibling_cid),
        )["count"]
        == 0
    )

    # Delete Work C read -> scored_hidden_cid returns immediately to status='recommended'.
    res_c = client.delete(f"/api/reading-history/{read_c_id}?target_status=discover")
    assert res_c.status_code == 200
    assert res_c.json()["restored_candidates"] == [
        {"id": scored_hidden_cid, "status": "recommended"}
    ]

    # Delete Work D read (no active sibling decision) -> enabled_unscored_d_cid waits in status='new'
    # while paused_read_d_cid hides behind it as duplicate_identity.
    res_d = client.delete(f"/api/reading-history/{read_d_id}?target_status=discover")
    assert res_d.status_code == 200
    assert res_d.json()["restored_candidates"] == [
        {"id": enabled_unscored_d_cid, "status": "new"}
    ]
    assert row("SELECT status FROM candidates WHERE id=?", (enabled_unscored_d_cid,))["status"] == "new"
    assert (
        row(
            "SELECT action, previous_status FROM feedback WHERE candidate_id=? ORDER BY id DESC LIMIT 1",
            (paused_read_d_cid,),
        )
        == {"action": "restore", "previous_status": "read"}
    )

    # Before score_all runs, Discover shows Work C (scored > 0) and omits unscored Work D and suppressed Works A & B.
    pre_score_discover = client.get("/api/recommendations?status=recommended").json()
    pre_score_ids = {item["id"] for item in pre_score_discover}
    assert scored_hidden_cid in pre_score_ids
    assert hidden_ed_cid not in pre_score_ids
    assert enabled_sibling_cid not in pre_score_ids
    assert enabled_unscored_d_cid not in pre_score_ids
    assert all(float(item["score"]) > 0 for item in pre_score_discover)

    # Once score_all finishes, Work D promotes to Discover while suppressed Works A & B remain out of Discover.
    assert asyncio.run(score_all("local", "hashing-768")) >= 2
    post_score_discover = {
        item["id"]: item
        for item in client.get("/api/recommendations?status=recommended").json()
    }
    assert hidden_ed_cid not in post_score_discover
    assert enabled_sibling_cid not in post_score_discover
    assert enabled_unscored_d_cid in post_score_discover
    assert float(post_score_discover[enabled_unscored_d_cid]["score"]) > 0
    assert post_score_discover[enabled_unscored_d_cid]["explanation"]


def test_delete_read_keeps_remaining_read_and_active_shelf_hidden_and_shortlist_removal_preserves_dismissals(
    database,
):
    from afterword_engine.ingestion import read_metadata_identity_hash
    from afterword_engine.quality import QUALITY_VERSION, reconcile_hidden_candidates

    client = TestClient(app, headers=authenticated_headers())

    with transaction() as con:
        src_id = int(
            con.execute(
                "INSERT INTO sources(name,url,kind,enabled) VALUES('Guard Feed','https://example.com/guard','rss',1) RETURNING id"
            ).fetchone()[0]
        )

        # 1) Remaining read of another edition keeps hidden candidate suppressed.
        r1 = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,source) VALUES('Hyperion','Dan Simmons',5,'goodreads_csv') RETURNING id"
            ).fetchone()[0]
        )
        r2 = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,source) VALUES('Hyperion (Omnibus)','Dan Simmons',5,'manual') RETURNING id"
            ).fetchone()[0]
        )
        for rid in (r1, r2):
            rrow = dict(con.execute("SELECT * FROM reads WHERE id=?", (rid,)).fetchone())
            con.execute(
                "INSERT INTO read_metadata(read_id,verified_work_id,identity_provider,identity_provider_id,identity_hash) "
                "VALUES(?,?,?,?,?)",
                (
                    rid,
                    "/works/OL1963268W",
                    "openlibrary",
                    "/works/OL1963268W",
                    read_metadata_identity_hash(rrow),
                ),
            )
        hyperion_cid = _insert_accepted_candidate(
            con,
            title="Hyperion",
            author="Dan Simmons",
            score=86.0,
            status="hidden",
            source_id=src_id,
        )
        con.execute(
            "INSERT OR IGNORE INTO candidate_sources(candidate_id,source_id,source_url) VALUES(?,?,?)",
            (hyperion_cid, src_id, f"https://example.com/guard/{hyperion_cid}"),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.92,flags_json='[\"read_overlap\"]',"
            "provider='openlibrary',work_id='/works/OL1963268W',audit_version=? WHERE candidate_id=?",
            (QUALITY_VERSION, hyperion_cid),
        )

        # 2) Active currently-reading / did-not-finish shelf item keeps candidate hidden when read is deleted.
        shelf_read_id = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,source) VALUES(' Solaris ','Stanislaw Lem',4,'goodreads_csv') RETURNING id"
            ).fetchone()[0]
        )
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf,title,author,openlibrary_work_id) "
            "VALUES('currently-reading','Solaris','Stanislaw Lem','/works/OL118987W')"
        )
        solaris_cid = _insert_accepted_candidate(
            con,
            title="Solaris",
            author="Stanislaw Lem",
            score=91.0,
            status="hidden",
            source_id=src_id,
        )
        con.execute(
            "INSERT OR IGNORE INTO candidate_sources(candidate_id,source_id,source_url) VALUES(?,?,?)",
            (solaris_cid, src_id, f"https://example.com/guard/{solaris_cid}"),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.93,flags_json='[\"read_overlap\"]',"
            "provider='openlibrary',work_id='/works/OL118987W',audit_version=? WHERE candidate_id=?",
            (QUALITY_VERSION, solaris_cid),
        )

        # 3) Explicit reject / maybe_later decision stays active when removing a Shortlist item without deleting a read.
        dismissed_ed_cid = _insert_accepted_candidate(
            con,
            title="Blindsight (Hardcover)",
            author="Peter Watts",
            score=84.0,
            status="rejected",
            source_id=src_id,
        )
        shortlisted_ed_cid = _insert_accepted_candidate(
            con,
            title="Blindsight",
            author="Peter Watts",
            score=87.0,
            status="saved",
            source_id=src_id,
        )
        hidden_sib_cid = _insert_accepted_candidate(
            con,
            title="Blindsight (Paperback)",
            author="Peter Watts",
            score=85.0,
            status="hidden",
            source_id=src_id,
        )
        for cid in (dismissed_ed_cid, shortlisted_ed_cid, hidden_sib_cid):
            con.execute(
                "INSERT OR IGNORE INTO candidate_sources(candidate_id,source_id,source_url) VALUES(?,?,?)",
                (cid, src_id, f"https://example.com/guard/{cid}"),
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.90,"
                "provider='openlibrary',work_id='/works/OL5734912W',audit_version=? WHERE candidate_id=?",
                (QUALITY_VERSION, cid),
            )
        con.execute(
            "INSERT INTO feedback(candidate_id,action,previous_status) VALUES(?,?,?)",
            (dismissed_ed_cid, "reject", "recommended"),
        )
        reconcile_hidden_candidates(con)

    del_r1 = client.delete(f"/api/reading-history/{r1}?target_status=discover")
    assert del_r1.status_code == 200
    assert del_r1.json()["still_suppressed_by_other_read"] is True
    assert del_r1.json()["restored_candidates"] == []
    assert row("SELECT status FROM candidates WHERE id=?", (hyperion_cid,))["status"] == "hidden"

    del_shelf = client.delete(f"/api/reading-history/{shelf_read_id}?target_status=discover")
    assert del_shelf.status_code == 200
    assert del_shelf.json()["restored_candidates"] == []
    assert row("SELECT status FROM candidates WHERE id=?", (solaris_cid,))["status"] == "hidden"
    assert (
        json.loads(
            row(
                "SELECT flags_json FROM candidate_quality WHERE candidate_id=?",
                (solaris_cid,),
            )["flags_json"]
        )
        == []
    )

    pass_shortlist = client.post(
        f"/api/recommendations/{shortlisted_ed_cid}/feedback",
        json={"action": "maybe_later", "defer_until": "2199-01-01"},
    )
    assert pass_shortlist.status_code == 200
    assert row("SELECT status FROM candidates WHERE id=?", (shortlisted_ed_cid,))["status"] == "maybe_later"
    assert row("SELECT status FROM candidates WHERE id=?", (hidden_sib_cid,))["status"] == "hidden"
    discover_ids = {
        item["id"] for item in client.get("/api/recommendations?status=recommended").json()
    }
    assert hidden_sib_cid not in discover_ids


def test_delete_imported_read_shortlist_recovers_hidden_overlaps_and_blocks_rejected_box_sets(
    database,
):
    headers = authenticated_headers()
    client = TestClient(app, headers=headers)

    with transaction() as con:
        src_id = int(
            con.execute(
                "SELECT id FROM sources WHERE is_default=1 ORDER BY id LIMIT 1"
            ).fetchone()[0]
        )

        # 1. Imported tracker read with accepted hidden overlaps, an older maybe_later sibling,
        #    a quality-rejected box set, and a hidden local-defect box set.
        top_hidden_id = _insert_accepted_candidate(
            con,
            title="Piranesi",
            author="Susanna Clarke",
            score=89.0,
            status="hidden",
            source_id=src_id,
        )
        con.execute(
            "UPDATE candidates SET isbn13='9781635575637', cover_url='https://example.com/piranesi.jpg' WHERE id=?",
            (top_hidden_id,),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted', quality_score=0.96, "
            "provider='openlibrary', work_id='/works/OL20856862W', openlibrary_work_id='/works/OL20856862W', "
            "flags_json='[\"read_overlap\"]', audit_version='candidate-quality-v6' WHERE candidate_id=?",
            (top_hidden_id,),
        )

        lower_hidden_id = _insert_accepted_candidate(
            con,
            title="Piranesi (Paperback Edition)",
            author="Susanna Clarke",
            score=84.0,
            status="hidden",
            source_id=src_id,
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted', quality_score=0.81, "
            "provider='openlibrary', work_id='/works/OL20856862W', openlibrary_work_id='/works/OL20856862W', "
            "flags_json='[\"read_overlap\"]', audit_version='candidate-quality-v6' WHERE candidate_id=?",
            (lower_hidden_id,),
        )

        older_maybe_later_id = _insert_accepted_candidate(
            con,
            title="Piranesi (Audio Edition)",
            author="Susanna Clarke",
            score=95.0,
            status="maybe_later",
            source_id=src_id,
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted', quality_score=0.99, "
            "provider='openlibrary', work_id='/works/OL20856862W', openlibrary_work_id='/works/OL20856862W', "
            "audit_version='candidate-quality-v6' WHERE candidate_id=?",
            (older_maybe_later_id,),
        )
        con.execute(
            "INSERT INTO feedback(candidate_id, action, previous_status) VALUES(?, 'maybe_later', 'recommended')",
            (older_maybe_later_id,),
        )

        rejected_box_id = _insert_accepted_candidate(
            con,
            title="Piranesi Collector Set",
            author="Susanna Clarke",
            score=99.0,
            status="rejected",
            source_id=src_id,
            quality_status="rejected",
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='rejected', quality_score=0.0, "
            "provider='openlibrary', work_id='/works/OL20856862W', openlibrary_work_id='/works/OL20856862W', "
            "flags_json='[\"box_set\",\"read_overlap\"]', audit_version='candidate-quality-v6' WHERE candidate_id=?",
            (rejected_box_id,),
        )

        hidden_local_box_id = _insert_accepted_candidate(
            con,
            title="Piranesi (2-Book Boxed Set)",
            author="Susanna Clarke",
            score=98.0,
            status="hidden",
            source_id=src_id,
        )
        con.execute(
            "UPDATE candidates SET isbn13='9781635575637' WHERE id=?",
            (hidden_local_box_id,),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='pending', quality_score=0.5, "
            "flags_json='[\"read_overlap\"]' WHERE candidate_id=?",
            (hidden_local_box_id,),
        )

        imported_read_id = int(
            con.execute(
                "INSERT INTO reads(title, author, isbn, openlibrary_work_id, rating, source) "
                "VALUES('Piranesi', 'Susanna Clarke', '9781635575637', '/works/OL20856862W', 5, 'goodreads_csv')"
            ).lastrowid
        )

        # 2. Imported read whose ONLY matching candidates are intrinsically rejected box sets.
        only_rejected_box_id = _insert_accepted_candidate(
            con,
            title="Earthsea (Box Set)",
            author="Ursula K. Le Guin",
            score=92.0,
            status="rejected",
            source_id=src_id,
            quality_status="rejected",
        )
        con.execute(
            "UPDATE candidates SET isbn13='9780689845376' WHERE id=?",
            (only_rejected_box_id,),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='rejected', quality_score=0.0, "
            "flags_json='[\"box_set\"]', audit_version='candidate-quality-v6' WHERE candidate_id=?",
            (only_rejected_box_id,),
        )
        only_hidden_omnibus_id = _insert_accepted_candidate(
            con,
            title="Earthsea: 4-Book Boxed Set",
            author="Ursula K. Le Guin",
            score=91.0,
            status="hidden",
            source_id=src_id,
        )
        con.execute(
            "UPDATE candidates SET isbn13='9780689845376' WHERE id=?",
            (only_hidden_omnibus_id,),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='pending', flags_json='[\"read_overlap\"]' "
            "WHERE candidate_id=?",
            (only_hidden_omnibus_id,),
        )
        box_only_read_id = int(
            con.execute(
                "INSERT INTO reads(title, author, isbn, rating, source) "
                "VALUES('Earthsea', 'Ursula K. Le Guin', '9780689845376', 4, 'goodreads_csv')"
            ).lastrowid
        )

        # 3. Read with a status='read' box set AND an accepted status='hidden' edition.
        read_box_id = _insert_accepted_candidate(
            con,
            title="Foundation (3-Book Boxed Set)",
            author="Isaac Asimov",
            score=90.0,
            status="read",
            source_id=src_id,
            quality_status="rejected",
        )
        con.execute(
            "UPDATE candidates SET isbn13='9780553293357' WHERE id=?",
            (read_box_id,),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='rejected', quality_score=0.0, "
            "flags_json='[\"box_set\"]', audit_version='candidate-quality-v6' WHERE candidate_id=?",
            (read_box_id,),
        )
        hidden_foundation_id = _insert_accepted_candidate(
            con,
            title="Foundation",
            author="Isaac Asimov",
            score=88.0,
            status="hidden",
            source_id=src_id,
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted', quality_score=0.93, "
            "flags_json='[\"read_overlap\"]', audit_version='candidate-quality-v6' WHERE candidate_id=?",
            (hidden_foundation_id,),
        )
        foundation_read_id = int(
            con.execute(
                "INSERT INTO reads(title, author, isbn, rating, source) "
                "VALUES('Foundation', 'Isaac Asimov', '9780553293357', 5, 'goodreads_csv')"
            ).lastrowid
        )

    del_resp = client.request(
        "DELETE",
        f"/api/reading-history/{imported_read_id}",
        json={"target_status": "shortlist"},
    )
    assert del_resp.status_code == 200
    body = del_resp.json()
    assert body["restored_candidates"] == [{"id": top_hidden_id, "status": "saved"}]
    assert body["updated_candidate_ids"] == [top_hidden_id]

    assert row("SELECT status FROM candidates WHERE id=?", (top_hidden_id,))["status"] == "saved"
    assert json.loads(
        row("SELECT flags_json FROM candidate_quality WHERE candidate_id=?", (top_hidden_id,))["flags_json"]
    ) == []

    assert row("SELECT status FROM candidates WHERE id=?", (lower_hidden_id,))["status"] == "hidden"
    assert json.loads(
        row("SELECT flags_json FROM candidate_quality WHERE candidate_id=?", (lower_hidden_id,))["flags_json"]
    ) == ["shortlisted_overlap"]

    assert row("SELECT status FROM candidates WHERE id=?", (older_maybe_later_id,))["status"] == "maybe_later"
    older_fb_rows = rows(
        "SELECT action, undone_at FROM feedback WHERE candidate_id=?",
        (older_maybe_later_id,),
    )
    assert [(f["action"], f["undone_at"]) for f in older_fb_rows] == [("maybe_later", None)]

    assert row("SELECT status FROM candidates WHERE id=?", (rejected_box_id,))["status"] == "rejected"
    assert row("SELECT status FROM candidates WHERE id=?", (hidden_local_box_id,))["status"] == "rejected"
    assert (
        row(
            "SELECT quality_status FROM candidate_quality WHERE candidate_id=?",
            (hidden_local_box_id,),
        )["quality_status"]
        == "rejected"
    )

    del_box_only = client.request(
        "DELETE",
        f"/api/reading-history/{box_only_read_id}",
        json={"target_status": "shortlist"},
    )
    assert del_box_only.status_code == 200
    assert del_box_only.json()["restored_candidates"] == []
    assert del_box_only.json()["updated_candidate_ids"] == []
    assert row("SELECT status FROM candidates WHERE id=?", (only_rejected_box_id,))["status"] == "rejected"
    assert row("SELECT status FROM candidates WHERE id=?", (only_hidden_omnibus_id,))["status"] == "rejected"

    del_foundation = client.request(
        "DELETE",
        f"/api/reading-history/{foundation_read_id}",
        json={"target_status": "shortlist"},
    )
    assert del_foundation.status_code == 200
    assert del_foundation.json()["restored_candidates"] == [
        {"id": hidden_foundation_id, "status": "saved"}
    ]
    assert row("SELECT status FROM candidates WHERE id=?", (read_box_id,))["status"] == "rejected"
    assert row("SELECT status FROM candidates WHERE id=?", (hidden_foundation_id,))["status"] == "saved"


def test_delete_imported_read_discover_reconciles_hidden_overlaps_and_respects_suppression(
    database,
):
    from afterword_engine.digest import _candidate_rows as digest_candidate_rows, digest_config

    headers = authenticated_headers()
    client = TestClient(app, headers=headers)

    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected'")
        src_id = int(
            con.execute(
                "SELECT id FROM sources WHERE is_default=1 ORDER BY id LIMIT 1"
            ).fetchone()[0]
        )

        # 1. Imported read beside an older maybe_later sibling and two hidden read_overlap editions.
        older_deferred_id = _insert_accepted_candidate(
            con,
            title="Station Eleven (Paperback)",
            author="Emily St. John Mandel",
            score=82.0,
            status="maybe_later",
            source_id=src_id,
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted', quality_score=0.84, "
            "provider='openlibrary', work_id='/works/OL17078829W', openlibrary_work_id='/works/OL17078829W', "
            "audit_version='candidate-quality-v6' WHERE candidate_id=?",
            (older_deferred_id,),
        )
        older_deferred_fid = int(
            con.execute(
                "INSERT INTO feedback(candidate_id, action, previous_status) "
                "VALUES(?, 'maybe_later', 'recommended')",
                (older_deferred_id,),
            ).lastrowid
        )

        lower_hidden_id = _insert_accepted_candidate(
            con,
            title="Station Eleven (Mass Market)",
            author="Emily St. John Mandel",
            score=83.0,
            status="hidden",
            source_id=src_id,
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted', quality_score=0.80, "
            "provider='openlibrary', work_id='/works/OL17078829W', openlibrary_work_id='/works/OL17078829W', "
            "flags_json='[\"read_overlap\"]', audit_version='candidate-quality-v6' WHERE candidate_id=?",
            (lower_hidden_id,),
        )

        best_hidden_id = _insert_accepted_candidate(
            con,
            title="Station Eleven",
            author="Emily St. John Mandel",
            score=91.0,
            status="hidden",
            source_id=src_id,
        )
        con.execute(
            "UPDATE candidates SET cover_url='https://example.com/s11.jpg' WHERE id=?",
            (best_hidden_id,),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted', quality_score=0.97, "
            "provider='openlibrary', work_id='/works/OL17078829W', openlibrary_work_id='/works/OL17078829W', "
            "flags_json='[\"read_overlap\"]', audit_version='candidate-quality-v6' WHERE candidate_id=?",
            (best_hidden_id,),
        )

        s11_read_id = int(
            con.execute(
                "INSERT INTO reads(title, author, openlibrary_work_id, rating, source) "
                "VALUES('Station Eleven', 'Emily St. John Mandel', '/works/OL17078829W', 5, 'goodreads_csv')"
            ).lastrowid
        )

        # 1b. Imported read with two hidden read_overlap editions and NO active sibling decision
        # promotes the best hidden edition to recommended and marks the lower one duplicate_identity.
        lower_clean_hidden_id = _insert_accepted_candidate(
            con,
            title="Sea of Tranquility (Mass Market)",
            author="Emily St. John Mandel",
            score=83.0,
            status="hidden",
            source_id=src_id,
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted', quality_score=0.80, "
            "provider='openlibrary', work_id='/works/OL26348731W', openlibrary_work_id='/works/OL26348731W', "
            "flags_json='[\"read_overlap\"]', audit_version='candidate-quality-v6' WHERE candidate_id=?",
            (lower_clean_hidden_id,),
        )
        best_clean_hidden_id = _insert_accepted_candidate(
            con,
            title="Sea of Tranquility",
            author="Emily St. John Mandel",
            score=91.0,
            status="hidden",
            source_id=src_id,
        )
        con.execute(
            "UPDATE candidates SET cover_url='https://example.com/sot.jpg' WHERE id=?",
            (best_clean_hidden_id,),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted', quality_score=0.97, "
            "provider='openlibrary', work_id='/works/OL26348731W', openlibrary_work_id='/works/OL26348731W', "
            "flags_json='[\"read_overlap\"]', audit_version='candidate-quality-v6' WHERE candidate_id=?",
            (best_clean_hidden_id,),
        )
        sot_read_id = int(
            con.execute(
                "INSERT INTO reads(title, author, openlibrary_work_id, rating, source) "
                "VALUES('Sea of Tranquility', 'Emily St. John Mandel', '/works/OL26348731W', 5, 'goodreads_csv')"
            ).lastrowid
        )

        # 2. Transitive remaining-read suppression: deleted read has work_id, remaining read has bare US title,
        #    hidden candidate has UK title + work_id -> stays suppressed until both reads are deleted.
        uk_hidden_id = _insert_accepted_candidate(
            con,
            title="Northern Lights",
            author="Philip Pullman",
            score=90.0,
            status="hidden",
            source_id=src_id,
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted', quality_score=0.95, "
            "provider='openlibrary', work_id='/works/OL34125W', openlibrary_work_id='/works/OL34125W', "
            "flags_json='[\"read_overlap\"]', audit_version='candidate-quality-v6' WHERE candidate_id=?",
            (uk_hidden_id,),
        )
        us_work_read_id = int(
            con.execute(
                "INSERT INTO reads(title, author, openlibrary_work_id, rating, source) "
                "VALUES('The Golden Compass', 'Philip Pullman', '/works/OL34125W', 5, 'goodreads_csv')"
            ).lastrowid
        )
        us_bare_read_id = int(
            con.execute(
                "INSERT INTO reads(title, author, rating, source) "
                "VALUES('The Golden Compass (20th Anniversary Edition)', 'Philip Pullman', 4, 'manual')"
            ).lastrowid
        )

        # 3. Currently-reading shelf suppression keeps both status='read' and status='hidden' candidates hidden.
        shelf_read_cand_id = _insert_accepted_candidate(
            con,
            title="Project Hail Mary",
            author="Andy Weir",
            score=92.0,
            status="read",
            source_id=src_id,
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted', quality_score=0.94, "
            "audit_version='candidate-quality-v6' WHERE candidate_id=?",
            (shelf_read_cand_id,),
        )
        shelf_hidden_cand_id = _insert_accepted_candidate(
            con,
            title="Project Hail Mary (Hardcover)",
            author="Andy Weir",
            score=87.0,
            status="hidden",
            source_id=src_id,
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted', quality_score=0.88, "
            "flags_json='[\"read_overlap\"]', audit_version='candidate-quality-v6' WHERE candidate_id=?",
            (shelf_hidden_cand_id,),
        )
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf, source, title, author) "
            "VALUES('currently-reading', 'goodreads_csv', 'Project Hail Mary', 'Andy Weir')"
        )
        shelf_read_id = int(
            con.execute(
                "INSERT INTO reads(title, author, rating, source) "
                "VALUES('Project Hail Mary', 'Andy Weir', 5, 'goodreads_csv')"
            ).lastrowid
        )

    # Active maybe_later sibling keeps both hidden read_overlap editions suppressed and strips stale flags.
    del_s11 = client.delete(f"/api/reading-history/{s11_read_id}")
    assert del_s11.status_code == 200
    s11_body = del_s11.json()
    assert s11_body["restored_candidates"] == []
    assert s11_body["updated_candidate_ids"] == []
    assert row("SELECT status FROM candidates WHERE id=?", (best_hidden_id,))["status"] == "hidden"
    assert json.loads(
        row("SELECT flags_json FROM candidate_quality WHERE candidate_id=?", (best_hidden_id,))["flags_json"]
    ) == []
    assert row("SELECT status FROM candidates WHERE id=?", (lower_hidden_id,))["status"] == "hidden"
    assert json.loads(
        row("SELECT flags_json FROM candidate_quality WHERE candidate_id=?", (lower_hidden_id,))["flags_json"]
    ) == []
    assert (
        row(
            "SELECT COUNT(*) count FROM feedback WHERE candidate_id IN (?,?) AND action='restore'",
            (best_hidden_id, lower_hidden_id),
        )["count"]
        == 0
    )
    assert (
        row("SELECT undone_at FROM feedback WHERE id=?", (older_deferred_fid,))["undone_at"]
        is None
    )

    # Without an active sibling decision, the best hidden edition restores to recommended and the lower becomes duplicate_identity.
    del_sot = client.delete(f"/api/reading-history/{sot_read_id}")
    assert del_sot.status_code == 200
    sot_body = del_sot.json()
    assert sot_body["restored_candidates"] == [
        {"id": best_clean_hidden_id, "status": "recommended"}
    ]
    assert sot_body["updated_candidate_ids"] == [best_clean_hidden_id]
    assert row("SELECT status FROM candidates WHERE id=?", (best_clean_hidden_id,))["status"] == "recommended"
    assert json.loads(
        row("SELECT flags_json FROM candidate_quality WHERE candidate_id=?", (best_clean_hidden_id,))["flags_json"]
    ) == []
    assert row("SELECT status FROM candidates WHERE id=?", (lower_clean_hidden_id,))["status"] == "hidden"
    assert json.loads(
        row("SELECT flags_json FROM candidate_quality WHERE candidate_id=?", (lower_clean_hidden_id,))["flags_json"]
    ) == ["duplicate_identity"]

    restore_fb = row(
        "SELECT id, action, previous_status, undone_at FROM feedback WHERE candidate_id=? ORDER BY id DESC LIMIT 1",
        (best_clean_hidden_id,),
    )
    assert restore_fb["action"] == "restore"
    assert restore_fb["previous_status"] == "read"
    assert restore_fb["undone_at"] is None

    discover_ids = {
        item["id"]
        for item in client.get("/api/recommendations?status=recommended").json()
    }
    assert best_hidden_id not in discover_ids
    assert best_clean_hidden_id in discover_ids
    digest_ids = {
        int(item["id"])
        for item in digest_candidate_rows(digest_config(), include_seen=True)
    }
    assert best_hidden_id not in digest_ids
    assert best_clean_hidden_id in digest_ids

    # Remaining-read guardrail (transitive work_id + bare title/author).
    del_us_work = client.delete(f"/api/reading-history/{us_work_read_id}")
    assert del_us_work.status_code == 200
    assert del_us_work.json()["still_suppressed_by_other_read"] is True
    assert del_us_work.json()["restored_candidates"] == []
    assert row("SELECT status FROM candidates WHERE id=?", (uk_hidden_id,))["status"] == "hidden"

    # Currently-reading shelf guardrail.
    del_shelf = client.delete(f"/api/reading-history/{shelf_read_id}")
    assert del_shelf.status_code == 200
    assert del_shelf.json()["restored_candidates"] == []
    assert row("SELECT status FROM candidates WHERE id=?", (shelf_read_cand_id,))["status"] == "hidden"
    assert row("SELECT status FROM candidates WHERE id=?", (shelf_hidden_cand_id,))["status"] == "hidden"
    assert json.loads(
        row("SELECT flags_json FROM candidate_quality WHERE candidate_id=?", (shelf_read_cand_id,))["flags_json"]
    ) == []
    assert json.loads(
        row("SELECT flags_json FROM candidate_quality WHERE candidate_id=?", (shelf_hidden_cand_id,))["flags_json"]
    ) == []
    assert shelf_read_cand_id not in {
        item["id"]
        for item in client.get("/api/recommendations?status=recommended").json()
    }
    assert us_bare_read_id > 0


def test_cross_state_restore_undo_paused_source_and_eager_rescore(database, monkeypatch):
    import afterword_engine.main as engine_main
    from afterword_engine.digest import _candidate_rows as digest_candidate_rows, digest_config

    headers = authenticated_headers()
    client = TestClient(app, headers=headers)

    eager_rescore_calls: list[int] = []
    orig_schedule = engine_main.schedule_eager_rescore_if_needed

    def track_eager_rescore(connection=None):
        eager_rescore_calls.append(1)
        return orig_schedule(connection=connection)

    monkeypatch.setattr(
        engine_main, "schedule_eager_rescore_if_needed", track_eager_rescore
    )

    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected'")
        enabled_src_id = int(
            con.execute(
                "SELECT id FROM sources WHERE is_default=1 ORDER BY id LIMIT 1"
            ).fetchone()[0]
        )
        disabled_src_id = int(
            con.execute(
                "INSERT INTO sources(name, url, kind, enabled, filters) "
                "VALUES('Paused Source', 'https://93.184.216.34/paused.xml', 'rss', 0, '{}')"
            ).lastrowid
        )
        con.execute("UPDATE settings SET value='local' WHERE key='embedding_backend'")
        con.execute("UPDATE settings SET value='hashing-768' WHERE key='embedding_model'")

        # Scenario A: Restoring a dismissed (rejected) edition beside an older maybe_later sibling
        # and a higher-quality unscored hidden duplicate (single feedback + undo).
        older_sib_id = _insert_accepted_candidate(
            con,
            title="Gilead (Audio)",
            author="Marilynne Robinson",
            score=80.0,
            status="maybe_later",
            source_id=enabled_src_id,
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted', quality_score=0.80, "
            "provider='openlibrary', work_id='/works/OLGILEAD1W', openlibrary_work_id='/works/OLGILEAD1W', "
            "audit_version='candidate-quality-v6' WHERE candidate_id=?",
            (older_sib_id,),
        )
        con.execute(
            "INSERT INTO feedback(candidate_id, action, previous_status) VALUES(?, 'maybe_later', 'recommended')",
            (older_sib_id,),
        )

        dismissed_ed_id = _insert_accepted_candidate(
            con,
            title="Gilead (Paperback)",
            author="Marilynne Robinson",
            score=85.0,
            status="recommended",
            source_id=enabled_src_id,
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted', quality_score=0.82, "
            "provider='openlibrary', work_id='/works/OLGILEAD1W', openlibrary_work_id='/works/OLGILEAD1W', "
            "audit_version='candidate-quality-v6' WHERE candidate_id=?",
            (dismissed_ed_id,),
        )

        # Scenario B: Bulk restore of a maybe_later edition beside a higher-quality unscored hidden duplicate.
        bulk_dismissed_id = _insert_accepted_candidate(
            con,
            title="Housekeeping (Reprint)",
            author="Marilynne Robinson",
            score=84.0,
            status="recommended",
            source_id=enabled_src_id,
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted', quality_score=0.81, "
            "provider='openlibrary', work_id='/works/OLHOUSE1W', openlibrary_work_id='/works/OLHOUSE1W', "
            "audit_version='candidate-quality-v6' WHERE candidate_id=?",
            (bulk_dismissed_id,),
        )
    asyncio.run(score_all())
    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected' WHERE id=?", (dismissed_ed_id,))
        con.execute(
            "INSERT INTO feedback(candidate_id, action, previous_status) VALUES(?, 'reject', 'recommended')",
            (dismissed_ed_id,),
        )
        con.execute("UPDATE candidates SET status='maybe_later' WHERE id=?", (bulk_dismissed_id,))
        con.execute(
            "INSERT INTO feedback(candidate_id, action, previous_status) VALUES(?, 'maybe_later', 'recommended')",
            (bulk_dismissed_id,),
        )

        superior_hidden_id = _insert_accepted_candidate(
            con,
            title="Gilead",
            author="Marilynne Robinson",
            score=92.0,
            status="hidden",
            source_id=enabled_src_id,
        )
        con.execute(
            "UPDATE candidates SET cover_url='https://example.com/gilead.jpg', score_batch_id=NULL WHERE id=?",
            (superior_hidden_id,),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted', quality_score=0.97, "
            "provider='openlibrary', work_id='/works/OLGILEAD1W', openlibrary_work_id='/works/OLGILEAD1W', "
            "flags_json='[\"duplicate_identity\"]', audit_version='candidate-quality-v6' WHERE candidate_id=?",
            (superior_hidden_id,),
        )

        bulk_superior_hidden_id = _insert_accepted_candidate(
            con,
            title="Housekeeping",
            author="Marilynne Robinson",
            score=93.0,
            status="hidden",
            source_id=enabled_src_id,
        )
        con.execute(
            "UPDATE candidates SET cover_url='https://example.com/housekeeping.jpg', score_batch_id=NULL WHERE id=?",
            (bulk_superior_hidden_id,),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted', quality_score=0.96, "
            "provider='openlibrary', work_id='/works/OLHOUSE1W', openlibrary_work_id='/works/OLHOUSE1W', "
            "flags_json='[\"duplicate_identity\"]', audit_version='candidate-quality-v6' WHERE candidate_id=?",
            (bulk_superior_hidden_id,),
        )

        # Scenario C: Removing a shortlisted card from a disabled source sets it to 'new',
        # promotes an eligible hidden sibling on an enabled source despite an older maybe_later sibling,
        # schedules eager rescoring, and supports undo.
        paused_older_sib_id = _insert_accepted_candidate(
            con,
            title="Wolf Hall (Audio)",
            author="Hilary Mantel",
            score=79.0,
            status="maybe_later",
            source_id=enabled_src_id,
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted', quality_score=0.79, "
            "provider='openlibrary', work_id='/works/OLWOLF1W', openlibrary_work_id='/works/OLWOLF1W', "
            "audit_version='candidate-quality-v6' WHERE candidate_id=?",
            (paused_older_sib_id,),
        )
        con.execute(
            "INSERT INTO feedback(candidate_id, action, previous_status) VALUES(?, 'maybe_later', 'recommended')",
            (paused_older_sib_id,),
        )

        paused_saved_id = _insert_accepted_candidate(
            con,
            title="Wolf Hall (Paused Feed Edition)",
            author="Hilary Mantel",
            score=86.0,
            status="saved",
            source_id=disabled_src_id,
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted', quality_score=0.88, "
            "provider='openlibrary', work_id='/works/OLWOLF1W', openlibrary_work_id='/works/OLWOLF1W', "
            "audit_version='candidate-quality-v6' WHERE candidate_id=?",
            (paused_saved_id,),
        )

        paused_enabled_hidden_id = _insert_accepted_candidate(
            con,
            title="Wolf Hall",
            author="Hilary Mantel",
            score=91.0,
            status="hidden",
            source_id=enabled_src_id,
        )
        con.execute(
            "UPDATE candidates SET score_batch_id=NULL WHERE id=?",
            (paused_enabled_hidden_id,),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted', quality_score=0.95, "
            "provider='openlibrary', work_id='/works/OLWOLF1W', openlibrary_work_id='/works/OLWOLF1W', "
            "flags_json='[\"shortlisted_overlap\"]', audit_version='candidate-quality-v6' WHERE candidate_id=?",
            (paused_enabled_hidden_id,),
        )

        standalone_paused_saved_id = _insert_accepted_candidate(
            con,
            title="Bring Up the Bodies",
            author="Hilary Mantel",
            score=88.0,
            status="saved",
            source_id=disabled_src_id,
        )

        # Unaudited shortlisted card on disabled source stays in status='new' in DB while
        # active_decision_identity_index keeps its restore active over an older maybe_later sibling
        # and promotes its accepted enabled-source hidden sibling!
        pending_older_sib_id = _insert_accepted_candidate(
            con,
            title="The Mirror & the Light (Audio)",
            author="Hilary Mantel",
            score=78.0,
            status="maybe_later",
            source_id=enabled_src_id,
        )
        con.execute(
            "INSERT INTO feedback(candidate_id, action, previous_status) VALUES(?, 'maybe_later', 'recommended')",
            (pending_older_sib_id,),
        )
        paused_pending_saved_id = _insert_accepted_candidate(
            con,
            title="The Mirror & the Light",
            author="Hilary Mantel",
            score=85.0,
            status="saved",
            source_id=disabled_src_id,
            quality_status="pending",
        )
        paused_pending_hidden_sib_id = _insert_accepted_candidate(
            con,
            title="The Mirror & the Light (Hardcover)",
            author="Hilary Mantel",
            score=90.0,
            status="hidden",
            source_id=enabled_src_id,
        )
        con.execute(
            "UPDATE candidates SET score_batch_id=NULL WHERE id=?",
            (paused_pending_hidden_sib_id,),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted', quality_score=0.94, "
            "flags_json='[\"shortlisted_overlap\"]', audit_version='candidate-quality-v6' WHERE candidate_id=?",
            (paused_pending_hidden_sib_id,),
        )

    # Verify Scenario A: single restore promotes superior_hidden_id, hides dismissed_ed_id as duplicate_identity,
    # exposes superior_hidden_id in Discover + digest, schedules eager rescore, and allows undo without 409.
    eager_rescore_calls.clear()
    res_restore = client.post(
        f"/api/recommendations/{dismissed_ed_id}/feedback",
        json={"action": "restore"},
    )
    assert res_restore.status_code == 200
    restore_decision_id = int(res_restore.json()["decision_id"])
    assert len(eager_rescore_calls) == 1

    assert row("SELECT status FROM candidates WHERE id=?", (dismissed_ed_id,))["status"] == "hidden"
    assert json.loads(
        row("SELECT flags_json FROM candidate_quality WHERE candidate_id=?", (dismissed_ed_id,))["flags_json"]
    ) == ["duplicate_identity"]
    assert row("SELECT status FROM candidates WHERE id=?", (superior_hidden_id,))["status"] == "recommended"

    discover_ids = {
        item["id"]
        for item in client.get("/api/recommendations?status=recommended").json()
    }
    assert superior_hidden_id in discover_ids
    digest_ids = {
        int(item["id"])
        for item in digest_candidate_rows(digest_config(), include_seen=True)
    }
    assert superior_hidden_id in digest_ids

    res_undo = client.post(
        f"/api/recommendations/{dismissed_ed_id}/undo",
        json={"decision_id": restore_decision_id},
    )
    assert res_undo.status_code == 200
    assert res_undo.json()["status"] == "rejected"
    assert row("SELECT status FROM candidates WHERE id=?", (dismissed_ed_id,))["status"] == "rejected"
    assert json.loads(
        row("SELECT flags_json FROM candidate_quality WHERE candidate_id=?", (dismissed_ed_id,))["flags_json"]
    ) == []
    assert superior_hidden_id not in {
        item["id"]
        for item in client.get("/api/recommendations?status=recommended").json()
    }
    assert superior_hidden_id not in {
        int(item["id"])
        for item in digest_candidate_rows(digest_config(), include_seen=True)
    }

    # Verify Scenario B: bulk restore promotes bulk_superior_hidden_id, schedules eager rescore, and allows bulk-undo.
    eager_rescore_calls.clear()
    res_bulk = client.post(
        "/api/recommendations/bulk-feedback",
        json={"action": "restore", "ids": [bulk_dismissed_id]},
    )
    assert res_bulk.status_code == 200
    assert len(eager_rescore_calls) == 1
    assert row("SELECT status FROM candidates WHERE id=?", (bulk_dismissed_id,))["status"] == "hidden"
    assert row("SELECT status FROM candidates WHERE id=?", (bulk_superior_hidden_id,))["status"] == "recommended"
    int(res_bulk.json()["decisions"][0]["decision_id"])

    res_bulk_undo = client.post(
        "/api/recommendations/bulk-undo",
        json={"decisions": res_bulk.json()["decisions"]},
    )
    assert res_bulk_undo.status_code == 200
    assert row("SELECT status FROM candidates WHERE id=?", (bulk_dismissed_id,))["status"] == "maybe_later"
    assert json.loads(
        row("SELECT flags_json FROM candidate_quality WHERE candidate_id=?", (bulk_dismissed_id,))["flags_json"]
    ) == []

    # Verify Scenario C: removing shortlisted card on disabled source sets it to 'new' and promotes hidden sibling.
    eager_rescore_calls.clear()
    res_paused = client.post(
        f"/api/recommendations/{paused_saved_id}/feedback",
        json={"action": "restore"},
    )
    assert res_paused.status_code == 200
    assert res_paused.json()["status"] == "new"
    paused_decision_id = int(res_paused.json()["decision_id"])
    assert len(eager_rescore_calls) == 1

    assert row("SELECT status FROM candidates WHERE id=?", (paused_saved_id,))["status"] == "hidden"
    assert json.loads(
        row("SELECT flags_json FROM candidate_quality WHERE candidate_id=?", (paused_saved_id,))["flags_json"]
    ) == ["duplicate_identity"]
    assert row("SELECT status FROM candidates WHERE id=?", (paused_enabled_hidden_id,))["status"] == "recommended"
    assert paused_enabled_hidden_id in {
        item["id"]
        for item in client.get("/api/recommendations?status=recommended").json()
    }
    assert paused_enabled_hidden_id in {
        int(item["id"])
        for item in digest_candidate_rows(digest_config(), include_seen=True)
    }

    res_paused_undo = client.post(
        f"/api/recommendations/{paused_saved_id}/undo",
        json={"decision_id": paused_decision_id},
    )
    assert res_paused_undo.status_code == 200
    assert res_paused_undo.json()["status"] == "saved"
    assert json.loads(
        row("SELECT flags_json FROM candidate_quality WHERE candidate_id=?", (paused_saved_id,))["flags_json"]
    ) == []
    assert row("SELECT status FROM candidates WHERE id=?", (paused_enabled_hidden_id,))["status"] == "hidden"
    assert json.loads(
        row("SELECT flags_json FROM candidate_quality WHERE candidate_id=?", (paused_enabled_hidden_id,))["flags_json"]
    ) == ["shortlisted_overlap"]

    # Unaudited shortlisted card on disabled source stays in status='new' in DB while promoting its hidden sibling.
    res_paused_pending = client.post(
        f"/api/recommendations/{paused_pending_saved_id}/feedback",
        json={"action": "restore"},
    )
    assert res_paused_pending.status_code == 200
    assert res_paused_pending.json()["status"] == "new"
    assert row("SELECT status FROM candidates WHERE id=?", (paused_pending_saved_id,))["status"] == "new"
    assert row("SELECT status FROM candidates WHERE id=?", (paused_pending_hidden_sib_id,))["status"] == "recommended"
    assert paused_pending_hidden_sib_id in {
        item["id"]
        for item in client.get("/api/recommendations?status=recommended").json()
    }
    assert paused_pending_hidden_sib_id in {
        int(item["id"])
        for item in digest_candidate_rows(digest_config(), include_seen=True)
    }

    # Standalone shortlisted card on disabled source remains 'new' without promoting anything and undoes cleanly.
    res_standalone = client.post(
        f"/api/recommendations/{standalone_paused_saved_id}/feedback",
        json={"action": "restore"},
    )
    assert res_standalone.status_code == 200
    assert res_standalone.json()["status"] == "new"
    assert row("SELECT status FROM candidates WHERE id=?", (standalone_paused_saved_id,))["status"] == "new"
    res_standalone_undo = client.post(
        f"/api/recommendations/{standalone_paused_saved_id}/undo",
        json={"decision_id": int(res_standalone.json()["decision_id"])},
    )
    assert res_standalone_undo.status_code == 200
    assert res_standalone_undo.json()["status"] == "saved"


@pytest.mark.parametrize("explicit_discover_target", [True, False])
def test_delete_reading_history_discover_keeps_active_passed_and_deferred_decisions_suppressed(
    database, explicit_discover_target
):
    from afterword_engine.quality import active_decision_identity_index, reconcile_hidden_candidates

    headers = authenticated_headers()
    client = TestClient(app, headers=headers)

    with transaction() as con:
        # 1. Hidden candidate (with stale read_overlap) sharing work identity with an active rejected sibling.
        rejected_sibling_cid = _insert_accepted_candidate(
            con,
            title="The Sunken Atlas",
            author="Clara Vance",
            score=84.0,
            status="recommended",
        )
        hidden_overlap_cid = _insert_accepted_candidate(
            con,
            title="The Sunken Atlas (Paperback)",
            author="Clara Vance",
            score=86.0,
            status="hidden",
        )
        con.execute(
            "UPDATE candidate_quality SET flags_json='[\"read_overlap\"]' WHERE candidate_id=?",
            (hidden_overlap_cid,),
        )
        rejected_read_id = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,source) VALUES('The Sunken Atlas','Clara Vance',4,'manual')"
            ).lastrowid
        )

        # 2. Read candidate (with stale read_overlap) sharing work identity with an active maybe_later sibling.
        deferred_sibling_cid = _insert_accepted_candidate(
            con,
            title="Lanterns Over Kestrel",
            author="Owen Mercer",
            score=82.0,
            status="recommended",
        )
        read_overlap_cid = _insert_accepted_candidate(
            con,
            title="Lanterns Over Kestrel (Hardcover)",
            author="Owen Mercer",
            score=88.0,
            status="read",
        )
        con.execute(
            "UPDATE candidate_quality SET flags_json='[\"read_overlap\"]' WHERE candidate_id=?",
            (read_overlap_cid,),
        )
        deferred_read_id = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,source) VALUES('Lanterns Over Kestrel','Owen Mercer',5,'manual')"
            ).lastrowid
        )

        # 3. Unaffected read candidate with no active sibling decision.
        unaffected_cid = _insert_accepted_candidate(
            con,
            title="Saltwind Almanac",
            author="Nadia Brooks",
            score=89.0,
            status="read",
        )
        con.execute(
            "UPDATE candidate_quality SET flags_json='[\"read_overlap\"]' WHERE candidate_id=?",
            (unaffected_cid,),
        )
        unaffected_read_id = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,source) VALUES('Saltwind Almanac','Nadia Brooks',4,'manual')"
            ).lastrowid
        )

    assert (
        client.post(
            f"/api/recommendations/{rejected_sibling_cid}/feedback",
            json={"action": "reject"},
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/recommendations/{deferred_sibling_cid}/feedback",
            json={"action": "maybe_later", "defer_until": "2199-01-01"},
        ).status_code
        == 200
    )

    def _delete_read(read_id: int):
        if explicit_discover_target:
            return client.request(
                "DELETE",
                f"/api/reading-history/{read_id}",
                json={"target_status": "discover"},
            )
        return client.delete(f"/api/reading-history/{read_id}")

    # Case 1: hidden candidate with rejected sibling stays hidden, no restore feedback, stale flag cleared.
    res_hidden = _delete_read(rejected_read_id)
    assert res_hidden.status_code == 200
    assert res_hidden.json()["restored_candidates"] == []
    assert row("SELECT status FROM candidates WHERE id=?", (hidden_overlap_cid,))["status"] == "hidden"
    assert row("SELECT status FROM candidates WHERE id=?", (rejected_sibling_cid,))["status"] == "rejected"
    assert json.loads(
        row("SELECT flags_json FROM candidate_quality WHERE candidate_id=?", (hidden_overlap_cid,))[
            "flags_json"
        ]
    ) == []
    assert (
        row(
            "SELECT COUNT(*) count FROM feedback WHERE candidate_id=? AND action='restore'",
            (hidden_overlap_cid,),
        )["count"]
        == 0
    )

    # Case 2: read candidate with maybe_later sibling becomes hidden, reported in updated_candidate_ids,
    # excluded from restored_candidates, no restore feedback, stale flag cleared.
    res_deferred = _delete_read(deferred_read_id)
    assert res_deferred.status_code == 200
    assert res_deferred.json()["restored_candidates"] == []
    assert read_overlap_cid in res_deferred.json()["updated_candidate_ids"]
    assert row("SELECT status FROM candidates WHERE id=?", (read_overlap_cid,))["status"] == "hidden"
    assert row("SELECT status FROM candidates WHERE id=?", (deferred_sibling_cid,))["status"] == "maybe_later"
    assert json.loads(
        row("SELECT flags_json FROM candidate_quality WHERE candidate_id=?", (read_overlap_cid,))[
            "flags_json"
        ]
    ) == []
    assert (
        row(
            "SELECT COUNT(*) count FROM feedback WHERE candidate_id=? AND action='restore'",
            (read_overlap_cid,),
        )["count"]
        == 0
    )

    # Active decision index must still suppress both dismissed/deferred works, and subsequent
    # reconciliation must keep both out of Discover.
    with transaction() as con:
        decision_index = active_decision_identity_index(con)
        assert decision_index.matches({"title": "The Sunken Atlas", "author": "Clara Vance"})
        assert decision_index.matches({"title": "Lanterns Over Kestrel", "author": "Owen Mercer"})
        reconcile_hidden_candidates(con, candidate_ids=[hidden_overlap_cid, read_overlap_cid])

    assert row("SELECT status FROM candidates WHERE id=?", (hidden_overlap_cid,))["status"] == "hidden"
    assert row("SELECT status FROM candidates WHERE id=?", (read_overlap_cid,))["status"] == "hidden"

    # Case 3: unaffected candidate with no active decision restores normally to Discover with restore feedback.
    res_unaffected = _delete_read(unaffected_read_id)
    assert res_unaffected.status_code == 200
    assert res_unaffected.json()["restored_candidates"] == [
        {"id": unaffected_cid, "status": "recommended"}
    ]
    assert row("SELECT status FROM candidates WHERE id=?", (unaffected_cid,))["status"] == "recommended"
    assert json.loads(
        row("SELECT flags_json FROM candidate_quality WHERE candidate_id=?", (unaffected_cid,))[
            "flags_json"
        ]
    ) == []
    unaffected_fb = row(
        "SELECT action, previous_status FROM feedback WHERE candidate_id=? ORDER BY id DESC LIMIT 1",
        (unaffected_cid,),
    )
    assert unaffected_fb["action"] == "restore"
    assert unaffected_fb["previous_status"] == "read"

    discover_ids = {
        item["id"] for item in client.get("/api/recommendations?status=recommended").json()
    }
    assert unaffected_cid in discover_ids
    assert hidden_overlap_cid not in discover_ids
    assert read_overlap_cid not in discover_ids


def test_csv_import_and_removal_enforces_active_shelf_suppression_and_restoration(
    database,
) -> None:
    from afterword_engine.ingestion import import_csv
    from afterword_engine.main import recommendation_list, tracked_recommendations

    with transaction() as con:
        src_id = int(
            con.execute(
                "INSERT INTO sources(name,url,kind,enabled) VALUES('Shelf Import Source','https://example.com/shelf-import','rss',1) RETURNING id"
            ).fetchone()[0]
        )
        dune_cid = _insert_accepted_candidate(
            con,
            title="Dune",
            author="Frank Herbert",
            score=92.0,
            status="recommended",
            source_id=src_id,
        )
        hyperion_cid = _insert_accepted_candidate(
            con,
            title="Hyperion",
            author="Dan Simmons",
            score=88.0,
            status="new",
            source_id=src_id,
        )
        left_hand_cid = _insert_accepted_candidate(
            con,
            title="The Left Hand of Darkness",
            author="Ursula K. Le Guin",
            score=85.0,
            status="recommended",
            source_id=src_id,
        )
        saved_cid = _insert_accepted_candidate(
            con,
            title="Piranesi",
            author="Susanna Clarke",
            score=82.0,
            status="saved",
            source_id=src_id,
        )
        imported_cid = _insert_accepted_candidate(
            con,
            title="Jonathan Strange & Mr Norrell",
            author="Susanna Clarke",
            score=81.0,
            status="imported",
            source_id=src_id,
        )
        rejected_cid = _insert_accepted_candidate(
            con,
            title="Neuromancer",
            author="William Gibson",
            score=78.0,
            status="rejected",
            source_id=src_id,
        )
        con.execute(
            "INSERT INTO feedback(candidate_id,action,previous_status) VALUES(?,?,?)",
            (rejected_cid, "reject", "recommended"),
        )
        for cid in (
            dune_cid,
            hyperion_cid,
            left_hand_cid,
            saved_cid,
            imported_cid,
            rejected_cid,
        ):
            con.execute(
                "INSERT OR IGNORE INTO candidate_sources(candidate_id,source_id,source_url) VALUES(?,?,?)",
                (cid, src_id, f"https://example.com/shelf-import/{cid}"),
            )

    csv_with_shelves = (
        "Title,Author,My Rating,Exclusive Shelf,Date Read\n"
        "Dune,Frank Herbert,0,currently-reading,\n"
        "Hyperion,Dan Simmons,0,did-not-finish,\n"
        "The Left Hand of Darkness,Ursula K. Le Guin,0,to-read,\n"
        "Piranesi,Susanna Clarke,0,currently-reading,\n"
        "Jonathan Strange & Mr Norrell,Susanna Clarke,0,did-not-finish,\n"
        "Neuromancer,William Gibson,0,currently-reading,\n"
    )
    import_csv(csv_with_shelves.encode("utf-8"))

    assert row("SELECT status FROM candidates WHERE id=?", (dune_cid,))["status"] == "hidden"
    assert row("SELECT status FROM candidates WHERE id=?", (hyperion_cid,))["status"] == "hidden"
    assert row("SELECT status FROM candidates WHERE id=?", (left_hand_cid,))["status"] == "recommended"
    assert row("SELECT status FROM candidates WHERE id=?", (saved_cid,))["status"] == "saved"
    assert row("SELECT status FROM candidates WHERE id=?", (imported_cid,))["status"] == "imported"
    assert row("SELECT status FROM candidates WHERE id=?", (rejected_cid,))["status"] == "rejected"

    for hidden_cid in (dune_cid, hyperion_cid):
        flags = json.loads(
            row("SELECT flags_json FROM candidate_quality WHERE candidate_id=?", (hidden_cid,))[
                "flags_json"
            ]
        )
        assert "read_overlap" not in flags
        assert "shortlisted_overlap" not in flags

    discover_ids = {item["id"] for item in recommendation_list(status="recommended")}
    assert dune_cid not in discover_ids
    assert hyperion_cid not in discover_ids
    assert left_hand_cid in discover_ids

    tracked_items, _ = tracked_recommendations(status="recommended", track=False)
    tracked_ids = {item["id"] for item in tracked_items}
    assert dune_cid not in tracked_ids
    assert hyperion_cid not in tracked_ids
    assert left_hand_cid in tracked_ids

    shortlist_ids = {
        item["id"] for item in recommendation_list(status="saved", include_imported=True)
    }
    assert saved_cid in shortlist_ids
    assert imported_cid in shortlist_ids

    decision_ids = {item["id"] for item in recommendation_list(status="decisions")}
    assert rejected_cid in decision_ids

    # Removing Dune and Hyperion from currently-reading / did-not-finish restores them via purge_deleted_shelf_evidence.
    csv_removed = (
        "Title,Author,My Rating,Exclusive Shelf,Date Read\n"
        "The Left Hand of Darkness,Ursula K. Le Guin,0,to-read,\n"
    )
    import_csv(csv_removed.encode("utf-8"))

    assert row("SELECT status FROM candidates WHERE id=?", (dune_cid,))["status"] == "new"
    assert row("SELECT status FROM candidates WHERE id=?", (hyperion_cid,))["status"] == "new"


def test_goodreads_rss_shelf_sync_hides_active_candidates_and_restores_on_removal(
    database,
) -> None:
    from afterword_engine.ingestion import _apply_goodreads_shelves

    with transaction() as con:
        src_id = int(
            con.execute(
                "INSERT INTO sources(name,url,kind,enabled) VALUES('RSS Shelf Source','https://example.com/rss-shelf','rss',1) RETURNING id"
            ).fetchone()[0]
        )
        rec_cid = _insert_accepted_candidate(
            con,
            title="Solaris",
            author="Stanislaw Lem",
            score=90.0,
            status="recommended",
            source_id=src_id,
        )
        new_cid = _insert_accepted_candidate(
            con,
            title="Rendezvous with Rama",
            author="Arthur C. Clarke",
            score=86.0,
            status="new",
            source_id=src_id,
        )
        for cid in (rec_cid, new_cid):
            con.execute(
                "INSERT OR IGNORE INTO candidate_sources(candidate_id,source_id,source_url) VALUES(?,?,?)",
                (cid, src_id, f"https://example.com/rss-shelf/{cid}"),
            )

    _apply_goodreads_shelves(
        {
            "currently-reading": [
                ("currently-reading", "Solaris", "Stanislaw Lem", "", None)
            ],
            "did-not-finish": [
                ("did-not-finish", "Rendezvous with Rama", "Arthur C. Clarke", "", None)
            ],
        },
        shelves=("currently-reading", "did-not-finish"),
    )

    assert row("SELECT status FROM candidates WHERE id=?", (rec_cid,))["status"] == "hidden"
    assert row("SELECT status FROM candidates WHERE id=?", (new_cid,))["status"] == "hidden"
    for cid in (rec_cid, new_cid):
        flags = json.loads(
            row("SELECT flags_json FROM candidate_quality WHERE candidate_id=?", (cid,))[
                "flags_json"
            ]
        )
        assert "read_overlap" not in flags
        assert "shortlisted_overlap" not in flags

    _apply_goodreads_shelves(
        {"currently-reading": [], "did-not-finish": []},
        shelves=("currently-reading", "did-not-finish"),
    )
    assert row("SELECT status FROM candidates WHERE id=?", (rec_cid,))["status"] == "new"
    assert row("SELECT status FROM candidates WHERE id=?", (new_cid,))["status"] == "new"


def test_reconcile_hidden_candidates_hides_active_shelf_matches_without_existing_hidden(
    database,
) -> None:
    from afterword_engine.quality import reconcile_hidden_candidates

    with transaction() as con:
        src_id = int(
            con.execute(
                "INSERT INTO sources(name,url,kind,enabled) VALUES('Reconcile Shelf Source','https://example.com/reconcile-shelf','rss',1) RETURNING id"
            ).fetchone()[0]
        )
        rec_cid = _insert_accepted_candidate(
            con,
            title="A Fire Upon the Deep",
            author="Vernor Vinge",
            score=91.0,
            status="recommended",
            source_id=src_id,
        )
        new_cid = _insert_accepted_candidate(
            con,
            title="A Deepness in the Sky",
            author="Vernor Vinge",
            score=89.0,
            status="new",
            source_id=src_id,
        )
        keep_cid = _insert_accepted_candidate(
            con,
            title="Rainbows End",
            author="Vernor Vinge",
            score=84.0,
            status="recommended",
            source_id=src_id,
        )
        for cid in (rec_cid, new_cid, keep_cid):
            con.execute(
                "INSERT OR IGNORE INTO candidate_sources(candidate_id,source_id,source_url) VALUES(?,?,?)",
                (cid, src_id, f"https://example.com/reconcile-shelf/{cid}"),
            )
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf,source,title,author) "
            "VALUES('currently-reading','goodreads_csv','A Fire Upon the Deep','Vernor Vinge')"
        )
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf,source,title,author) "
            "VALUES('did-not-finish','storygraph_csv','A Deepness in the Sky','Vernor Vinge')"
        )
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf,source,title,author) "
            "VALUES('to-read','goodreads_csv','Rainbows End','Vernor Vinge')"
        )

        changed_first = reconcile_hidden_candidates(con)
        changed_second = reconcile_hidden_candidates(con)

    assert changed_first == 2
    assert changed_second == 0
    assert row("SELECT status FROM candidates WHERE id=?", (rec_cid,))["status"] == "hidden"
    assert row("SELECT status FROM candidates WHERE id=?", (new_cid,))["status"] == "hidden"
    assert row("SELECT status FROM candidates WHERE id=?", (keep_cid,))["status"] == "recommended"
    for cid in (rec_cid, new_cid):
        flags = json.loads(
            row("SELECT flags_json FROM candidate_quality WHERE candidate_id=?", (cid,))[
                "flags_json"
            ]
        )
        assert "read_overlap" not in flags
        assert "shortlisted_overlap" not in flags


def test_serving_filters_preexisting_shelf_rows_and_queries_once_with_recommended_limit(
    database,
    monkeypatch,
) -> None:
    import afterword_engine.main as main_module
    from afterword_engine.main import recommendation_list, tracked_recommendations

    with transaction() as con:
        src_id = int(
            con.execute(
                "INSERT INTO sources(name,url,kind,enabled) VALUES('Preexisting Shelf Source','https://example.com/preexisting-shelf','rss',1) RETURNING id"
            ).fetchone()[0]
        )
        cr_rec_cid = _insert_accepted_candidate(
            con,
            title="The Dispossessed",
            author="Ursula K. Le Guin",
            score=94.0,
            status="recommended",
            source_id=src_id,
        )
        dnf_new_cid = _insert_accepted_candidate(
            con,
            title="The Lathe of Heaven",
            author="Ursula K. Le Guin",
            score=90.0,
            status="new",
            source_id=src_id,
        )
        visible_rec_cid = _insert_accepted_candidate(
            con,
            title="A Wizard of Earthsea",
            author="Ursula K. Le Guin",
            score=87.0,
            status="recommended",
            source_id=src_id,
        )
        saved_cid = _insert_accepted_candidate(
            con,
            title="The Tombs of Atuan",
            author="Ursula K. Le Guin",
            score=83.0,
            status="saved",
            source_id=src_id,
        )
        imported_cid = _insert_accepted_candidate(
            con,
            title="The Farthest Shore",
            author="Ursula K. Le Guin",
            score=82.0,
            status="imported",
            source_id=src_id,
        )
        rejected_cid = _insert_accepted_candidate(
            con,
            title="Tehanu",
            author="Ursula K. Le Guin",
            score=80.0,
            status="rejected",
            source_id=src_id,
        )
        con.execute(
            "INSERT INTO feedback(candidate_id,action,previous_status) VALUES(?,?,?)",
            (rejected_cid, "reject", "recommended"),
        )
        for cid in (
            cr_rec_cid,
            dnf_new_cid,
            visible_rec_cid,
            saved_cid,
            imported_cid,
            rejected_cid,
        ):
            con.execute(
                "INSERT OR IGNORE INTO candidate_sources(candidate_id,source_id,source_url) VALUES(?,?,?)",
                (cid, src_id, f"https://example.com/preexisting-shelf/{cid}"),
            )
        # Pre-existing shelf rows inserted directly without running reconciliation or score_all.
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf,source,title,author) "
            "VALUES('currently-reading','goodreads_csv','The Dispossessed','Ursula K. Le Guin')"
        )
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf,source,title,author) "
            "VALUES('did-not-finish','storygraph_csv','The Lathe of Heaven','Ursula K. Le Guin')"
        )
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf,source,title,author) "
            "VALUES('currently-reading','goodreads_csv','The Tombs of Atuan','Ursula K. Le Guin')"
        )
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf,source,title,author) "
            "VALUES('did-not-finish','goodreads_csv','The Farthest Shore','Ursula K. Le Guin')"
        )
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf,source,title,author) "
            "VALUES('currently-reading','goodreads_csv','Tehanu','Ursula K. Le Guin')"
        )

    calls = 0
    original_loader = main_module.suppressed_shelf_identity_index

    def counting_loader(connection=None):
        nonlocal calls
        calls += 1
        return original_loader(connection)

    monkeypatch.setattr(main_module, "suppressed_shelf_identity_index", counting_loader)

    split_items = recommendation_list(recommended_limit=10, include_imported=True)
    assert calls == 1
    split_ids = {item["id"] for item in split_items}
    assert cr_rec_cid not in split_ids
    assert dnf_new_cid not in split_ids
    assert visible_rec_cid in split_ids
    assert saved_cid in split_ids
    assert imported_cid in split_ids

    tracked_items, _ = tracked_recommendations(status="recommended", track=False)
    tracked_ids = {item["id"] for item in tracked_items}
    assert cr_rec_cid not in tracked_ids
    assert dnf_new_cid not in tracked_ids
    assert visible_rec_cid in tracked_ids

    calls = 0
    shortlist_items = recommendation_list(status="saved", include_imported=True)
    assert calls == 0
    assert {item["id"] for item in shortlist_items} == {saved_cid, imported_cid}

    calls = 0
    decision_items = recommendation_list(status="decisions")
    assert calls == 0
    assert {item["id"] for item in decision_items} == {rejected_cid}


def test_suppressed_shelf_identity_index_handles_missing_table() -> None:
    import sqlite3

    from afterword_engine.quality import suppressed_shelf_identity_index

    con = sqlite3.connect(":memory:")
    try:
        index = suppressed_shelf_identity_index(con)
        assert not index.matches({"title": "Dune", "author": "Frank Herbert"})
    finally:
        con.close()

