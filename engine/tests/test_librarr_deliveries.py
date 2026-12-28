import asyncio
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from auth_helpers import authenticated_headers

from afterword_engine import librarr_deliveries as deliveries
from afterword_engine.config import settings
from afterword_engine.database import connect, initialize, row, rows, transaction
from afterword_engine.main import (
    _queue_librarr_delivery_check,
    _recover_orphaned_librarr_imports,
    app,
    check_librarr_deliveries,
    private_settings,
    _recommendation_rows,
)
from afterword_engine.secrets import seal

BASE = "http://librarr:5050"
NOW = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)
RESULT = {"title": "A Book", "author": "A Writer", "guid": "https://indexer.test/1"}


@pytest.fixture()
def database(tmp_path):
    settings.db = str(tmp_path / "deliveries.db")
    initialize()
    with transaction() as con:
        con.execute("INSERT INTO settings(key,value,secret) VALUES('librarr_url',?,0)", (BASE,))
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES('librarr_api_key',?,1)",
            (seal("test-key"),),
        )
        con.execute("UPDATE candidates SET status='saved' WHERE id=1")


def _handoff(**overrides):
    return {
        "tracking_id": "abc123",
        "result_title": "A Book",
        "sent_at": (NOW - timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S"),
        **overrides,
    }


def _event(**overrides):
    return {
        "event_type": "torrent_import",
        "title": "A Book",
        "job_id": "abc123",
        "timestamp": "2026-12-26T11:30:00Z",
        **overrides,
    }


def _send(client, result=RESULT, media_type="ebook"):
    return client.post(
        "/api/librarr/download",
        json={"media_type": media_type, "candidate_id": 1, "result": result},
    )


def _mock_state(downloads=(), events=()):
    respx.get(f"{BASE}/api/downloads").mock(
        return_value=httpx.Response(200, json={"downloads": list(downloads)})
    )
    respx.get(f"{BASE}/api/activity").mock(
        return_value=httpx.Response(200, json={"events": list(events)})
    )


def _check():
    return asyncio.run(check_librarr_deliveries(private_settings()))


def _age_handoff(hours):
    with transaction() as con:
        con.execute("UPDATE librarr_imports SET sent_at=datetime('now', ?)", (f"-{hours} hours",))


def _problem():
    with connect() as con:
        return deliveries.fetch_undelivered_by_candidate_ids(con, [1]).get(1)


@pytest.mark.parametrize(
    ("response", "result", "expected"),
    [
        ({"job_id": "JOB1"}, {"info_hash": "ff"}, "job1"),
        ({"nzo_id": "nzo-1"}, {}, "nzo-1"),
        ({"success": True}, {"info_hash": "ABCD"}, "abcd"),
        ({}, {"magnet_url": "magnet:?xt=urn:btih:ABCD12&dn=x"}, "abcd12"),
        ({}, {"title": "Only a title"}, ""),
        (
            {},
            {"magnet_url": "magnet:?xt=urn:btih:MFRGGZDFMZTWQ2LKNNWG23TPOBYXE43U"},
            "6162636465666768696a6b6c6d6e6f7071727374",
        ),
    ],
)
def test_tracking_id_prefers_the_id_librarr_reports(response, result, expected):
    assert deliveries.tracking_id(response, result) == expected


@pytest.mark.parametrize(
    ("handoff", "downloads", "events", "expected"),
    [
        (_handoff(), [], [_event()], "arrived"),
        (_handoff(), [], [_event(job_id="other")], "waiting"),
        # An import from before this request belongs to an earlier one.
        (_handoff(), [], [_event(timestamp="2026-12-25T00:00:00Z")], "waiting"),
        (_handoff(), [], [_event(event_type="search")], "waiting"),
        (_handoff(), [{"job_id": "abc123", "status": "completed"}], [], "arrived"),
        # A finished torrent still has to be imported.
        (_handoff(), [{"hash": "ABC123", "status": "completed"}], [], "waiting"),
        (_handoff(), [{"hash": "abc123", "status": "missingFiles"}], [], "failed"),
        (_handoff(), [{"job_id": "abc123", "status": "retry_wait"}], [], "waiting"),
        (_handoff(), [{"job_id": "abc123", "status": "dead_letter"}], [], "failed"),
        (_handoff(), [{"hash": "abc123", "status": "error"}], [_event()], "arrived"),
        (_handoff(sent_at="2026-12-25 11:00:00"), [], [], "missing"),
        (_handoff(sent_at="2026-12-25 13:00:00"), [], [], "waiting"),
        # AudioBookBay results have no hash, so the title decides.
        (
            _handoff(tracking_id="", result_title="Dune - Frank Herbert [ABB]"),
            [],
            [_event(title="Frank Herbert - Dune")],
            "arrived",
        ),
        (
            _handoff(tracking_id="", result_title="Dune - Frank Herbert [ABB]"),
            [],
            [_event(title="Dune Messiah - Frank Herbert")],
            "waiting",
        ),
        # Without a hash, a day of silence says nothing about the book.
        (
            _handoff(tracking_id="", sent_at="2026-12-25 11:00:00"),
            [],
            [_event(title="A Book (Unabridged)")],
            "waiting",
        ),
        # A reported failure stays when Librarr stops listing it.
        (_handoff(tracking_id="", delivery_status="failed"), [], [], "failed"),
        # A title match that never imports is still reported.
        (
            _handoff(tracking_id="", sent_at="2026-12-25 11:00:00"),
            [{"hash": "ff", "title": "A Book", "status": "downloading"}],
            [],
            "missing",
        ),
    ],
)
def test_resolve_delivery(handoff, downloads, events, expected):
    assert deliveries.resolve_delivery(handoff, downloads, events, now=NOW)[0] == expected


def test_missing_reason_says_when_a_download_is_still_running():
    old = _handoff(sent_at="2026-12-25 11:00:00")
    running = [{"hash": "abc123", "status": "downloading"}]
    assert "Still downloading" in deliveries.resolve_delivery(old, running, [], now=NOW)[1]
    assert "Still downloading" not in deliveries.resolve_delivery(old, [], [], now=NOW)[1]


@respx.mock
def test_rejected_download_is_an_error_and_leaves_the_book_alone(database):
    respx.post(f"{BASE}/api/download").mock(
        return_value=httpx.Response(200, json={"success": False, "error": "HTTP 409 test-key"})
    )
    with TestClient(app, headers=authenticated_headers()) as client:
        response = _send(client)
    assert response.status_code == 502
    assert "HTTP 409" in response.json()["detail"]
    assert "test-key" not in response.text
    assert row("SELECT status FROM candidates WHERE id=1")["status"] == "saved"
    stored = row("SELECT status,delivery_status FROM librarr_imports")
    assert stored == {"status": "failed", "delivery_status": ""}


@respx.mock
def test_failed_download_resurfaces_and_the_same_result_can_be_sent_again(database):
    route = respx.post(f"{BASE}/api/download").mock(
        side_effect=[
            httpx.Response(200, json={"success": True, "job_id": "job-1"}),
            httpx.Response(200, json={"success": True, "job_id": "job-2"}),
        ]
    )
    _mock_state([{"job_id": "job-1", "status": "error", "error": "No mirror worked"}])
    with TestClient(app, headers=authenticated_headers()) as client:
        first = _send(client).json()
        assert first["handoff"]["remote_id"] == "job-1"
        assert first["handoff"]["delivery_status"] == "waiting"
        assert _send(client).json()["duplicate"] is True

        assert _check() == {"checked": 1, "updated": 1}
        book = next(
            item
            for item in _recommendation_rows(statuses=("saved", "imported"), include_imported=True)
            if item["id"] == 1
        )
        assert book["status"] == "imported"
        assert book["librarr_problem"] == {
            "status": "failed",
            "reason": "No mirror worked",
            "media_type": "ebook",
        }
        history = client.get("/api/librarr/handoffs", params={"candidate_id": 1}).json()
        assert history["result_identities"] == []
        assert history["handoffs"][0]["delivery_status"] == "failed"

        again = _send(client).json()
        assert "duplicate" not in again
        assert again["handoff"]["remote_id"] == "job-2"
    assert route.call_count == 2
    assert _problem() is None
    events = rows("SELECT id FROM recommendation_events WHERE event_type='librarr_import'")
    outcomes = rows("SELECT id FROM recommendation_outcomes WHERE label_kind='librarr_import'")
    assert events and len(outcomes) <= 1


@respx.mock
def test_quiet_download_goes_missing_then_clears_when_it_arrives(database):
    respx.post(f"{BASE}/api/download/audiobook").mock(
        return_value=httpx.Response(200, json={"success": True, "nzo_id": "nzo-1"})
    )
    _mock_state()
    with TestClient(app, headers=authenticated_headers()) as client:
        assert _send(client, media_type="audiobook").status_code == 200
    assert _check()["updated"] == 0
    _age_handoff(25)
    assert _check()["updated"] == 1
    assert _problem()["status"] == "missing"

    stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    _mock_state(events=[_event(event_type="nzb_import", job_id="nzo-1", timestamp=stamp)])
    assert _check()["updated"] == 1
    assert _problem() is None
    assert _check() == {"checked": 0, "updated": 0}


@respx.mock
def test_unreachable_librarr_never_marks_a_book_missing(database):
    respx.post(f"{BASE}/api/download").mock(
        return_value=httpx.Response(200, json={"success": True, "job_id": "job-1"})
    )
    respx.get(f"{BASE}/api/downloads").mock(side_effect=httpx.ConnectError("down"))
    with TestClient(app, headers=authenticated_headers()) as client:
        _send(client)
    _age_handoff(48)
    assert _check() == {"skipped": "unavailable"}
    assert _problem() is None


@respx.mock
def test_a_later_result_for_the_same_format_replaces_the_problem(database):
    respx.post(f"{BASE}/api/download").mock(
        return_value=httpx.Response(200, json={"success": True, "job_id": "job-1"})
    )
    respx.post(f"{BASE}/api/download/audiobook").mock(
        return_value=httpx.Response(200, json={"success": True, "info": "queued"})
    )
    with TestClient(app, headers=authenticated_headers()) as client:
        _send(client)
        with transaction() as con:
            con.execute(
                "UPDATE librarr_imports SET delivery_status='failed',sent_at=datetime('now','-1 hour')"
            )
        _send(client, media_type="audiobook")
        assert _problem()["media_type"] == "ebook"
        _send(client, {**RESULT, "guid": "https://indexer.test/2"})
        assert _problem() is None


@respx.mock
def test_checks_are_queued_only_while_a_download_is_open(database):
    _queue_librarr_delivery_check()
    assert rows("SELECT id FROM jobs WHERE kind='librarr_deliveries'") == []
    respx.post(f"{BASE}/api/download").mock(
        return_value=httpx.Response(200, json={"success": True, "job_id": "job-1"})
    )
    with TestClient(app, headers=authenticated_headers()) as client:
        _send(client)
    _queue_librarr_delivery_check()
    _queue_librarr_delivery_check()
    assert len(rows("SELECT id FROM jobs WHERE kind='librarr_deliveries'")) == 1
    _age_handoff(24 * 15)
    with connect() as con:
        assert deliveries.open_handoffs(con) == []


@pytest.mark.parametrize(
    ("second_attempt", "status_code"),
    [
        (httpx.Response(200, json={"success": False, "error": "Torrent exists"}), 502),
        (ValueError("Torrent exists"), 400),
        (RuntimeError("Torrent exists"), None),
    ],
)
@respx.mock
def test_a_failed_resend_keeps_the_earlier_handoff(database, second_attempt, status_code):
    accepted = httpx.Response(200, json={"success": True})
    route = respx.post(f"{BASE}/api/download").mock(
        side_effect=[accepted, second_attempt, second_attempt]
    )
    result = {**RESULT, "info_hash": "abc123"}
    _mock_state([{"hash": "abc123", "status": "error"}])
    with TestClient(app, headers=authenticated_headers()) as client:
        _send(client, result)
        _check()
        # Twice: the first failed re-send must not block another try.
        for _ in range(2):
            if status_code is None:
                with pytest.raises(RuntimeError):
                    _send(client, result)
            else:
                response = _send(client, result)
                assert response.status_code == status_code
                assert "Torrent exists" in response.json()["detail"]
        history = client.get("/api/librarr/handoffs", params={"candidate_id": 1}).json()
    assert route.call_count == 3
    assert [item["delivery_status"] for item in history["handoffs"]] == ["failed"]
    assert _problem()["status"] == "failed"

    stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    _mock_state(events=[_event(timestamp=stamp)])
    assert _check()["updated"] == 1
    assert _problem() is None


@pytest.mark.parametrize(
    ("delivery_status", "expected"), [("", "failed"), ("missing", "complete")]
)
def test_startup_recovery_keeps_an_earlier_handoff(database, delivery_status, expected):
    with transaction() as con:
        con.execute(
            "INSERT INTO librarr_imports(candidate_id,idempotency_key,status,delivery_status,updated_at) "
            "VALUES(1,'key','pending',?,datetime('now','-1 day'))",
            (delivery_status,),
        )
    assert _recover_orphaned_librarr_imports() == 1
    assert row("SELECT status FROM librarr_imports")["status"] == expected


@respx.mock
def test_a_problem_expires_when_checking_stops(database):
    respx.post(f"{BASE}/api/download").mock(
        return_value=httpx.Response(200, json={"success": True, "job_id": "job-1"})
    )
    _mock_state([{"job_id": "job-1", "status": "error"}])
    with TestClient(app, headers=authenticated_headers()) as client:
        _send(client)
    _check()
    _age_handoff(24 * 13)
    assert _problem()["status"] == "failed"
    _age_handoff(24 * 15)
    assert _problem() is None


def _insert_open_handoff():
    with transaction() as con:
        con.execute(
            "INSERT INTO librarr_imports("
            "candidate_id,idempotency_key,status,delivery_status,tracking_id,result_title,sent_at,updated_at"
            ") VALUES(1,'open-handoff-key','complete','waiting','job-1','A Book',datetime('now','-1 hour'),datetime('now'))"
        )


def _check_at(now: datetime):
    return asyncio.run(check_librarr_deliveries(private_settings(), now=now))


@pytest.mark.parametrize(
    ("librarr_url", "librarr_api_key", "raw_secret"),
    [
        ("", "test-key", None),
        (BASE, "", None),
        (BASE, None, "fernet:not-a-valid-fernet-token"),
    ],
)
def test_disconnected_or_unreadable_librarr_skips_queue_and_poll_without_outage(
    database, librarr_url, librarr_api_key, raw_secret
):
    _insert_open_handoff()
    with transaction() as con:
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES('librarr_url',?,0) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value,secret=0",
            (librarr_url,),
        )
        if raw_secret is not None:
            con.execute(
                "INSERT INTO settings(key,value,secret) VALUES('librarr_api_key',?,1) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value,secret=1",
                (raw_secret,),
            )
        else:
            stored_key = seal(librarr_api_key) if librarr_api_key else ""
            con.execute(
                "INSERT INTO settings(key,value,secret) VALUES('librarr_api_key',?,1) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value,secret=1",
                (stored_key,),
            )

    _queue_librarr_delivery_check(now=NOW)
    assert rows("SELECT id FROM jobs WHERE kind='librarr_deliveries'") == []

    assert _check_at(NOW) == {"skipped": "not_configured"}
    with TestClient(app, headers=authenticated_headers()) as client:
        data = client.get("/api/settings").json()
    assert data["librarr_delivery_last_status"] == ""
    assert data["librarr_delivery_last_attempt_at"] == ""
    assert data["librarr_delivery_last_error"] == ""
    assert data["librarr_delivery_failure_count"] == 0
    assert data["librarr_delivery_next_retry_at"] == ""


