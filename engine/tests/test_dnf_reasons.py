from __future__ import annotations

import csv
import io
import json
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from auth_helpers import authenticated_headers

from afterword_engine import database as db_module
from afterword_engine.config import settings
from afterword_engine.database import (
    DNF_REASON_MIGRATION_VERSION,
    MIGRATIONS,
    OWNED_FORMAT_MIGRATION_VERSION,
    connect,
    initialize,
    reset_profile_history,
    transaction,
)
from afterword_engine.evaluation import load_rows
from afterword_engine.learning import create_recommendation_run
from afterword_engine.library_export import (
    LIBRARY_CSV_HEADERS,
    build_library_export_payload,
    export_library_csv,
)
from afterword_engine.main import app


def _insert_candidate_with_impression(
    *,
    title: str,
    author: str,
    status: str = "recommended",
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
                "INSERT INTO candidates(title, author, description, source_id, status, score, normalized_key) "
                "VALUES(?, ?, 'A compelling book.', ?, ?, 84.0, ?)",
                (title, author, src_id, status, key),
            ).lastrowid
        )
        con.execute(
            "INSERT OR REPLACE INTO candidate_quality(candidate_id, quality_status, quality_score, flags_json) "
            "VALUES(?, 'accepted', 1.0, '[]')",
            (cid,),
        )
    run_id = create_recommendation_run([{"id": cid, "score": 84.0}])
    assert run_id is not None
    return cid, run_id


