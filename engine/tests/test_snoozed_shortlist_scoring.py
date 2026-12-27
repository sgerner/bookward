"""Snoozing a shortlist item preserves its scoring and read attribution."""
import asyncio
from datetime import UTC, datetime

import pytest

from afterword_engine import learning, scoring
from afterword_engine.database import initialize, row, transaction, wake_due_deferrals
from afterword_engine.learning import create_recommendation_run, record_event_in_connection


@pytest.fixture
def database():
    initialize(seed_demo=False)
    learning._CANDIDATE_IDENTITY_CACHE.clear()
    yield
    learning._CANDIDATE_IDENTITY_CACHE.clear()


def _candidate(con, title, status, *, source, return_status=None, score=50, quality="pending"):
    cid = int(con.execute(
        "INSERT INTO candidates(title,author,normalized_key,status,score,source_id,defer_return_status) "
        "VALUES(?,?,?,?,?,?,?)",
        (title, "Writer", f"test-{title}-{status}-{return_status}-{score}", status, score, source, return_status),
    ).lastrowid)
    con.execute("UPDATE candidate_quality SET quality_status=? WHERE candidate_id=?", (quality, cid))
    return cid


def test_snoozed_shortlist_preserves_scoring_eligibility(database):
    with transaction() as con:
        disabled = int(con.execute(
            "INSERT INTO sources(name,url,kind,enabled) VALUES('Disabled','https://example.test/disabled','web',0)"
        ).lastrowid)
        enabled = int(con.execute(
            "INSERT INTO sources(name,url,kind,enabled) VALUES('Enabled','https://example.test/enabled','web',1)"
        ).lastrowid)
        expected = {
            _candidate(con, "Saved", "saved", source=disabled),
            _candidate(con, "Imported", "imported", source=disabled),
            _candidate(con, "Snoozed Saved", "maybe_later", source=disabled, return_status="saved"),
            _candidate(con, "Snoozed Imported", "maybe_later", source=disabled, return_status="imported"),
            _candidate(con, "Snoozed Accepted", "maybe_later", source=disabled,
                       return_status="saved", quality="accepted"),
            _candidate(con, "Pending Saved", "maybe_later", source=enabled, return_status="saved"),
            _candidate(con, "Usual Maybe", "maybe_later", source=enabled, quality="accepted"),
        }
        excluded = {
            _candidate(con, "Ordinary Disabled", "maybe_later", source=disabled, return_status="recommended"),
            _candidate(con, "Ordinary Pending", "maybe_later", source=enabled),
        }
    stage = scoring._load_scoring_inputs_stage()
    assert stage is not None
    ids = {int(item["id"]) for item in stage[3]}
    assert expected <= ids
    assert not ids & excluded
    with transaction() as con:
        con.execute("INSERT INTO reads(title,author,rating,read_at,source) VALUES('Prior','Reader',5,'2020-01-01','manual_history')")
        con.execute("UPDATE candidates SET defer_until='2000-01-01' WHERE defer_return_status IN ('saved','imported')")
    assert asyncio.run(scoring.score_all("local", "hashing-768")) == len(expected)
    assert all(row("SELECT score_batch_id FROM candidates WHERE id=?", (cid,))["score_batch_id"] for cid in expected)
    assert wake_due_deferrals() == 4
    after = scoring._load_scoring_inputs_stage()
    assert after is not None
    assert {int(item["id"]) for item in after[3]} >= expected


@pytest.mark.parametrize("return_status,expected_first", [("saved", True), ("imported", True), ("recommended", False), (None, False)])
def test_duplicate_read_attribution_preserves_snoozed_shortlist(database, return_status, expected_first):
    with transaction() as con:
        source = int(con.execute(
            "INSERT INTO sources(name,url,kind,enabled) VALUES('Feed','https://example.test/feed','web',1)"
        ).lastrowid)
        first = _candidate(con, "Same Book", "recommended", source=source, score=90, quality="accepted")
        second = _candidate(con, "Same Book", "recommended", source=source, score=70, quality="accepted")
    first_run = create_recommendation_run([{"id": first, "score": 90}])
    second_run = create_recommendation_run([{"id": second, "score": 70}])
    with transaction() as con:
        con.execute("UPDATE recommendation_impressions SET presented_at='2026-01-01T12:00:00+00:00' WHERE run_id IN (?,?)", (first_run, second_run))
        record_event_in_connection(con, event_key="shortlist-save", candidate_id=first,
                                   event_type="librarr_import" if return_status == "imported" else "save",
                                   run_id=first_run, source="ui",
                                   occurred_at="2026-01-02T12:00:00+00:00")
        if not expected_first:
            record_event_in_connection(con, event_key="ordinary-later", candidate_id=first,
                                       event_type="maybe_later", run_id=first_run, source="ui",
                                       occurred_at="2026-01-03T12:00:00+00:00")
        con.execute("UPDATE candidates SET status='maybe_later', defer_return_status=? WHERE id=?", (return_status, first))
        read_id = con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source) VALUES('Same Book','Writer',5,'2026-01-10','goodreads_csv')"
        ).lastrowid
        best, impression = learning.select_best_candidate_for_read_in_connection(
            con, {"id": read_id, "title": "Same Book", "author": "Writer"},
            read_time=datetime(2026, 1, 10, tzinfo=UTC), day_precision=True,
        )
        assert best["id"] == (first if expected_first else second)
        assert impression["run_id"] == (first_run if expected_first else second_run)
    result = learning.attribute_read_outcomes()
    assert result["reads_attributed"] == 1
    event = row("SELECT candidate_id,run_id FROM recommendation_events WHERE event_key=?", (f"read:{read_id:08d}",))
    assert event == {"candidate_id": first if expected_first else second,
                     "run_id": first_run if expected_first else second_run}