@pytest.mark.parametrize(
    "failure_effect",
    [
        httpx.Response(401, json={"detail": "Unauthorized X-Api-Key: test-key"}),
        httpx.ConnectError("connection refused for test-key"),
    ],
)
@respx.mock
def test_delivery_poll_failure_persists_sanitized_error_and_exponential_backoff(
    database, failure_effect
):
    _insert_open_handoff()
    respx.get(f"{BASE}/api/downloads").mock(side_effect=failure_effect)
    respx.get(f"{BASE}/api/activity").mock(return_value=httpx.Response(200, json={"events": []}))

    expected_minutes = [10, 20, 40, 80, 160, 320, 360, 360]
    current = NOW
    with TestClient(app, headers=authenticated_headers()) as client:
        for attempt, minutes in enumerate(expected_minutes, start=1):
            assert _check_at(current) == {"skipped": "unavailable"}
            data = client.get("/api/settings").json()
            assert data["librarr_delivery_last_status"] == "failed"
            assert data["librarr_delivery_last_attempt_at"] == current.isoformat(timespec="seconds")
            assert data["librarr_delivery_last_error"]
            assert "test-key" not in data["librarr_delivery_last_error"]
            assert data["librarr_delivery_failure_count"] == attempt
            expected_retry = current + timedelta(minutes=minutes)
            assert data["librarr_delivery_next_retry_at"] == expected_retry.isoformat(
                timespec="seconds"
            )

            # Ticks before next_retry_at must enqueue zero jobs.
            with transaction() as con:
                con.execute("DELETE FROM jobs WHERE kind='librarr_deliveries'")
            _queue_librarr_delivery_check(now=expected_retry - timedelta(seconds=1))
            assert rows("SELECT id FROM jobs WHERE kind='librarr_deliveries'") == []

            # Once the backoff window expires, the next tick enqueues a retry.
            _queue_librarr_delivery_check(now=expected_retry)
            assert len(rows("SELECT id FROM jobs WHERE kind='librarr_deliveries'")) == 1
            current = expected_retry


