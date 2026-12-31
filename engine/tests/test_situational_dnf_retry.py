from __future__ import annotations

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from auth_helpers import authenticated_headers

from afterword_engine.calendar_export import (
    build_reading_calendar_ics,
    fetch_pending_deferral_rows,
)
from afterword_engine.database import (
    connect,
    initialize,
    is_on_shortlist,
    transaction,
    wake_due_deferrals,
)
from afterword_engine.digest import digest_preview
from afterword_engine.learning import create_recommendation_run
from afterword_engine.main import app


def _future_iso(days: int) -> str:
    return (date.today() + timedelta(days=days)).isoformat()


def _past_iso(days: int) -> str:
    return (date.today() - timedelta(days=days)).isoformat()


def _insert_candidate(
    *,
    title: str,
    author: str,
    status: str = "saved",
    shortlist_position: int | None = None,
    quality_status: str = "accepted",
) -> int:
    key = f"{title.lower()}::{author.lower()}"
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
                "title, author, description, source_id, status, score, shortlist_position, normalized_key"
                ") VALUES(?, ?, 'A compelling book.', ?, ?, 86.0, ?, ?)",
                (title, author, src_id, status, shortlist_position, key),
            ).lastrowid
        )
        con.execute(
            "INSERT OR REPLACE INTO candidate_quality("
            "candidate_id, quality_status, quality_score, flags_json"
            ") VALUES(?, ?, 1.0, '[]')",
            (cid, quality_status),
        )
        return cid


def _seed_discover_run(candidate_ids: list[int]) -> str:
    return create_recommendation_run(
        [
            {"id": cid, "score": 86.0, "propensity": 1.0, "rank": idx + 1}
            for idx, cid in enumerate(candidate_ids)
        ],
        status="recommended",
        surface="discover",
    )


