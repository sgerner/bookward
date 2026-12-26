from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from auth_helpers import authenticated_headers

from afterword_engine.config import settings
from afterword_engine.database import (
    reset_profile_history,
    wake_due_deferrals,
    DEFERRAL_DATES_MIGRATION_VERSION,
    MIGRATIONS,
    _LEGACY_PERSONAL_TABLES,
    connect,
    initialize,
    transaction,
)
from afterword_engine.digest import digest_preview
from afterword_engine.learning import create_recommendation_run
from afterword_engine.main import app


def _future_iso(days: int = 30) -> str:
    return (date.today() + timedelta(days=days)).isoformat()


def _past_iso(days: int = 5) -> str:
    return (date.today() - timedelta(days=days)).isoformat()


def _today_iso() -> str:
    return date.today().isoformat()


def _insert_candidate(
    *,
    title: str,
    author: str,
    status: str = "recommended",
    shortlist_position: int | None = None,
    genres: str = "[]",
    release_date: str | None = None,
    normalized_key: str | None = None,
) -> tuple[int, str]:
    key = normalized_key or f"{title.lower()}::{author.lower()}"
    with transaction() as con:
        src = con.execute("SELECT id FROM sources LIMIT 1").fetchone()
        if src is None:
            src_id = int(
                con.execute(
                    "INSERT INTO sources(name, url, kind, enabled) VALUES(?, ?, 'web', 1)",
                    ("Test Feed", "https://books.example/feed"),
                ).lastrowid
            )
        else:
            src_id = int(src["id"])
        cid = int(
            con.execute(
                "INSERT INTO candidates("
                "title, author, description, source_id, status, score, normalized_key, "
                "shortlist_position, genres, release_date"
                ") VALUES(?, ?, 'A compelling book.', ?, ?, 86.0, ?, ?, ?, ?)",
                (
                    title,
                    author,
                    src_id,
                    status,
                    key,
                    shortlist_position,
                    genres,
                    release_date,
                ),
            ).lastrowid
        )
        con.execute(
            "INSERT OR REPLACE INTO candidate_quality(candidate_id, quality_status, quality_score, flags_json) "
            "VALUES(?, 'accepted', 1.0, '[]')",
            (cid,),
        )
    run_id = create_recommendation_run([{"id": cid, "score": 86.0}])
    assert run_id is not None
    return cid, run_id


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setattr(settings, "db", str(tmp_path / "deferrals.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    initialize(seed_demo=False)
    test_client = TestClient(app, headers=authenticated_headers())
    token_res = test_client.post(
        "/api/settings/api-tokens",
        json={"name": "deferral-test", "scope": "read_write"},
    )
    assert token_res.status_code == 200
    token = token_res.json()["token"]
    test_client.headers["Authorization"] = f"Bearer {token}"
    return test_client


def test_migration_adds_deferral_columns_and_held_series_table(client: TestClient):
    assert DEFERRAL_DATES_MIGRATION_VERSION <= MIGRATIONS[-1][0]
    with connect() as con:
        cand_cols = {str(c[1]) for c in con.execute("PRAGMA table_info(candidates)").fetchall()}
        fb_cols = {str(c[1]) for c in con.execute("PRAGMA table_info(feedback)").fetchall()}
        tables = {
            str(r[0])
            for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
    assert {"defer_until", "defer_reason", "defer_return_status"}.issubset(cand_cols)
    assert {
        "defer_until",
        "defer_reason",
        "defer_return_status",
        "previous_defer_until",
        "previous_defer_reason",
        "previous_defer_return_status",
    }.issubset(fb_cols)
    assert "held_series" in tables


def test_feedback_validation_for_defer_fields(client: TestClient):
    cid, _ = _insert_candidate(title="Validation Book", author="Auth One")

    # Invalid ISO date
    res = client.post(
        f"/api/v1/recommendations/{cid}/feedback",
        json={"action": "maybe_later", "defer_until": "2026-02-30"},
    )
    assert res.status_code == 422

    # Invalid defer_reason
    res = client.post(
        f"/api/v1/recommendations/{cid}/feedback",
        json={"action": "maybe_later", "defer_until": _future_iso(10), "defer_reason": "mood"},
    )
    assert res.status_code == 422

    # defer_until rejected on non-maybe_later actions
    res = client.post(
        f"/api/v1/recommendations/{cid}/feedback",
        json={"action": "reject", "defer_until": _future_iso(10)},
    )
    assert res.status_code == 422

    # A snooze always needs a return date
    res = client.post(
        f"/api/v1/recommendations/{cid}/feedback",
        json={"action": "maybe_later", "defer_reason": "release_date"},
    )
    assert res.status_code == 422


def test_snooze_expiry_and_neutrality(client: TestClient):
    timed_id, _ = _insert_candidate(title="Timed Later", author="Author B")

    target_date = _future_iso(45)
    res_timed = client.post(
        f"/api/v1/recommendations/{timed_id}/feedback",
        json={
            "action": "maybe_later",
            "defer_until": target_date,
            "defer_reason": "release_date",
        },
    )
    assert res_timed.status_code == 200
    body = res_timed.json()
    assert body["status"] == "maybe_later"
    assert body["defer_until"] == target_date
    assert body["defer_reason"] == "release_date"
    assert body["defer_return_status"] == "recommended"

    # Taste neutrality: no negative outcome written
    with connect() as con:
        outcome_count = con.execute("SELECT COUNT(*) FROM recommendation_outcomes").fetchone()[0]
    assert outcome_count == 0

    # Hidden from Discover and listed in Waiting
    discover_ids = {b["id"] for b in client.get("/api/recommendations?status=recommended").json()}
    assert timed_id not in discover_ids

    waiting_items = client.get("/api/recommendations?status=waiting").json()
    assert [b["id"] for b in waiting_items] == [timed_id]
    assert waiting_items[0]["defer_until"] == target_date
    assert waiting_items[0]["defer_reason"] == "release_date"
    assert waiting_items[0]["defer_return_status"] == "recommended"

    # Digest excludes active timed deferral
    digest_ids = {b["id"] for b in digest_preview().get("items", [])}
    assert timed_id not in digest_ids

    # Simulate expiry by setting defer_until to today
    with transaction() as con:
        con.execute("UPDATE candidates SET defer_until = ? WHERE id = ?", (_today_iso(), timed_id))

    # The next request writes the expiry to the database
    discover_after = client.get("/api/recommendations?status=recommended").json()
    timed_row = next((b for b in discover_after if b["id"] == timed_id), None)
    assert timed_row is not None
    assert timed_row["status"] == "recommended"
    assert timed_row["defer_until"] is None
    assert timed_row["defer_return_status"] is None

    # No longer in Waiting or maybe_later
    assert client.get("/api/recommendations?status=waiting").json() == []
    later_ids = {b["id"] for b in client.get("/api/recommendations?status=maybe_later").json()}
    assert timed_id not in later_ids

    with connect() as con:
        raw = con.execute("SELECT status, defer_until FROM candidates WHERE id = ?", (timed_id,)).fetchone()
    assert raw["status"] == "recommended"
    assert raw["defer_until"] is None


def test_shortlist_snooze_preserves_position_imported_state_undo_wake_and_expiry(client: TestClient):
    c1, _ = _insert_candidate(title="First Pick", author="Auth 1", status="saved", shortlist_position=1)
    c2, _ = _insert_candidate(title="Second Imported", author="Auth 2", status="imported", shortlist_position=2)
    c3, _ = _insert_candidate(title="Third Pick", author="Auth 3", status="saved", shortlist_position=3)

    snooze_date = _future_iso(60)
    res_snooze = client.post(
        f"/api/v1/recommendations/{c2}/feedback",
        json={"action": "maybe_later", "defer_until": snooze_date, "defer_reason": "date"},
    )
    assert res_snooze.status_code == 200
    snooze_body = res_snooze.json()
    snooze_decision_id = snooze_body["decision_id"]
    assert snooze_body["status"] == "maybe_later"
    assert snooze_body["defer_until"] == snooze_date
    assert snooze_body["defer_return_status"] == "imported"
    with connect() as con:
        assert (
            con.execute("SELECT shortlist_position FROM candidates WHERE id = ?", (c2,)).fetchone()[
                "shortlist_position"
            ]
            == 2
        )

    # Hidden from active saved/imported shortlist; visible in Waiting
    saved_ids = [b["id"] for b in client.get("/api/recommendations?status=saved").json()]
    assert c1 in saved_ids
    assert c3 in saved_ids
    assert c2 not in saved_ids

    waiting = client.get("/api/recommendations?status=waiting").json()
    assert [b["id"] for b in waiting] == [c2]
    assert waiting[0]["defer_return_status"] == "imported"
    assert waiting[0]["shortlist_position"] == 2

    # Removing another shortlisted item must NOT compact or overwrite c2's reserved position
    res_reject_c1 = client.post(f"/api/v1/recommendations/{c1}/feedback", json={"action": "reject"})
    assert res_reject_c1.status_code == 200
    with connect() as con:
        pos_c2 = con.execute("SELECT shortlist_position FROM candidates WHERE id = ?", (c2,)).fetchone()["shortlist_position"]
        pos_c3 = con.execute("SELECT shortlist_position FROM candidates WHERE id = ?", (c3,)).fetchone()["shortlist_position"]
    assert pos_c2 is not None
    assert pos_c2 != pos_c3

    # Reschedule c2 and undo back to previous snooze date
    later_date = _future_iso(90)
    res_resched = client.post(
        f"/api/v1/recommendations/{c2}/feedback",
        json={"action": "maybe_later", "defer_until": later_date, "defer_reason": "release_date"},
    )
    assert res_resched.status_code == 200
    resched_decision_id = res_resched.json()["decision_id"]
    assert res_resched.json()["defer_until"] == later_date
    assert res_resched.json()["defer_return_status"] == "imported"

    res_undo_resched = client.post(
        f"/api/v1/recommendations/{c2}/undo",
        json={"decision_id": resched_decision_id},
    )
    assert res_undo_resched.status_code == 200
    assert res_undo_resched.json()["status"] == "maybe_later"
    assert res_undo_resched.json()["defer_until"] == snooze_date
    assert res_undo_resched.json()["defer_reason"] == "date"
    assert res_undo_resched.json()["defer_return_status"] == "imported"

    # Undo again restores imported status and clears deferral
    res_undo_snooze = client.post(
        f"/api/v1/recommendations/{c2}/undo",
        json={"decision_id": snooze_decision_id},
    )
    assert res_undo_snooze.status_code == 200
    assert res_undo_snooze.json()["status"] == "imported"
    assert res_undo_snooze.json()["defer_until"] is None
    assert res_undo_snooze.json()["defer_return_status"] is None

    # Snooze again, then wake early with action="restore" -> returns to imported
    client.post(
        f"/api/v1/recommendations/{c2}/feedback",
        json={"action": "maybe_later", "defer_until": snooze_date},
    )
    res_wake = client.post(f"/api/v1/recommendations/{c2}/feedback", json={"action": "restore"})
    assert res_wake.status_code == 200
    assert res_wake.json()["status"] == "imported"
    assert res_wake.json()["defer_until"] is None
    assert res_wake.json()["defer_return_status"] is None

    # Snooze again, then lazily expire -> returns to active shortlist as imported
    client.post(
        f"/api/v1/recommendations/{c2}/feedback",
        json={"action": "maybe_later", "defer_until": snooze_date},
    )
    with transaction() as con:
        con.execute("UPDATE candidates SET defer_until = ? WHERE id = ?", (_past_iso(2), c2))

    saved_after = client.get("/api/recommendations?status=saved").json()
    restored_c2 = next((b for b in saved_after if b["id"] == c2), None)
    assert restored_c2 is not None
    assert restored_c2["status"] == "imported"
    assert restored_c2["defer_until"] is None
    assert restored_c2["shortlist_position"] is not None


def test_started_series_hold_moves_shortlist_books_to_waiting_and_releases(client: TestClient):
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title, author, rating, source) "
            "VALUES('The Final Empire (Mistborn, #1)', 'Brandon Sanderson', 5.0, 'manual')"
        )
    book2_id, _ = _insert_candidate(
        title="The Well of Ascension (Mistborn, #2)",
        author="Brandon Sanderson",
        status="saved",
        shortlist_position=1,
    )
    standalone_id, _ = _insert_candidate(
        title="Standalone Novel",
        author="Other Author",
        status="saved",
        shortlist_position=2,
    )

    # Before hold: both books in active shortlist, started series has is_held=False
    started_before = client.get("/api/reading-history/started-series").json()
    mistborn_before = next(s for s in started_before if s["display_name"] == "Mistborn")
    assert mistborn_before["is_held"] is False
    saved_before = {b["id"] for b in client.get("/api/recommendations?status=saved").json()}
    assert {book2_id, standalone_id}.issubset(saved_before)

    # Hold Mistborn ("Wait until complete")
    res_hold = client.post(
        "/api/settings/held-series",
        json={"series": "Mistborn", "author": "Brandon Sanderson"},
    )
    assert res_hold.status_code == 200
    assert any(item["name"] == "Mistborn" for item in res_hold.json()["held_series"])

    # Started series reflects is_held=True
    started_after = client.get("/api/reading-history/started-series").json()
    mistborn_after = next(s for s in started_after if s["display_name"] == "Mistborn")
    assert mistborn_after["is_held"] is True

    # Mistborn book excluded from active shortlist and surfaced in Waiting
    saved_held = {b["id"] for b in client.get("/api/recommendations?status=saved").json()}
    assert standalone_id in saved_held
    assert book2_id not in saved_held

    waiting_held = client.get("/api/recommendations?status=waiting").json()
    assert [b["id"] for b in waiting_held] == [book2_id]
    assert waiting_held[0]["series_held"] is True
    assert waiting_held[0]["defer_reason"] == "series_complete"

    # Overview reflects active shortlist (excluding held series book)
    overview = client.get("/api/overview?view=saved&slice_only=true").json()
    saved_overview_ids = [
        b["id"] for b in overview["recommendations"] if b["status"] in {"saved", "imported"}
    ]
    assert saved_overview_ids == [standalone_id]

    # Release hold -> Mistborn book returns to active shortlist
    res_release = client.post(
        "/api/settings/held-series/release",
        json={"key": "mistborn"},
    )
    assert res_release.status_code == 200
    assert res_release.json()["held_series"] == []

    saved_released = {b["id"] for b in client.get("/api/recommendations?status=saved").json()}
    assert {book2_id, standalone_id}.issubset(saved_released)
    assert client.get("/api/recommendations?status=waiting").json() == []

    # Account erasure includes held_series in legacy personal tables
    assert "held_series" in _LEGACY_PERSONAL_TABLES


def _state(cid: int) -> dict:
    with connect() as con:
        return dict(
            con.execute(
                "SELECT status, shortlist_position, defer_until, defer_reason, "
                "defer_return_status FROM candidates WHERE id=?",
                (cid,),
            ).fetchone()
        )


def _decide(client: TestClient, cid: int, **body) -> dict:
    res = client.post(f"/api/v1/recommendations/{cid}/feedback", json=body)
    assert res.status_code == 200, res.text
    return res.json()


def _expire(cid: int) -> None:
    with transaction() as con:
        con.execute("UPDATE candidates SET defer_until=? WHERE id=?", (_past_iso(2), cid))


def _shortlisted(title: str, position: int = 1) -> int:
    cid, _ = _insert_candidate(
        title=title, author=f"Author of {title}", status="saved", shortlist_position=position
    )
    return cid


def _snoozed(client: TestClient, title: str, position: int = 1) -> int:
    cid = _shortlisted(title, position)
    _decide(client, cid, action="maybe_later", defer_until=_future_iso())
    return cid


@pytest.mark.parametrize("action", ["save", "reject", "restore"])
@pytest.mark.parametrize("expired", [False, True])
def test_bulk_action_and_undo_restore_snooze_exactly(
    client: TestClient, action: str, expired: bool
):
    cid = _snoozed(client, "Bulk Book")
    if expired:
        _expire(cid)
        client.get("/api/recommendations?status=saved")
    before = _state(cid)

    res = client.post("/api/recommendations/bulk-feedback", json={"ids": [cid], "action": action})
    assert res.status_code == 200, res.text
    assert _state(cid)["defer_until"] is None
    undo = client.post(
        "/api/recommendations/bulk-undo", json={"decisions": res.json()["decisions"]}
    )
    assert undo.status_code == 200, undo.text
    assert _state(cid) == before


def test_woken_shortlist_book_behaves_as_saved(client: TestClient):
    cid = _snoozed(client, "Woken Book", 1)
    _expire(cid)

    export = client.get("/api/export/library?format=json").json()
    assert [b["title"] for b in export["shortlist"]] == ["Woken Book"]
    assert export["decisions"] == []
    assert _state(cid) == {
        "status": "saved",
        "shortlist_position": 1,
        "defer_until": None,
        "defer_reason": None,
        "defer_return_status": None,
    }
    assert client.get("/api/recommendations?status=saved").json()[0]["saved_at"]
    challenge = client.post(
        "/api/challenges", json={"title": "Challenge", "year": date.today().year}
    ).json()
    challenge = challenge.get("challenge", challenge)
    prompt = client.post(
        f"/api/challenges/{challenge['id']}/prompts",
        json={"title": "Prompt", "candidate_id": cid},
    )
    assert prompt.status_code == 201, prompt.text


def test_undo_still_works_after_a_snooze_wakes(client: TestClient):
    cid = _shortlisted("Undo Woken")
    decision = _decide(client, cid, action="maybe_later", defer_until=_future_iso())
    _expire(cid)
    res = client.post(
        f"/api/v1/recommendations/{cid}/undo", json={"decision_id": decision["decision_id"]}
    )
    assert res.status_code == 200, res.text
    assert _state(cid)["status"] == "saved"


def test_wake_opens_no_write_transaction_when_nothing_is_due(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    from afterword_engine import database

    _snoozed(client, "Not Due")
    monkeypatch.setattr(database, "transaction", lambda: pytest.fail("wrote with nothing due"))
    assert wake_due_deferrals() == 0


def test_snooze_waits_for_the_date_where_the_reader_is(client: TestClient):
    from zoneinfo import ZoneInfo

    # Pago Pago is UTC-11 and Kiritimati UTC+14, so their dates always differ.
    behind, ahead = "Pacific/Pago_Pago", "Pacific/Kiritimati"
    due = datetime.now(ZoneInfo(ahead)).date().isoformat()
    assert datetime.now(ZoneInfo(behind)).date().isoformat() < due
    cid = _shortlisted("Local Date")
    _decide(client, cid, action="maybe_later", defer_until=due, timezone=behind)
    assert wake_due_deferrals() == 0
    _decide(client, cid, action="maybe_later", defer_until=due, defer_reason="release_date",
            timezone=ahead)
    assert wake_due_deferrals() == 1


def test_history_reset_keeps_snoozed_shortlist_books(client: TestClient):
    active = _snoozed(client, "Active Snooze", 1)
    expired = _snoozed(client, "Expired Snooze", 2)
    _expire(expired)
    reset_profile_history()
    for cid, position in ((active, 1), (expired, 2)):
        state = _state(cid)
        assert (state["status"], state["shortlist_position"], state["defer_until"]) == (
            "saved",
            position,
            None,
        )


def test_snooze_and_wake_keep_the_save_signal(client: TestClient):
    cid, _ = _insert_candidate(title="Signal Book", author="Signal Author")
    _decide(client, cid, action="save")

    def signals() -> tuple[list, list]:
        with connect() as con:
            events = con.execute(
                "SELECT event_type FROM recommendation_events WHERE candidate_id=?", (cid,)
            ).fetchall()
            outcomes = con.execute(
                "SELECT label FROM recommendation_outcomes ORDER BY id"
            ).fetchall()
        return [e[0] for e in events], [o[0] for o in outcomes]

    before = signals()
    snooze = _decide(client, cid, action="maybe_later", defer_until=_future_iso())
    assert signals() == before
    _decide(client, cid, action="restore")
    assert signals() == before
    _decide(client, cid, action="maybe_later", defer_until=_future_iso())
    _expire(cid)
    client.get("/api/recommendations?status=saved")
    assert signals() == before
    assert snooze["positions"]


def test_reorder_counts_only_visible_books(client: TestClient):
    hidden = _snoozed(client, "Hidden", 1)
    first = _shortlisted("First", 2)
    second = _shortlisted("Second", 3)

    res = client.put(
        f"/api/recommendations/{first}/shortlist-position", json={"shortlist_position": 2}
    )
    assert res.status_code == 200, res.text
    positions = [_state(cid)["shortlist_position"] for cid in (hidden, second, first)]
    assert positions == [1, 2, 3]


def test_waiting_names_the_hold_that_hides_a_book(client: TestClient):
    cid, _ = _insert_candidate(
        title="Saga (Zed Saga, #2)", author="Zed", status="saved", shortlist_position=1
    )
    client.post("/api/settings/held-series", json={"series": "Zed Saga", "author": "Zed"})
    waiting = client.get("/api/recommendations?status=waiting").json()
    assert [(b["id"], b["held_series_key"]) for b in waiting] == [(cid, "zed saga")]


def test_migration_gives_undated_maybe_later_books_a_return_date(client: TestClient):
    from afterword_engine import database

    undated, _ = _insert_candidate(title="Set Aside", author="Auth", status="maybe_later")
    dated, _ = _insert_candidate(title="Snoozed", author="Auth Two", status="maybe_later")
    script = dict(database.MIGRATIONS)[database.DATED_SNOOZE_MIGRATION_VERSION]
    with transaction() as con:
        con.execute(
            "UPDATE candidates SET defer_until='2199-01-01', defer_return_status='saved' WHERE id=?",
            (dated,),
        )
        con.execute(
            "INSERT INTO feedback(candidate_id,action,previous_status) VALUES(?,'reject','maybe_later')",
            (undated,),
        )
        for statement in script.split(";"):
            con.execute(statement)
        in_three_months = con.execute("SELECT date('now', '+3 months')").fetchone()[0]
        rows = {
            row["id"]: (row["defer_until"], row["defer_return_status"])
            for row in con.execute("SELECT id, defer_until, defer_return_status FROM candidates")
        }
        previous = con.execute("SELECT previous_defer_until FROM feedback").fetchone()[0]

    assert rows[undated] == (in_three_months, "recommended")
    assert rows[dated] == ("2199-01-01", "saved")
    assert previous == in_three_months
    waiting = {b["id"] for b in client.get("/api/recommendations?status=waiting").json()}
    assert undated in waiting


def test_snooze_length_defaults_to_three_months_and_can_be_changed(client: TestClient):
    def current() -> int:
        return client.get("/api/overview").json()["settings"]["snooze_months"]

    assert current() == 3
    assert client.put("/api/settings/snooze", json={"months": 6}).json() == {"snooze_months": 6}
    assert current() == 6
    assert client.put("/api/settings/snooze", json={"months": 5}).status_code == 422
    assert current() == 6