@respx.mock
def test_successful_poll_clears_error_and_backoff_and_records_ok(database):
    _insert_open_handoff()
    respx.get(f"{BASE}/api/downloads").mock(side_effect=httpx.ConnectError("temporarily down"))
    assert _check_at(NOW) == {"skipped": "unavailable"}

    recovered_at = NOW + timedelta(minutes=15)
    _mock_state(downloads=[], events=[])
    assert _check_at(recovered_at) == {"checked": 1, "updated": 0}

    with TestClient(app, headers=authenticated_headers()) as client:
        data = client.get("/api/settings").json()
    assert data["librarr_delivery_last_status"] == "ok"
    assert data["librarr_delivery_last_attempt_at"] == recovered_at.isoformat(timespec="seconds")
    assert data["librarr_delivery_last_success_at"] == recovered_at.isoformat(timespec="seconds")
    assert data["librarr_delivery_last_error"] == ""
    assert data["librarr_delivery_failure_count"] == 0
    assert data["librarr_delivery_next_retry_at"] == ""


@respx.mock
def test_settings_update_disconnect_and_saved_target_test_clear_delivery_error(database):
    _insert_open_handoff()
    respx.get(f"{BASE}/api/downloads").mock(return_value=httpx.Response(401, text="Unauthorized"))
    respx.get(f"{BASE}/api/activity").mock(return_value=httpx.Response(200, json={"events": []}))
    respx.get(f"{BASE}/api/search/audiobooks").mock(
        return_value=httpx.Response(200, json={"results": []})
    )

    with TestClient(app, headers=authenticated_headers()) as client:
        # 1. Passing test against a DIFFERENT key must not clear saved error state.
        assert _check_at(NOW) == {"skipped": "unavailable"}
        unsaved_key_test = client.post(
            "/api/settings/librarr/test",
            json={"url": BASE, "api_key": "other-unsaved-key", "media_type": "audiobook"},
        )
        assert unsaved_key_test.status_code == 200
        assert "cleared_delivery_error" not in unsaved_key_test.json()
        still_failed = client.get("/api/settings").json()
        assert still_failed["librarr_delivery_last_status"] == "failed"
        assert still_failed["librarr_delivery_failure_count"] == 1

        # 2. Passing test against the saved target (reusing saved key) clears error/backoff.
        saved_test = client.post(
            "/api/settings/librarr/test",
            json={"url": "http://LIBRARR:5050/", "api_key": "", "media_type": "audiobook"},
        )
        assert saved_test.status_code == 200
        assert saved_test.json()["cleared_delivery_error"] is True
        after_test = client.get("/api/settings").json()
        assert after_test["librarr_delivery_last_status"] == ""
        assert after_test["librarr_delivery_last_error"] == ""
        assert after_test["librarr_delivery_failure_count"] == 0
        assert after_test["librarr_delivery_next_retry_at"] == ""

        # 3. Updating Librarr credentials via PUT /api/settings clears error/backoff.
        assert _check_at(NOW + timedelta(minutes=1)) == {"skipped": "unavailable"}
        updated = client.put(
            "/api/settings",
            json={
                "librarr_url": BASE,
                "librarr_api_key": "rotated-key",
                "librarr_media_type": "ebook",
            },
        )
        assert updated.status_code == 200
        assert updated.json()["settings"]["librarr_delivery_last_status"] == ""
        assert updated.json()["settings"]["librarr_delivery_failure_count"] == 0
        after_update = client.get("/api/settings").json()
        assert after_update["librarr_delivery_last_status"] == ""
        assert after_update["librarr_delivery_last_error"] == ""
        assert after_update["librarr_delivery_failure_count"] == 0
        assert after_update["librarr_delivery_next_retry_at"] == ""

        # 4. Disconnecting Librarr via PUT /api/settings clears all delivery status fields.
        assert _check_at(NOW + timedelta(minutes=2)) == {"skipped": "unavailable"}
        disconnected = client.put(
            "/api/settings",
            json={
                "librarr_url": "",
                "librarr_api_key": "",
                "clear_librarr_api_key": True,
            },
        )
        assert disconnected.status_code == 200
        after_disconnect = client.get("/api/settings").json()
        assert after_disconnect["librarr_delivery_last_status"] == ""
        assert after_disconnect["librarr_delivery_last_attempt_at"] == ""
        assert after_disconnect["librarr_delivery_last_success_at"] == ""
        assert after_disconnect["librarr_delivery_last_error"] == ""
        assert after_disconnect["librarr_delivery_failure_count"] == 0
        assert after_disconnect["librarr_delivery_next_retry_at"] == ""