@pytest.mark.parametrize("start_version", [57, 58])
def test_upgrade_preserves_legacy_dnf_rows_and_notes(
    start_version: int,
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    assert OWNED_FORMAT_MIGRATION_VERSION == 57
    assert DNF_REASON_MIGRATION_VERSION == 59
    assert DNF_REASON_MIGRATION_VERSION <= MIGRATIONS[-1][0]

    monkeypatch.setattr(settings, "db", str(tmp_path / "upgrade.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    full_migrations = list(MIGRATIONS)
    monkeypatch.setattr(
        db_module,
        "MIGRATIONS",
        [entry for entry in full_migrations if entry[0] <= start_version],
    )
    initialize(seed_demo=False)

    with connect() as con:
        cand_cols_before = {
            str(col[1]) for col in con.execute("PRAGMA table_info(candidates)").fetchall()
        }
        fb_cols_before = {
            str(col[1]) for col in con.execute("PRAGMA table_info(feedback)").fetchall()
        }
        assert "dnf_reason" not in cand_cols_before
        assert "affects_taste" not in cand_cols_before
        assert "dnf_reason" not in fb_cols_before
        assert "affects_taste" not in fb_cols_before
        assert {"owned", "book_format"}.issubset(cand_cols_before)
        read_cols_before = {
            str(col[1]) for col in con.execute("PRAGMA table_info(reads)").fetchall()
        }
        assert {"owned", "book_format"}.issubset(read_cols_before)

        read_print_id = int(
            con.execute(
                "INSERT INTO reads(title, author, rating, source, owned, book_format) "
                "VALUES('Owned Hardcover', 'Read Author', 5.0, 'manual', 1, 'print')"
            ).lastrowid
        )
        read_ebook_id = int(
            con.execute(
                "INSERT INTO reads(title, author, rating, source, owned, book_format) "
                "VALUES('Borrowed Ebook', 'Read Author Two', 4.0, 'manual', 0, 'ebook')"
            ).lastrowid
        )
        cid = int(
            con.execute(
                "INSERT INTO candidates(title, author, status, owned, book_format, normalized_key) "
                "VALUES('Legacy DNF Book', 'Old Author', 'dnf', 1, 'audiobook', 'legacy dnf book::old author')"
            ).lastrowid
        )
        saved_cid = int(
            con.execute(
                "INSERT INTO candidates(title, author, status, owned, book_format, normalized_key) "
                "VALUES('Owned Shortlist Book', 'Saved Author', 'saved', 1, 'print', 'owned shortlist book::saved author')"
            ).lastrowid
        )
        fb_id = int(
            con.execute(
                "INSERT INTO feedback(candidate_id, action, previous_status) VALUES(?, 'dnf', 'saved')",
                (cid,),
            ).lastrowid
        )
        con.execute("UPDATE candidates SET note='Keep' WHERE id=?", (cid,))
        if start_version == 58:
            con.execute(
                "INSERT INTO book_quotes(read_id, quote_text, note) VALUES (?, 'Text', 'Remember')",
                (read_print_id,),
            )
        con.commit()

    monkeypatch.setattr(db_module, "MIGRATIONS", full_migrations)
    initialize(seed_demo=False)
    initialize(seed_demo=False)

    with connect() as con:
        assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert not con.execute("PRAGMA foreign_key_check").fetchall()
        assert con.execute("SELECT note FROM candidates WHERE id=?", (cid,)).fetchone()[0] == "Keep"
        if start_version == 58:
            assert con.execute(
                "SELECT note FROM book_quotes WHERE read_id=?", (read_print_id,)
            ).fetchone()[0] == "Remember"
        applied_versions = [
            int(row["version"])
            for row in con.execute(
                "SELECT version FROM schema_migrations ORDER BY version"
            ).fetchall()
        ]
        assert applied_versions == list(range(1, len(MIGRATIONS) + 1))

        cand_cols_after = {
            str(col[1]) for col in con.execute("PRAGMA table_info(candidates)").fetchall()
        }
        fb_cols_after = {
            str(col[1]) for col in con.execute("PRAGMA table_info(feedback)").fetchall()
        }
        assert {"dnf_reason", "affects_taste", "owned", "book_format"}.issubset(cand_cols_after)
        assert {"dnf_reason", "affects_taste"}.issubset(fb_cols_after)

        read_print = con.execute(
            "SELECT owned, book_format FROM reads WHERE id=?",
            (read_print_id,),
        ).fetchone()
        assert (int(read_print["owned"]), read_print["book_format"]) == (1, "print")
        read_ebook = con.execute(
            "SELECT owned, book_format FROM reads WHERE id=?",
            (read_ebook_id,),
        ).fetchone()
        assert (int(read_ebook["owned"]), read_ebook["book_format"]) == (0, "ebook")

        row = con.execute(
            "SELECT status, owned, book_format, dnf_reason, affects_taste FROM candidates WHERE id=?",
            (cid,),
        ).fetchone()
        assert row["status"] == "dnf"
        assert int(row["owned"]) == 1
        assert row["book_format"] == "audiobook"
        assert row["dnf_reason"] is None
        assert row["affects_taste"] is None

        saved_row = con.execute(
            "SELECT status, owned, book_format, dnf_reason, affects_taste FROM candidates WHERE id=?",
            (saved_cid,),
        ).fetchone()
        assert saved_row["status"] == "saved"
        assert int(saved_row["owned"]) == 1
        assert saved_row["book_format"] == "print"
        assert saved_row["dnf_reason"] is None
        assert saved_row["affects_taste"] is None

        fb_row = con.execute(
            "SELECT action, dnf_reason, affects_taste FROM feedback WHERE id=?",
            (fb_id,),
        ).fetchone()
        assert fb_row["action"] == "dnf"
        assert fb_row["dnf_reason"] is None
        assert fb_row["affects_taste"] is None


def test_dnf_feedback_situational_vs_taste_and_legacy_outcomes():
    with TestClient(app) as client:
        headers = authenticated_headers()

        # 1. Situational preset: loan_expired defaults affects_taste=False and writes NO 0.0 outcome
        loan_cid, loan_run = _insert_candidate_with_impression(
            title="Library Loan Novel", author="Author One", status="saved"
        )
        resp_loan = client.post(
            f"/api/recommendations/{loan_cid}/feedback",
            json={"action": "dnf", "run_id": loan_run, "dnf_reason": "loan_expired"},
            headers=headers,
        )
        assert resp_loan.status_code == 200
        body_loan = resp_loan.json()
        assert body_loan["status"] == "dnf"
        assert body_loan["dnf_reason"] == "loan_expired"
        assert body_loan["affects_taste"] is False

        with connect() as con:
            outcomes_loan = con.execute(
                "SELECT o.label, o.label_kind FROM recommendation_outcomes o "
                "JOIN recommendation_impressions i ON i.id = o.impression_id "
                "WHERE i.candidate_id=?",
                (loan_cid,),
            ).fetchall()
            assert outcomes_loan == []

            ev_loan = con.execute(
                "SELECT metadata FROM recommendation_events WHERE candidate_id=? AND event_type='dnf'",
                (loan_cid,),
            ).fetchone()
            assert json.loads(ev_loan["metadata"]) == {
                "dnf_reason": "loan_expired",
                "affects_taste": False,
            }

        # 2. Taste preset: pacing defaults affects_taste=True and writes 0.0 outcome with label_kind='dnf'
        pacing_cid, pacing_run = _insert_candidate_with_impression(
            title="Slow Paced Epic", author="Author Two", status="saved"
        )
        resp_pacing = client.post(
            f"/api/recommendations/{pacing_cid}/feedback",
            json={"action": "dnf", "run_id": pacing_run, "dnf_reason": "pacing"},
            headers=headers,
        )
        assert resp_pacing.status_code == 200
        body_pacing = resp_pacing.json()
        assert body_pacing["status"] == "dnf"
        assert body_pacing["dnf_reason"] == "pacing"
        assert body_pacing["affects_taste"] is True

        with connect() as con:
            outcomes_pacing = con.execute(
                "SELECT o.label, o.label_kind FROM recommendation_outcomes o "
                "JOIN recommendation_impressions i ON i.id = o.impression_id "
                "WHERE i.candidate_id=?",
                (pacing_cid,),
            ).fetchall()
            assert len(outcomes_pacing) == 1
            assert outcomes_pacing[0]["label"] == 0.0
            assert outcomes_pacing[0]["label_kind"] == "dnf"

        # 3. Backwards-compatible reasonless DNF defaults affects_taste=True and writes 0.0 outcome
        flat_cid, flat_run = _insert_candidate_with_impression(
            title="Flat DNF Book", author="Author Three", status="recommended"
        )
        resp_flat = client.post(
            f"/api/recommendations/{flat_cid}/feedback",
            json={"action": "dnf", "run_id": flat_run},
            headers=headers,
        )
        assert resp_flat.status_code == 200
        body_flat = resp_flat.json()
        assert body_flat["status"] == "dnf"
        assert body_flat["dnf_reason"] is None
        assert body_flat["affects_taste"] is True

        with connect() as con:
            outcomes_flat = con.execute(
                "SELECT o.label, o.label_kind FROM recommendation_outcomes o "
                "JOIN recommendation_impressions i ON i.id = o.impression_id "
                "WHERE i.candidate_id=?",
                (flat_cid,),
            ).fetchall()
            assert len(outcomes_flat) == 1
            assert outcomes_flat[0]["label"] == 0.0
            assert outcomes_flat[0]["label_kind"] == "dnf"

        # 4. Explicit override: loan_expired with affects_taste=True writes 0.0 outcome
        override_cid, override_run = _insert_candidate_with_impression(
            title="Override DNF Book", author="Author Four", status="saved"
        )
        resp_override = client.post(
            f"/api/recommendations/{override_cid}/feedback",
            json={
                "action": "dnf",
                "run_id": override_run,
                "dnf_reason": "loan_expired",
                "affects_taste": True,
            },
            headers=headers,
        )
        assert resp_override.status_code == 200
        assert resp_override.json()["affects_taste"] is True
        with connect() as con:
            outcomes_override = con.execute(
                "SELECT o.label, o.label_kind FROM recommendation_outcomes o "
                "JOIN recommendation_impressions i ON i.id = o.impression_id "
                "WHERE i.candidate_id=?",
                (override_cid,),
            ).fetchall()
            assert len(outcomes_override) == 1
            assert outcomes_override[0]["label"] == 0.0
            assert outcomes_override[0]["label_kind"] == "dnf"

        # 5. Invalid dnf_reason rejected cleanly
        bad_resp = client.post(
            f"/api/recommendations/{loan_cid}/feedback",
            json={"action": "dnf", "dnf_reason": "not_a_real_reason"},
            headers=headers,
        )
        assert bad_resp.status_code == 422

        # 6. Offline evaluation replay treats situational DNF as unlabeled (neutral) and taste/flat DNF as 0.0
        replayed = load_rows(settings.db)
        by_cid = {int(item["candidate_id"]): item for item in replayed}
        assert by_cid[loan_cid]["label"] is None
        assert by_cid[loan_cid]["label_kind"] is None
        assert by_cid[pacing_cid]["label"] == 0.0
        assert by_cid[pacing_cid]["label_kind"] == "dnf"
        assert by_cid[flat_cid]["label"] == 0.0
        assert by_cid[flat_cid]["label_kind"] == "dnf"
        assert by_cid[override_cid]["label"] == 0.0
        assert by_cid[override_cid]["label_kind"] == "dnf"


def test_dnf_metadata_clears_on_shortlist_restore_read_and_restores_on_undo():
    with TestClient(app) as client:
        headers = authenticated_headers()

        cid, run_id = _insert_candidate_with_impression(
            title="Paused To Revisit", author="Calm Reader", status="saved"
        )
        dnf_resp = client.post(
            f"/api/recommendations/{cid}/feedback",
            json={"action": "dnf", "run_id": run_id, "dnf_reason": "wrong_mood"},
            headers=headers,
        )
        assert dnf_resp.status_code == 200
        assert dnf_resp.json()["dnf_reason"] == "wrong_mood"
        assert dnf_resp.json()["affects_taste"] is False

        # Shortlist clears dnf_reason and affects_taste
        save_resp = client.post(
            f"/api/recommendations/{cid}/feedback",
            json={"action": "save"},
            headers=headers,
        )
        assert save_resp.status_code == 200
        save_body = save_resp.json()
        assert save_body["status"] == "saved"
        assert save_body["dnf_reason"] is None
        assert save_body["affects_taste"] is None

        with connect() as con:
            row = con.execute(
                "SELECT status, dnf_reason, affects_taste FROM candidates WHERE id=?",
                (cid,),
            ).fetchone()
            assert row["status"] == "saved"
            assert row["dnf_reason"] is None
            assert row["affects_taste"] is None

        # Undoing the shortlist restores dnf_reason='wrong_mood', affects_taste=False, and writes NO 0.0 outcome
        undo_resp = client.post(
            f"/api/recommendations/{cid}/undo",
            json={"decision_id": save_body["decision_id"]},
            headers=headers,
        )
        assert undo_resp.status_code == 200
        undo_body = undo_resp.json()
        assert undo_body["status"] == "dnf"
        assert undo_body["dnf_reason"] == "wrong_mood"
        assert undo_body["affects_taste"] is False

        with connect() as con:
            row = con.execute(
                "SELECT status, dnf_reason, affects_taste FROM candidates WHERE id=?",
                (cid,),
            ).fetchone()
            assert row["status"] == "dnf"
            assert row["dnf_reason"] == "wrong_mood"
            assert row["affects_taste"] == 0
            dnf_outcomes = con.execute(
                "SELECT o.label, o.label_kind FROM recommendation_outcomes o "
                "JOIN recommendation_impressions i ON i.id = o.impression_id "
                "WHERE i.candidate_id=? AND o.label_kind='dnf'",
                (cid,),
            ).fetchall()
            assert dnf_outcomes == []

        # Mark read clears dnf_reason and affects_taste
        read_resp = client.post(
            f"/api/recommendations/{cid}/read",
            json={"rating": 4.5},
            headers=headers,
        )
        assert read_resp.status_code == 200
        with connect() as con:
            row = con.execute(
                "SELECT status, dnf_reason, affects_taste FROM candidates WHERE id=?",
                (cid,),
            ).fetchone()
            assert row["status"] == "read"
            assert row["dnf_reason"] is None
            assert row["affects_taste"] is None


def test_library_export_includes_structured_dnf_reason_and_affects_taste():
    with TestClient(app) as client:
        headers = authenticated_headers()

        loan_cid, _ = _insert_candidate_with_impression(
            title="Exported Paused Book", author="Author A", status="saved"
        )
        pacing_cid, _ = _insert_candidate_with_impression(
            title="Exported Pacing Book", author="Author B", status="saved"
        )
        legacy_cid, _ = _insert_candidate_with_impression(
            title="Exported Legacy DNF", author="Author C", status="dnf"
        )
        client.post(
            f"/api/recommendations/{loan_cid}/feedback",
            json={"action": "dnf", "dnf_reason": "loan_expired"},
            headers=headers,
        )
        client.post(
            f"/api/recommendations/{pacing_cid}/feedback",
            json={"action": "dnf", "dnf_reason": "pacing"},
            headers=headers,
        )

        payload = build_library_export_payload()
        decisions_by_title = {item["title"]: item for item in payload["decisions"]}
        assert decisions_by_title["Exported Paused Book"]["dnf_reason"] == "loan_expired"
        assert decisions_by_title["Exported Paused Book"]["affects_taste"] is False
        assert decisions_by_title["Exported Pacing Book"]["dnf_reason"] == "pacing"
        assert decisions_by_title["Exported Pacing Book"]["affects_taste"] is True
        assert decisions_by_title["Exported Legacy DNF"]["dnf_reason"] is None
        assert decisions_by_title["Exported Legacy DNF"]["affects_taste"] is None

        csv_text = export_library_csv(payload)
        rows = list(csv.reader(io.StringIO(csv_text)))
        assert tuple(rows[0]) == LIBRARY_CSV_HEADERS
        assert "DNF Reason" in LIBRARY_CSV_HEADERS
        assert "DNF Affects Taste" in LIBRARY_CSV_HEADERS
        reason_idx = LIBRARY_CSV_HEADERS.index("DNF Reason")
        affects_idx = LIBRARY_CSV_HEADERS.index("DNF Affects Taste")
        csv_by_title = {r[0]: r for r in rows[1:]}
        assert csv_by_title["Exported Paused Book"][reason_idx] == "loan_expired"
        assert csv_by_title["Exported Paused Book"][affects_idx] == "false"
        assert csv_by_title["Exported Pacing Book"][reason_idx] == "pacing"
        assert csv_by_title["Exported Pacing Book"][affects_idx] == "true"
        assert csv_by_title["Exported Legacy DNF"][reason_idx] == ""
        assert csv_by_title["Exported Legacy DNF"][affects_idx] == ""
        assert legacy_cid > 0


def test_reset_profile_history_clears_dnf_reason_and_affects_taste():
    with TestClient(app) as client:
        headers = authenticated_headers()

        taste_cid, _ = _insert_candidate_with_impression(
            title="Reset Taste DNF", author="Author One", status="recommended"
        )
        nontaste_cid, _ = _insert_candidate_with_impression(
            title="Reset Mood DNF", author="Author Two", status="recommended"
        )
        rejected_cid, _ = _insert_candidate_with_impression(
            title="Reset Rejected DNF", author="Author Three", status="dnf"
        )
        saved_cid, _ = _insert_candidate_with_impression(
            title="Reset Saved Book", author="Author Four", status="saved"
        )
        imported_cid, _ = _insert_candidate_with_impression(
            title="Reset Imported Book", author="Author Five", status="imported"
        )

        resp_1 = client.post(
            f"/api/recommendations/{taste_cid}/feedback",
            json={"action": "dnf", "dnf_reason": "pacing", "affects_taste": True},
            headers=headers,
        )
        assert resp_1.status_code == 200
        resp_2 = client.post(
            f"/api/recommendations/{nontaste_cid}/feedback",
            json={"action": "dnf", "dnf_reason": "wrong_mood", "affects_taste": False},
            headers=headers,
        )
        assert resp_2.status_code == 200

        with transaction() as con:
            con.execute(
                "UPDATE candidates SET dnf_reason='writing_style', affects_taste=1 WHERE id=?",
                (rejected_cid,),
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='rejected', quality_score=0.0 "
                "WHERE candidate_id=?",
                (rejected_cid,),
            )

        summary = reset_profile_history()
        assert summary["reset"] is True

        with connect() as con:
            rows_by_id = {
                int(row["id"]): dict(row)
                for row in con.execute(
                    "SELECT id, status, dnf_reason, affects_taste FROM candidates "
                    "WHERE id IN (?, ?, ?, ?, ?)",
                    (taste_cid, nontaste_cid, rejected_cid, saved_cid, imported_cid),
                ).fetchall()
            }

        assert rows_by_id[taste_cid]["status"] == "new"
        assert rows_by_id[taste_cid]["dnf_reason"] is None
        assert rows_by_id[taste_cid]["affects_taste"] is None

        assert rows_by_id[nontaste_cid]["status"] == "new"
        assert rows_by_id[nontaste_cid]["dnf_reason"] is None
        assert rows_by_id[nontaste_cid]["affects_taste"] is None

        assert rows_by_id[rejected_cid]["status"] == "rejected"
        assert rows_by_id[rejected_cid]["dnf_reason"] is None
        assert rows_by_id[rejected_cid]["affects_taste"] is None

        assert rows_by_id[saved_cid]["status"] == "saved"
        assert rows_by_id[saved_cid]["dnf_reason"] is None
        assert rows_by_id[saved_cid]["affects_taste"] is None

        assert rows_by_id[imported_cid]["status"] == "imported"
        assert rows_by_id[imported_cid]["dnf_reason"] is None
        assert rows_by_id[imported_cid]["affects_taste"] is None


def test_dnf_event_affects_taste_and_feedback_metadata_helpers():
    from afterword_engine.dnf_reasons import (
        dnf_event_affects_taste,
        serialize_dnf_feedback_metadata,
    )

    # Legacy reasonless DNFs default to True
    assert dnf_event_affects_taste({"event_type": "dnf"}) is True
    assert dnf_event_affects_taste({"event_type": "dnf", "metadata": None}) is True
    assert dnf_event_affects_taste({"event_type": "dnf", "metadata": ""}) is True
    assert dnf_event_affects_taste({"event_type": "dnf", "metadata": "not-json"}) is True
    assert dnf_event_affects_taste(None) is True

    # Situational vs taste presets (JSON string and Mapping metadata)
    assert dnf_event_affects_taste(
        {"event_type": "dnf", "metadata": json.dumps({"dnf_reason": "loan_expired"})}
    ) is False
    assert dnf_event_affects_taste(
        {"event_type": "dnf", "metadata": {"dnf_reason": "wrong_mood"}}
    ) is False
    assert dnf_event_affects_taste(
        {"event_type": "dnf", "metadata": json.dumps({"dnf_reason": "pacing"})}
    ) is True
    assert dnf_event_affects_taste(
        {"event_type": "dnf", "metadata": {"dnf_reason": "writing_style"}}
    ) is True

    # Explicit overrides take precedence over preset defaults
    assert dnf_event_affects_taste(
        {
            "event_type": "dnf",
            "metadata": json.dumps({"dnf_reason": "loan_expired", "affects_taste": True}),
        }
    ) is True
    assert dnf_event_affects_taste(
        {
            "event_type": "dnf",
            "metadata": json.dumps({"dnf_reason": "pacing", "affects_taste": False}),
        }
    ) is False
    assert dnf_event_affects_taste(
        {"event_type": "dnf", "metadata": {"affects_taste": 0}}
    ) is False
    assert dnf_event_affects_taste(
        {"event_type": "dnf", "metadata": {"affects_taste": 1}}
    ) is True

    # Feedback metadata serializer
    assert serialize_dnf_feedback_metadata(None, None) is None
    assert json.loads(serialize_dnf_feedback_metadata("loan_expired", 0) or "{}") == {
        "dnf_reason": "loan_expired",
        "affects_taste": False,
    }
    assert json.loads(serialize_dnf_feedback_metadata("wrong_mood", None) or "{}") == {
        "dnf_reason": "wrong_mood",
        "affects_taste": None,
    }
    assert json.loads(serialize_dnf_feedback_metadata("pacing", 1) or "{}") == {
        "dnf_reason": "pacing",
        "affects_taste": True,
    }


def test_load_interaction_events_preserves_dnf_metadata_on_feedback_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from afterword_engine.dnf_reasons import dnf_event_affects_taste
    from afterword_engine.interaction_personalization import load_interaction_events

    monkeypatch.setattr(settings, "db", str(tmp_path / "dnf_fallback.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    initialize(seed_demo=False)

    with transaction() as con:
        src_id = int(
            con.execute(
                "INSERT INTO sources(name, url, kind, enabled) VALUES('Feed', 'https://books.example/f', 'web', 1)"
            ).lastrowid
        )
        cids: dict[str, int] = {}
        for key, title in (
            ("situational", "Situational Fallback Book"),
            ("reason_only", "Reason Only Fallback Book"),
            ("taste", "Taste Fallback Book"),
            ("legacy", "Legacy Fallback Book"),
            ("save", "Save Fallback Book"),
        ):
            cids[key] = int(
                con.execute(
                    "INSERT INTO candidates(title, author, genres, source_id, status, normalized_key) "
                    "VALUES(?, 'Fallback Author', '[\"Fantasy\"]', ?, 'dnf', ?)",
                    (title, src_id, f"{title.lower()}::fallback author"),
                ).lastrowid
            )
        # Feedback-only rows with NO matching recommendation_events entries
        con.execute(
            "INSERT INTO feedback(candidate_id, action, previous_status, dnf_reason, affects_taste, created_at) "
            "VALUES(?, 'dnf', 'saved', 'loan_expired', 0, '2026-10-01T10:00:00Z')",
            (cids["situational"],),
        )
        con.execute(
            "INSERT INTO feedback(candidate_id, action, previous_status, dnf_reason, affects_taste, created_at) "
            "VALUES(?, 'dnf', 'saved', 'wrong_mood', NULL, '2026-10-02T10:00:00Z')",
            (cids["reason_only"],),
        )
        con.execute(
            "INSERT INTO feedback(candidate_id, action, previous_status, dnf_reason, affects_taste, created_at) "
            "VALUES(?, 'dnf', 'saved', 'pacing', 1, '2026-10-03T10:00:00Z')",
            (cids["taste"],),
        )
        con.execute(
            "INSERT INTO feedback(candidate_id, action, previous_status, dnf_reason, affects_taste, created_at) "
            "VALUES(?, 'dnf', 'saved', NULL, NULL, '2026-10-04T10:00:00Z')",
            (cids["legacy"],),
        )
        con.execute(
            "INSERT INTO feedback(candidate_id, action, previous_status, created_at) "
            "VALUES(?, 'save', 'recommended', '2026-10-05T10:00:00Z')",
            (cids["save"],),
        )

    events = load_interaction_events()
    by_cid = {int(ev["candidate_id"]): ev for ev in events}
    assert set(by_cid) == set(cids.values())

    assert json.loads(by_cid[cids["situational"]]["metadata"]) == {
        "dnf_reason": "loan_expired",
        "affects_taste": False,
    }
    assert dnf_event_affects_taste(by_cid[cids["situational"]]) is False

    assert json.loads(by_cid[cids["reason_only"]]["metadata"]) == {
        "dnf_reason": "wrong_mood",
        "affects_taste": None,
    }
    assert dnf_event_affects_taste(by_cid[cids["reason_only"]]) is False

    assert json.loads(by_cid[cids["taste"]]["metadata"]) == {
        "dnf_reason": "pacing",
        "affects_taste": True,
    }
    assert dnf_event_affects_taste(by_cid[cids["taste"]]) is True

    assert by_cid[cids["legacy"]]["metadata"] is None
    assert dnf_event_affects_taste(by_cid[cids["legacy"]]) is True

    assert by_cid[cids["save"]]["metadata"] is None


def test_personalizer_honors_dnf_taste_flags_and_preserves_legacy_v3_policy():
    from datetime import UTC, datetime

    from afterword_engine.interaction_personalization import (
        _event_label,
        _latest_observations,
    )

    now = datetime(2026, 11, 1, 12, 0, tzinfo=UTC)

    # _event_label unit checks
    assert _event_label(
        {
            "event_type": "dnf",
            "metadata": json.dumps({"dnf_reason": "loan_expired", "affects_taste": False}),
        }
    ) == (None, 0.0)
    assert _event_label(
        {
            "event_type": "dnf",
            "metadata": json.dumps({"dnf_reason": "wrong_mood"}),
        }
    ) == (None, 0.0)
    assert _event_label(
        {
            "event_type": "dnf",
            "metadata": json.dumps({"dnf_reason": "pacing", "affects_taste": True}),
        }
    ) == (0.0, 0.7)
    assert _event_label(
        {
            "event_type": "dnf",
            "metadata": json.dumps({"dnf_reason": "loan_expired", "affects_taste": True}),
        }
    ) == (0.0, 0.7)
    assert _event_label({"event_type": "dnf"}) == (0.0, 0.7)

    events = [
        # 1. Save followed by situational DNF -> save stays active
        {
            "id": 1,
            "candidate_id": 101,
            "event_type": "save",
            "occurred_at": "2026-10-01T10:00:00Z",
            "title": "Paused Shortlist Book",
            "author": "Author Alpha",
            "genres": '["Fantasy"]',
        },
        {
            "id": 2,
            "candidate_id": 101,
            "event_type": "dnf",
            "occurred_at": "2026-10-05T10:00:00Z",
            "title": "Paused Shortlist Book",
            "author": "Author Alpha",
            "genres": '["Fantasy"]',
            "metadata": json.dumps({"dnf_reason": "loan_expired", "affects_taste": False}),
        },
        # 2. librarr_import followed by situational DNF -> import stays active
        {
            "id": 3,
            "candidate_id": 102,
            "event_type": "librarr_import",
            "occurred_at": "2026-10-01T10:00:00Z",
            "title": "Paused Imported Book",
            "author": "Author Beta",
            "genres": '["Sci-Fi"]',
        },
        {
            "id": 4,
            "candidate_id": 102,
            "event_type": "dnf",
            "occurred_at": "2026-10-06T10:00:00Z",
            "title": "Paused Imported Book",
            "author": "Author Beta",
            "genres": '["Sci-Fi"]',
            "metadata": json.dumps({"dnf_reason": "wrong_mood"}),
        },
        # 3. Save followed by taste DNF -> negative (0.0, 0.7)
        {
            "id": 5,
            "candidate_id": 103,
            "event_type": "save",
            "occurred_at": "2026-10-01T10:00:00Z",
            "title": "Taste DNF Book",
            "author": "Author Gamma",
            "genres": '["Mystery"]',
        },
        {
            "id": 6,
            "candidate_id": 103,
            "event_type": "dnf",
            "occurred_at": "2026-10-07T10:00:00Z",
            "title": "Taste DNF Book",
            "author": "Author Gamma",
            "genres": '["Mystery"]',
            "metadata": json.dumps({"dnf_reason": "pacing", "affects_taste": True}),
        },
        # 4. Save followed by legacy reasonless DNF -> negative (0.0, 0.7)
        {
            "id": 7,
            "candidate_id": 104,
            "event_type": "save",
            "occurred_at": "2026-10-01T10:00:00Z",
            "title": "Legacy Reasonless DNF",
            "author": "Author Delta",
            "genres": '["Thriller"]',
        },
        {
            "id": 8,
            "candidate_id": 104,
            "event_type": "dnf",
            "occurred_at": "2026-10-08T10:00:00Z",
            "title": "Legacy Reasonless DNF",
            "author": "Author Delta",
            "genres": '["Thriller"]',
            "metadata": None,
        },
    ]

    # Verify identical results for both ASC and DESC (load_interaction_events) input order
    for ordered_input in (events, list(reversed(events))):
        obs = _latest_observations(ordered_input, now=now)
        by_cid = {int(item["candidate_id"]): item for item in obs}
        assert set(by_cid) == {101, 102, 103, 104}
        assert by_cid[101]["label"] == 1.0
        assert by_cid[101]["weight"] == pytest.approx(
            1.0 * (0.5 ** ((now - datetime(2026, 10, 1, 10, 0, tzinfo=UTC)).total_seconds() / 86_400 / 730.0))
        )
        assert by_cid[102]["label"] == 1.0
        assert by_cid[102]["weight"] == pytest.approx(
            0.7 * (0.5 ** ((now - datetime(2026, 10, 1, 10, 0, tzinfo=UTC)).total_seconds() / 86_400 / 730.0))
        )
        assert by_cid[103]["label"] == 0.0
        assert by_cid[103]["weight"] == pytest.approx(
            0.7 * (0.5 ** ((now - datetime(2026, 10, 7, 10, 0, tzinfo=UTC)).total_seconds() / 86_400 / 730.0))
        )
        assert by_cid[104]["label"] == 0.0
        assert by_cid[104]["weight"] == pytest.approx(
            0.7 * (0.5 ** ((now - datetime(2026, 10, 8, 10, 0, tzinfo=UTC)).total_seconds() / 86_400 / 730.0))
        )

    # legacy_v3_policy=True keeps old behavior: all DNFs supersede prior saves and remain neutral
    legacy_obs = _latest_observations(events, now=now, legacy_v3_policy=True)
    assert legacy_obs == []


def test_llm_reranker_honors_dnf_taste_flags_and_prompt_cap():
    from afterword_engine.llm_reranker import (
        _build_rerank_prompt_data,
        _resolve_active_discovery_decisions,
    )

    events = [
        # Situational DNF after save -> save remains active
        {
            "id": 1,
            "candidate_id": 201,
            "event_type": "save",
            "occurred_at": "2026-10-01T10:00:00Z",
            "title": "Paused Saved Novel",
            "author": "Author One",
            "genres": '["Fantasy"]',
        },
        {
            "id": 2,
            "candidate_id": 201,
            "event_type": "dnf",
            "occurred_at": "2026-10-02T10:00:00Z",
            "title": "Paused Saved Novel",
            "author": "Author One",
            "genres": '["Fantasy"]',
            "metadata": json.dumps({"dnf_reason": "loan_expired", "affects_taste": False}),
        },
        # Situational DNF after librarr_import -> import remains active
        {
            "id": 3,
            "candidate_id": 202,
            "event_type": "librarr_import",
            "occurred_at": "2026-10-01T10:00:00Z",
            "title": "Paused Acquired Novel",
            "author": "Author Two",
            "genres": '["Sci-Fi"]',
        },
        {
            "id": 4,
            "candidate_id": 202,
            "event_type": "dnf",
            "occurred_at": "2026-10-02T10:00:00Z",
            "title": "Paused Acquired Novel",
            "author": "Author Two",
            "genres": '["Sci-Fi"]',
            "metadata": json.dumps({"dnf_reason": "wrong_mood"}),
        },
        # Standalone situational DNF -> excluded from rejected list
        {
            "id": 5,
            "candidate_id": 203,
            "event_type": "dnf",
            "occurred_at": "2026-10-03T10:00:00Z",
            "title": "Standalone Situational DNF",
            "author": "Author Three",
            "genres": '["History"]',
            "metadata": json.dumps({"dnf_reason": "loan_expired", "affects_taste": False}),
        },
        # Taste DNF after save -> enters recent_discovery_rejected_books
        {
            "id": 6,
            "candidate_id": 204,
            "event_type": "save",
            "occurred_at": "2026-10-01T10:00:00Z",
            "title": "Taste Rejected DNF",
            "author": "Author Four",
            "genres": '["Mystery"]',
        },
        {
            "id": 7,
            "candidate_id": 204,
            "event_type": "dnf",
            "occurred_at": "2026-10-04T10:00:00Z",
            "title": "Taste Rejected DNF",
            "author": "Author Four",
            "genres": '["Mystery"]',
            "metadata": json.dumps({"dnf_reason": "pacing", "affects_taste": True}),
        },
        # Legacy reasonless DNF -> enters recent_discovery_rejected_books
        {
            "id": 8,
            "candidate_id": 205,
            "event_type": "dnf",
            "occurred_at": "2026-10-05T10:00:00Z",
            "title": "Legacy Rejected DNF",
            "author": "Author Five",
            "genres": '["Thriller"]',
            "metadata": None,
        },
        # Explicit reject -> enters recent_discovery_rejected_books
        {
            "id": 9,
            "candidate_id": 206,
            "event_type": "reject",
            "occurred_at": "2026-10-06T10:00:00Z",
            "title": "Explicitly Passed Book",
            "author": "Author Six",
            "genres": '["Horror"]',
        },
    ]

    active = _resolve_active_discovery_decisions(events)
    active_by_cid = {int(d["cid"]): d["event_type"] for d in active}
    assert active_by_cid == {
        201: "save",
        202: "librarr_import",
        204: "dnf",
        205: "dnf",
        206: "reject",
    }

    candidates = [
        {"id": 999, "title": "Candidate Book", "author": "Candidate Author", "score": 80.0}
    ]
    _, payload, _ = _build_rerank_prompt_data(
        reads=[],
        candidates=candidates,
        interaction_events=events,
        max_history_items=10,
    )
    assert [b["title"] for b in payload["recent_discovery_saved_books"]] == [
        "Paused Saved Novel"
    ]
    assert [b["title"] for b in payload["recent_discovery_acquired_books"]] == [
        "Paused Acquired Novel"
    ]
    assert [b["title"] for b in payload["recent_discovery_rejected_books"]] == [
        "Explicitly Passed Book",
        "Legacy Rejected DNF",
        "Taste Rejected DNF",
    ]

    # Respects existing prompt cap on recent_discovery_rejected_books
    _, capped_payload, _ = _build_rerank_prompt_data(
        reads=[],
        candidates=candidates,
        interaction_events=events,
        max_history_items=2,
    )
    assert [b["title"] for b in capped_payload["recent_discovery_rejected_books"]] == [
        "Explicitly Passed Book",
        "Legacy Rejected DNF",
    ]


def test_evaluation_load_rows_preserves_dnf_metadata_on_feedback_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "eval_fallback.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    initialize(seed_demo=False)

    situational_cid, _ = _insert_candidate_with_impression(
        title="Eval Fallback Situational", author="Author One", status="dnf"
    )
    reason_only_cid, _ = _insert_candidate_with_impression(
        title="Eval Fallback Wrong Mood", author="Author Two", status="dnf"
    )
    override_taste_cid, _ = _insert_candidate_with_impression(
        title="Eval Fallback Override Taste", author="Author Three", status="dnf"
    )
    override_neutral_cid, _ = _insert_candidate_with_impression(
        title="Eval Fallback Override Neutral", author="Author Four", status="dnf"
    )
    legacy_cid, _ = _insert_candidate_with_impression(
        title="Eval Fallback Legacy", author="Author Five", status="dnf"
    )

    # Insert feedback-only rows with NO matching recommendation_events entries
    with transaction() as con:
        con.execute(
            "INSERT INTO feedback(candidate_id, action, previous_status, dnf_reason, affects_taste, created_at) "
            "VALUES(?, 'dnf', 'saved', 'loan_expired', 0, '2099-01-01T00:00:00+00:00')",
            (situational_cid,),
        )
        con.execute(
            "INSERT INTO feedback(candidate_id, action, previous_status, dnf_reason, affects_taste, created_at) "
            "VALUES(?, 'dnf', 'saved', 'wrong_mood', NULL, '2099-01-01T00:00:00+00:00')",
            (reason_only_cid,),
        )
        con.execute(
            "INSERT INTO feedback(candidate_id, action, previous_status, dnf_reason, affects_taste, created_at) "
            "VALUES(?, 'dnf', 'saved', 'loan_expired', 1, '2099-01-01T00:00:00+00:00')",
            (override_taste_cid,),
        )
        con.execute(
            "INSERT INTO feedback(candidate_id, action, previous_status, dnf_reason, affects_taste, created_at) "
            "VALUES(?, 'dnf', 'saved', 'pacing', 0, '2099-01-01T00:00:00+00:00')",
            (override_neutral_cid,),
        )
        con.execute(
            "INSERT INTO feedback(candidate_id, action, previous_status, dnf_reason, affects_taste, created_at) "
            "VALUES(?, 'dnf', 'saved', NULL, NULL, '2099-01-01T00:00:00+00:00')",
            (legacy_cid,),
        )

    replayed = load_rows(settings.db)
    by_cid = {int(item["candidate_id"]): item for item in replayed}

    assert by_cid[situational_cid]["label"] is None
    assert by_cid[situational_cid]["label_kind"] is None

    assert by_cid[reason_only_cid]["label"] is None
    assert by_cid[reason_only_cid]["label_kind"] is None

    assert by_cid[override_taste_cid]["label"] == 0.0
    assert by_cid[override_taste_cid]["label_kind"] == "dnf"

    assert by_cid[override_neutral_cid]["label"] is None
    assert by_cid[override_neutral_cid]["label_kind"] is None

    assert by_cid[legacy_cid]["label"] == 0.0
    assert by_cid[legacy_cid]["label_kind"] == "dnf"