def _live_explicit_outcomes(candidate_id: int) -> list[dict[str, object]]:
    with connect() as con:
        rows = con.execute(
            "SELECT o.label, o.label_kind, i.run_id "
            "FROM recommendation_outcomes o "
            "JOIN recommendation_impressions i ON i.id = o.impression_id "
            "WHERE i.candidate_id = ? AND o.label_kind = 'explicit_feedback' "
            "ORDER BY o.id ASC",
            (candidate_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def _candidate_snapshot(candidate_id: int) -> dict[str, object]:
    with connect() as con:
        row = con.execute(
            "SELECT status, defer_until, defer_reason, defer_return_status, "
            "dnf_reason, affects_taste, dnf_stopped_at "
            "FROM candidates WHERE id = ?",
            (candidate_id,),
        ).fetchone()
    assert row is not None
    return dict(row)


def test_migration_105_adds_dnf_stopped_at_columns() -> None:
    initialize(seed_demo=False)
    with connect() as con:
        cand_cols = {
            row["name"] for row in con.execute("PRAGMA table_info(candidates)")
        }
        fb_cols = {row["name"] for row in con.execute("PRAGMA table_info(feedback)")}
    assert "dnf_stopped_at" in cand_cols
    assert {"dnf_stopped_at", "previous_dnf_stopped_at"}.issubset(fb_cols)


def test_situational_dnf_with_retry_date_and_stopping_note_lifecycle() -> None:
    initialize(seed_demo=False)
    cid = _insert_candidate(
        title="The Borrowed Sea",
        author="M. Rivera",
        status="imported",
        shortlist_position=1,
    )
    retry_date = _future_iso(10)

    with TestClient(app) as client:
        headers = authenticated_headers()

        # Submit situational DNF (loan_expired -> affects_taste defaults to False)
        resp = client.post(
            f"/api/recommendations/{cid}/feedback",
            json={
                "action": "dnf",
                "dnf_reason": "loan_expired",
                "defer_until": retry_date,
                "dnf_stopped_at": "  Chapter 8  ",
            },
            headers=headers,
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["status"] == "dnf"
        assert body["dnf_reason"] == "loan_expired"
        assert body["affects_taste"] is False
        assert body["dnf_stopped_at"] == "Chapter 8"
        assert body["defer_until"] == retry_date
        assert body["defer_reason"] == "date"
        assert body["defer_return_status"] == "imported"
        decision_id = body["decision_id"]

        # Neutral taste: no negative 'dnf' outcome label recorded.
        with connect() as con:
            neg = con.execute(
                "SELECT COUNT(*) FROM recommendation_outcomes o "
                "JOIN recommendation_impressions i ON i.id = o.impression_id "
                "WHERE i.candidate_id=? AND o.label_kind='dnf'",
                (cid,),
            ).fetchone()[0]
        assert neg == 0

        # Appears in Waiting view with retry date, dnf_reason, and stopping note.
        waiting_resp = client.get(
            "/api/recommendations?status=waiting", headers=headers
        )
        assert waiting_resp.status_code == 200, waiting_resp.text
        waiting_items = waiting_resp.json()
        matched = [item for item in waiting_items if item["id"] == cid]
        assert len(matched) == 1
        assert matched[0]["status"] == "dnf"
        assert matched[0]["dnf_reason"] == "loan_expired"
        assert matched[0]["dnf_stopped_at"] == "Chapter 8"
        assert matched[0]["defer_until"] == retry_date
        assert matched[0]["defer_return_status"] == "imported"

        # Appears in reading calendar ICS export with stopping note.
        with connect() as con:
            deferral_rows = fetch_pending_deferral_rows(con)
        assert any(row["id"] == cid for row in deferral_rows)
        ics = build_reading_calendar_ics(deferrals=deferral_rows)
        assert "Revisit: The Borrowed Sea" in ics
        assert "Stopped at: Chapter 8" in ics

        # Appears in upcoming digest wakeup deadlines.
        preview = digest_preview(
            {
                "digest_include_deadlines": "true",
                "digest_deadline_lookahead_days": "30",
            }
        )
        deadlines = preview["upcoming_deadlines"]
        assert any(
            d["kind"] == "deferral_wakeup"
            and d["id"] == cid
            and d["date"] == retry_date
            for d in deadlines
        )

        # Move defer_until into the past and wake_due_deferrals.
        with transaction() as con:
            con.execute(
                "UPDATE candidates SET defer_until=? WHERE id=?",
                (_past_iso(1), cid),
            )
        woken = wake_due_deferrals()
        assert woken == 1

        with connect() as con:
            row = con.execute(
                "SELECT status, defer_until, defer_reason, defer_return_status, "
                "dnf_reason, affects_taste, dnf_stopped_at "
                "FROM candidates WHERE id=?",
                (cid,),
            ).fetchone()
        assert row["status"] == "imported"
        assert row["defer_until"] is None
        assert row["defer_reason"] is None
        assert row["defer_return_status"] is None
        assert row["dnf_reason"] is None
        assert row["affects_taste"] is None
        assert row["dnf_stopped_at"] == "Chapter 8"

        # Woken Shortlist card still exposes dnf_stopped_at via API.
        saved_resp = client.get("/api/recommendations?status=saved", headers=headers)
        assert saved_resp.status_code == 200
        saved_items = [item for item in saved_resp.json() if item["id"] == cid]
        assert len(saved_items) == 1
        assert saved_items[0]["dnf_stopped_at"] == "Chapter 8"

        # Undo even after wake restores prior status, deferral columns, and clears dnf_stopped_at.
        undo_resp = client.post(
            f"/api/recommendations/{cid}/undo",
            json={"decision_id": decision_id},
            headers=headers,
        )
        assert undo_resp.status_code == 200, undo_resp.text
        undo_body = undo_resp.json()
        assert undo_body["status"] == "imported"
        assert undo_body["dnf_stopped_at"] is None
        assert undo_body["defer_until"] is None


def test_taste_dnf_rejects_defer_until_with_http_400() -> None:
    initialize(seed_demo=False)
    cid = _insert_candidate(title="Too Slow", author="A. Writer", status="saved")
    retry_date = _future_iso(14)

    with TestClient(app) as client:
        headers = authenticated_headers()

        # Default affects_taste=True for pacing
        resp_default = client.post(
            f"/api/recommendations/{cid}/feedback",
            json={
                "action": "dnf",
                "dnf_reason": "pacing",
                "defer_until": retry_date,
            },
            headers=headers,
        )
        assert resp_default.status_code == 400, resp_default.text

        # Explicit affects_taste=True even with loan_expired
        resp_explicit = client.post(
            f"/api/recommendations/{cid}/feedback",
            json={
                "action": "dnf",
                "dnf_reason": "loan_expired",
                "affects_taste": True,
                "defer_until": retry_date,
            },
            headers=headers,
        )
        assert resp_explicit.status_code == 400, resp_explicit.text

        # Explicit affects_taste=False with pacing IS allowed and defaults return to saved.
        resp_override = client.post(
            f"/api/recommendations/{cid}/feedback",
            json={
                "action": "dnf",
                "dnf_reason": "pacing",
                "affects_taste": False,
                "defer_until": retry_date,
                "dnf_stopped_at": "45%",
            },
            headers=headers,
        )
        assert resp_override.status_code == 200, resp_override.text
        assert resp_override.json()["defer_return_status"] == "saved"
        assert resp_override.json()["dnf_stopped_at"] == "45%"


def test_situational_dnf_without_date_stays_in_archive_and_clear_note_works() -> None:
    initialize(seed_demo=False)
    cid = _insert_candidate(title="Mood Pause", author="B. Author", status="recommended")

    with TestClient(app) as client:
        headers = authenticated_headers()

        resp = client.post(
            f"/api/recommendations/{cid}/feedback",
            json={
                "action": "dnf",
                "dnf_reason": "wrong_mood",
                "dnf_stopped_at": "Page 92",
            },
            headers=headers,
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["status"] == "dnf"
        assert body["affects_taste"] is False
        assert body["dnf_stopped_at"] == "Page 92"
        assert body.get("defer_until") is None

        # Not in Waiting view and never woken automatically.
        waiting = client.get("/api/recommendations?status=waiting", headers=headers)
        assert waiting.status_code == 200
        assert all(item["id"] != cid for item in waiting.json())
        assert wake_due_deferrals() == 0

        # Clear stopping note via DELETE endpoint.
        cleared = client.delete(
            f"/api/recommendations/{cid}/dnf-stopped-at", headers=headers
        )
        assert cleared.status_code == 200, cleared.text
        assert cleared.json()["dnf_stopped_at"] is None
        with connect() as con:
            note = con.execute(
                "SELECT dnf_stopped_at FROM candidates WHERE id=?", (cid,)
            ).fetchone()["dnf_stopped_at"]
        assert note is None


def test_dnf_stopped_at_validation_and_wake_now_undo() -> None:
    initialize(seed_demo=False)
    cid = _insert_candidate(title="Long Bookmark", author="C. Author", status="recommended")
    retry_date = _future_iso(21)

    with TestClient(app) as client:
        headers = authenticated_headers()

        # > 120 chars rejected
        too_long = client.post(
            f"/api/recommendations/{cid}/feedback",
            json={
                "action": "dnf",
                "dnf_reason": "wrong_mood",
                "dnf_stopped_at": "x" * 121,
            },
            headers=headers,
        )
        assert too_long.status_code == 422

        # dnf_stopped_at on non-dnf action rejected
        wrong_action = client.post(
            f"/api/recommendations/{cid}/feedback",
            json={"action": "save", "dnf_stopped_at": "Chapter 2"},
            headers=headers,
        )
        assert wrong_action.status_code == 422

        # Schedule situational DNF from recommended -> defaults return status to saved
        paused = client.post(
            f"/api/recommendations/{cid}/feedback",
            json={
                "action": "dnf",
                "dnf_reason": "loan_expired",
                "defer_until": retry_date,
                "dnf_stopped_at": "Chapter 4",
            },
            headers=headers,
        )
        assert paused.status_code == 200, paused.text
        assert paused.json()["defer_return_status"] == "saved"

        # Wake now via restore moves to saved, clears defer_until, keeps dnf_stopped_at
        woke = client.post(
            f"/api/recommendations/{cid}/feedback",
            json={"action": "restore"},
            headers=headers,
        )
        assert woke.status_code == 200, woke.text
        woke_body = woke.json()
        assert woke_body["status"] == "saved"
        assert woke_body["defer_until"] is None
        assert woke_body["dnf_stopped_at"] == "Chapter 4"
        wake_decision_id = woke_body["decision_id"]

        # Undoing Wake now restores scheduled situational DNF with defer_until & dnf_stopped_at
        undone = client.post(
            f"/api/recommendations/{cid}/undo",
            json={"decision_id": wake_decision_id},
            headers=headers,
        )
        assert undone.status_code == 200, undone.text
        undone_body = undone.json()
        assert undone_body["status"] == "dnf"
        assert undone_body["defer_until"] == retry_date
        assert undone_body["defer_return_status"] == "saved"
        assert undone_body["dnf_stopped_at"] == "Chapter 4"


@pytest.mark.parametrize("action", ["restore", "reject", "maybe_later"])
def test_bulk_feedback_and_undo_keep_stopping_note(action: str) -> None:
    initialize(seed_demo=False)
    cid = _insert_candidate(title="The Kept Page", author="A. Okafor")
    with transaction() as con:
        con.execute(
            "UPDATE candidates SET dnf_stopped_at='Chapter 8' WHERE id=?", (cid,)
        )

    def _note() -> str | None:
        with connect() as con:
            return con.execute(
                "SELECT dnf_stopped_at FROM candidates WHERE id=?", (cid,)
            ).fetchone()[0]

    with TestClient(app) as client:
        headers = authenticated_headers()
        body = {"ids": [cid], "action": action}
        if action == "maybe_later":
            body |= {"defer_until": _future_iso(30), "defer_reason": "date"}
        resp = client.post(
            "/api/recommendations/bulk-feedback", json=body, headers=headers
        )
        assert resp.status_code == 200, resp.text
        # Same outcome as the single-book action: only a snooze keeps the note.
        assert _note() == ("Chapter 8" if action == "maybe_later" else None)

        undo = client.post(
            "/api/recommendations/bulk-undo",
            json={"decisions": resp.json()["decisions"]},
            headers=headers,
        )
        assert undo.status_code == 200, undo.text
        assert _note() == "Chapter 8"


@pytest.mark.parametrize(
    ("return_status", "quality_status"),
    [
        ("saved", "accepted"),
        ("imported", "pending"),
    ],
)
def test_single_restore_scheduled_situational_dnf_preserves_outcome_and_undo(
    return_status: str,
    quality_status: str,
) -> None:
    initialize(seed_demo=False)
    assert is_on_shortlist("dnf", return_status) is False

    cid = _insert_candidate(
        title=f"Paused {return_status}",
        author="D. Lin",
        status="recommended",
        quality_status=quality_status,
    )
    run_id = _seed_discover_run([cid])
    retry_date = _future_iso(14)

    with TestClient(app) as client:
        headers = authenticated_headers()

        save_resp = client.post(
            f"/api/recommendations/{cid}/feedback",
            json={"action": "save", "run_id": run_id},
            headers=headers,
        )
        assert save_resp.status_code == 200, save_resp.text
        if return_status == "imported":
            with transaction() as con:
                con.execute(
                    "UPDATE candidates SET status='imported' WHERE id=?", (cid,)
                )
        assert _live_explicit_outcomes(cid) == [
            {"label": 1.0, "label_kind": "explicit_feedback", "run_id": run_id}
        ]

        dnf_resp = client.post(
            f"/api/recommendations/{cid}/feedback",
            json={
                "action": "dnf",
                "dnf_reason": "loan_expired",
                "defer_until": retry_date,
                "dnf_stopped_at": "Chapter 6",
            },
            headers=headers,
        )
        assert dnf_resp.status_code == 200, dnf_resp.text
        assert dnf_resp.json()["defer_return_status"] == return_status
        assert _live_explicit_outcomes(cid) == [
            {"label": 1.0, "label_kind": "explicit_feedback", "run_id": run_id}
        ]

        wake_resp = client.post(
            f"/api/recommendations/{cid}/feedback",
            json={"action": "restore"},
            headers=headers,
        )
        assert wake_resp.status_code == 200, wake_resp.text
        wake_body = wake_resp.json()
        assert wake_body["status"] == return_status
        assert wake_body["defer_until"] is None
        assert wake_body["dnf_stopped_at"] == "Chapter 6"
        wake_decision_id = wake_body["decision_id"]

        with connect() as con:
            logged_action = con.execute(
                "SELECT action FROM feedback WHERE id=?", (wake_decision_id,)
            ).fetchone()["action"]
        assert logged_action == "pause"
        assert _live_explicit_outcomes(cid) == [
            {"label": 1.0, "label_kind": "explicit_feedback", "run_id": run_id}
        ]

        undo_resp = client.post(
            f"/api/recommendations/{cid}/undo",
            json={"decision_id": wake_decision_id},
            headers=headers,
        )
        assert undo_resp.status_code == 200, undo_resp.text
        undo_body = undo_resp.json()
        assert undo_body["status"] == "dnf"
        assert undo_body["defer_until"] == retry_date
        assert undo_body["defer_return_status"] == return_status
        assert undo_body["dnf_reason"] == "loan_expired"
        assert undo_body["affects_taste"] is False
        assert undo_body["dnf_stopped_at"] == "Chapter 6"

        snap = _candidate_snapshot(cid)
        assert snap["status"] == "dnf"
        assert snap["defer_until"] == retry_date
        assert snap["defer_return_status"] == return_status
        assert snap["dnf_reason"] == "loan_expired"
        assert snap["affects_taste"] == 0
        assert snap["dnf_stopped_at"] == "Chapter 6"
        assert _live_explicit_outcomes(cid) == [
            {"label": 1.0, "label_kind": "explicit_feedback", "run_id": run_id}
        ]


def test_bulk_restore_scheduled_situational_dnf_handles_accepted_and_unaccepted_imported() -> None:
    initialize(seed_demo=False)
    saved_cid = _insert_candidate(
        title="Accepted Saved Paused",
        author="E. Stone",
        status="recommended",
        quality_status="accepted",
    )
    imported_cid = _insert_candidate(
        title="Unaccepted Imported Paused",
        author="F. Morales",
        status="recommended",
        quality_status="pending",
    )
    run_id = _seed_discover_run([saved_cid, imported_cid])
    retry_date = _future_iso(12)

    with TestClient(app) as client:
        headers = authenticated_headers()

        for cid, target_shortlist in ((saved_cid, "saved"), (imported_cid, "imported")):
            save_resp = client.post(
                f"/api/recommendations/{cid}/feedback",
                json={"action": "save", "run_id": run_id},
                headers=headers,
            )
            assert save_resp.status_code == 200, save_resp.text
            if target_shortlist == "imported":
                with transaction() as con:
                    con.execute(
                        "UPDATE candidates SET status='imported' WHERE id=?", (cid,)
                    )
            dnf_resp = client.post(
                f"/api/recommendations/{cid}/feedback",
                json={
                    "action": "dnf",
                    "dnf_reason": "loan_expired",
                    "defer_until": retry_date,
                    "dnf_stopped_at": f"Page {cid * 10}",
                },
                headers=headers,
            )
            assert dnf_resp.status_code == 200, dnf_resp.text
            assert dnf_resp.json()["defer_return_status"] == target_shortlist

        bulk_wake = client.post(
            "/api/recommendations/bulk-feedback",
            json={"ids": [saved_cid, imported_cid], "action": "restore"},
            headers=headers,
        )
        assert bulk_wake.status_code == 200, bulk_wake.text
        decisions = bulk_wake.json()["decisions"]
        assert len(decisions) == 2

        saved_snap = _candidate_snapshot(saved_cid)
        assert saved_snap["status"] == "saved"
        assert saved_snap["defer_until"] is None
        assert saved_snap["defer_return_status"] is None
        assert saved_snap["dnf_stopped_at"] == f"Page {saved_cid * 10}"

        imported_snap = _candidate_snapshot(imported_cid)
        assert imported_snap["status"] == "imported"
        assert imported_snap["defer_until"] is None
        assert imported_snap["defer_return_status"] is None
        assert imported_snap["dnf_stopped_at"] == f"Page {imported_cid * 10}"

        for cid in (saved_cid, imported_cid):
            assert _live_explicit_outcomes(cid) == [
                {"label": 1.0, "label_kind": "explicit_feedback", "run_id": run_id}
            ]

        bulk_undo = client.post(
            "/api/recommendations/bulk-undo",
            json={"decisions": decisions},
            headers=headers,
        )
        assert bulk_undo.status_code == 200, bulk_undo.text

        for cid, expected_return in ((saved_cid, "saved"), (imported_cid, "imported")):
            snap = _candidate_snapshot(cid)
            assert snap["status"] == "dnf"
            assert snap["defer_until"] == retry_date
            assert snap["defer_return_status"] == expected_return
            assert snap["dnf_reason"] == "loan_expired"
            assert snap["affects_taste"] == 0
            assert snap["dnf_stopped_at"] == f"Page {cid * 10}"
            assert _live_explicit_outcomes(cid) == [
                {"label": 1.0, "label_kind": "explicit_feedback", "run_id": run_id}
            ]


@pytest.mark.parametrize("bulk", [False, True])
@pytest.mark.parametrize("return_status", ["saved", "imported"])
def test_maybe_later_resnooze_on_scheduled_situational_dnf_preserves_state_and_undo(
    bulk: bool,
    return_status: str,
) -> None:
    initialize(seed_demo=False)
    cid = _insert_candidate(
        title=f"Resnooze {'Bulk' if bulk else 'Single'} {return_status}",
        author="G. Patel",
        status="recommended",
        quality_status="pending" if return_status == "imported" else "accepted",
    )
    run_id = _seed_discover_run([cid])
    initial_retry = _future_iso(10)
    resnooze_date = _future_iso(30)

    with TestClient(app) as client:
        headers = authenticated_headers()

        save_resp = client.post(
            f"/api/recommendations/{cid}/feedback",
            json={"action": "save", "run_id": run_id},
            headers=headers,
        )
        assert save_resp.status_code == 200, save_resp.text
        if return_status == "imported":
            with transaction() as con:
                con.execute(
                    "UPDATE candidates SET status='imported' WHERE id=?", (cid,)
                )

        dnf_resp = client.post(
            f"/api/recommendations/{cid}/feedback",
            json={
                "action": "dnf",
                "dnf_reason": "wrong_mood",
                "defer_until": initial_retry,
                "dnf_stopped_at": "Chapter 3",
            },
            headers=headers,
        )
        assert dnf_resp.status_code == 200, dnf_resp.text
        assert dnf_resp.json()["defer_return_status"] == return_status

        if bulk:
            resnooze_resp = client.post(
                "/api/recommendations/bulk-feedback",
                json={
                    "ids": [cid],
                    "action": "maybe_later",
                    "defer_until": resnooze_date,
                    "defer_reason": "date",
                },
                headers=headers,
            )
            assert resnooze_resp.status_code == 200, resnooze_resp.text
            decisions = resnooze_resp.json()["decisions"]
            decision_id = decisions[0]["decision_id"]
        else:
            resnooze_resp = client.post(
                f"/api/recommendations/{cid}/feedback",
                json={
                    "action": "maybe_later",
                    "defer_until": resnooze_date,
                    "defer_reason": "date",
                },
                headers=headers,
            )
            assert resnooze_resp.status_code == 200, resnooze_resp.text
            resnooze_body = resnooze_resp.json()
            assert resnooze_body["status"] == "maybe_later"
            assert resnooze_body["defer_until"] == resnooze_date
            assert resnooze_body["defer_return_status"] == return_status
            assert resnooze_body["dnf_stopped_at"] == "Chapter 3"
            decision_id = resnooze_body["decision_id"]

        snap = _candidate_snapshot(cid)
        assert snap["status"] == "maybe_later"
        assert snap["defer_until"] == resnooze_date
        assert snap["defer_return_status"] == return_status
        assert snap["dnf_stopped_at"] == "Chapter 3"
        assert _live_explicit_outcomes(cid) == [
            {"label": 1.0, "label_kind": "explicit_feedback", "run_id": run_id}
        ]
        with connect() as con:
            logged_action = con.execute(
                "SELECT action FROM feedback WHERE id=?", (decision_id,)
            ).fetchone()["action"]
        assert logged_action == "pause"

        if bulk:
            undo_resp = client.post(
                "/api/recommendations/bulk-undo",
                json={"decisions": decisions},
                headers=headers,
            )
            assert undo_resp.status_code == 200, undo_resp.text
        else:
            undo_resp = client.post(
                f"/api/recommendations/{cid}/undo",
                json={"decision_id": decision_id},
                headers=headers,
            )
            assert undo_resp.status_code == 200, undo_resp.text
            undo_body = undo_resp.json()
            assert undo_body["status"] == "dnf"
            assert undo_body["defer_until"] == initial_retry
            assert undo_body["defer_return_status"] == return_status
            assert undo_body["dnf_reason"] == "wrong_mood"
            assert undo_body["affects_taste"] is False
            assert undo_body["dnf_stopped_at"] == "Chapter 3"

        restored_snap = _candidate_snapshot(cid)
        assert restored_snap["status"] == "dnf"
        assert restored_snap["defer_until"] == initial_retry
        assert restored_snap["defer_return_status"] == return_status
        assert restored_snap["dnf_reason"] == "wrong_mood"
        assert restored_snap["affects_taste"] == 0
        assert restored_snap["dnf_stopped_at"] == "Chapter 3"
        assert _live_explicit_outcomes(cid) == [
            {"label": 1.0, "label_kind": "explicit_feedback", "run_id": run_id}
        ]