@pytest.mark.parametrize(
    ("changed_key", "changed_value"),
    [("librarr_url", "http://librarr-new:5050"), ("librarr_api_key", "rotated-key")],
)
def test_in_flight_poll_failure_is_dropped_when_credentials_changed(
    database, monkeypatch, changed_key, changed_value
):
    _insert_open_handoff()

    async def fail_after_credentials_change(config):
        stored_value = seal(changed_value) if changed_key == "librarr_api_key" else changed_value
        with transaction() as con:
            con.execute("UPDATE settings SET value=? WHERE key=?", (stored_value, changed_key))
        raise httpx.ConnectError("old target is down")

    monkeypatch.setattr(
        "afterword_engine.main.fetch_delivery_state", fail_after_credentials_change
    )

    assert _check_at(NOW) == {"skipped": "unavailable"}
    assert rows("SELECT key FROM settings WHERE key GLOB 'librarr_delivery_*'") == []


@respx.mock
def test_failure_status_clears_once_no_open_handoffs_remain(database):
    _insert_open_handoff()
    respx.get(f"{BASE}/api/downloads").mock(side_effect=httpx.ConnectError("down"))
    now = datetime.now(UTC)
    assert _check_at(now) == {"skipped": "unavailable"}
    assert private_settings()["librarr_delivery_last_status"] == "failed"

    _queue_librarr_delivery_check(now=now + deliveries.STOP_CHECKING_AFTER + timedelta(days=1))

    stored = private_settings()
    assert stored["librarr_delivery_last_status"] == ""
    assert stored["librarr_delivery_last_error"] == ""
    assert stored["librarr_delivery_next_retry_at"] == ""
    assert rows("SELECT id FROM jobs WHERE kind='librarr_deliveries'") == []
