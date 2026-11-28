from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from afterword_engine.config import settings
from afterword_engine.database import initialize
from afterword_engine.impression_fatigue import (
    apply_impression_fatigue,
    load_unacted_visible_impression_counts,
)


def test_apply_impression_fatigue_decays_and_resorts_unacted_recommended() -> None:
    candidates = [
        {"id": 1, "title": "Stale Book", "status": "recommended", "score": 82.0},
        {"id": 2, "title": "Fresh Book", "status": "recommended", "score": 79.0},
        {"id": 3, "title": "Saved Book", "status": "saved", "score": 75.0},
    ]
    ranked, diag = apply_impression_fatigue(
        candidates,
        {1: 5, 2: 1, 3: 10},
        grace_days=1,
        penalty_per_day=1.5,
        max_penalty=9.0,
    )
    assert diag == {"applied": True, "adjusted_candidates": 1, "max_penalty": 6.0}
    assert [item["id"] for item in ranked] == [2, 1, 3]
    assert ranked[0]["score"] == 79.0
    assert "explanation" not in ranked[0]
    assert ranked[1]["score"] == 76.0
    assert ranked[1]["fatigue_penalty"] == 6.0
    assert ranked[1]["explanation"] == [
        "Lowered after appearing on several recent days without a decision"
    ]
    assert ranked[2]["score"] == 75.0


def test_apply_impression_fatigue_preserves_two_decimal_scores_and_explains_decay() -> None:
    ranked, diag = apply_impression_fatigue(
        [
            {
                "id": 1,
                "title": "Fractional Decay",
                "status": "recommended",
                "score": 82.0,
                "explanation": ['Similar to "Dune" (5★)', "From Sci-Fi Feed"],
            }
        ],
        {1: 2},
        grace_days=1,
        penalty_per_day=0.75,
        max_penalty=9.0,
    )
    assert diag == {"applied": True, "adjusted_candidates": 1, "max_penalty": 0.75}
    assert ranked[0]["score"] == 81.25
    assert ranked[0]["explanation"] == [
        'Similar to "Dune" (5★)',
        "From Sci-Fi Feed",
        "Lowered after appearing on several recent days without a decision",
    ]


def test_apply_impression_fatigue_caps_penalty_at_max() -> None:
    ranked, diag = apply_impression_fatigue(
        [{"id": 1, "status": "recommended", "score": 80.0}],
        {1: 30},
        grace_days=1,
        penalty_per_day=1.5,
        max_penalty=9.0,
    )
    assert diag["max_penalty"] == 9.0
    assert ranked[0]["score"] == 71.0


def test_load_unacted_visible_impression_counts_excludes_acted_and_old(tmp_path: Path, monkeypatch) -> None:
    db_path = tmp_path / "fatigue.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)

    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    try:
        con.execute(
            "INSERT OR IGNORE INTO sources(id, name, url, kind, enabled) "
            "VALUES(999, 'List', 'https://example.com', 'rss', 1)"
        )
        for cid, title in [(10, "Unacted"), (11, "Acted")]:
            con.execute(
                "INSERT INTO candidates(id, source_id, title, author, status, normalized_key) "
                "VALUES(?, 999, ?, 'Author', 'recommended', ?)",
                (cid, title, f"{title.lower()}|author"),
            )
        for idx, day in enumerate(
            ["2026-11-10T10:00:00Z", "2026-11-10T18:00:00Z", "2026-11-12T10:00:00Z", "2026-09-01T10:00:00Z"],
            start=1,
        ):
            run_id = f"r{idx}"
            con.execute(
                "INSERT OR IGNORE INTO recommendation_runs(id, policy, policy_version, candidate_count, created_at) "
                "VALUES(?, 'default', '1', 2, ?)",
                (run_id, day),
            )
            con.execute(
                "INSERT INTO recommendation_impressions(run_id, candidate_id, rank, score, propensity, presented_at, visible_at) "
                "VALUES(?, 10, 1, 80.0, 1.0, ?, ?)",
                (run_id, day, day),
            )
        con.execute(
            "INSERT INTO recommendation_runs(id, policy, policy_version, candidate_count, created_at) "
            "VALUES('r5', 'default', '1', 2, '2026-11-13T10:00:00Z')"
        )
        con.execute(
            "INSERT INTO recommendation_impressions(run_id, candidate_id, rank, score, propensity, presented_at, visible_at) "
            "VALUES('r5', 10, 1, 80.0, 1.0, '2026-11-13T10:00:00Z', NULL)"
        )
        # Acted candidate has visible impressions and a save event
        con.execute(
            "INSERT INTO recommendation_impressions(run_id, candidate_id, rank, score, propensity, presented_at, visible_at) "
            "VALUES('r5', 11, 2, 79.0, 1.0, '2026-11-12T10:00:00Z', '2026-11-12T10:00:00Z')"
        )
        con.execute(
            "INSERT INTO recommendation_events(event_key, candidate_id, event_type, source, occurred_at) "
            "VALUES('ev1', 11, 'save', 'ui', '2026-11-12T11:00:00Z')"
        )
        con.commit()

        counts = load_unacted_visible_impression_counts(
            con,
            window_days=21,
            now=datetime(2026, 11, 15, tzinfo=timezone.utc),
        )
        assert counts == {10: 2}
    finally:
        con.close()


def test_undo_compensation_and_undone_feedback_preserve_prior_impression_fatigue(
    tmp_path: Path, monkeypatch
) -> None:
    from datetime import timedelta
    from fastapi.testclient import TestClient
    from afterword_engine.database import transaction
    from afterword_engine.main import app
    from auth_helpers import authenticated_headers

    db_path = tmp_path / "fatigue_undo.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)
    headers = authenticated_headers()
    base_now = datetime.now(timezone.utc)

    with transaction() as con:
        con.execute(
            "INSERT OR IGNORE INTO sources(id, name, url, kind, enabled) "
            "VALUES(999, 'List', 'https://example.com', 'rss', 1)"
        )
        cids: dict[str, int] = {}
        for idx, key in enumerate(("save", "reject", "maybe_later", "legacy_undone"), start=201):
            con.execute(
                "INSERT INTO candidates(id, source_id, title, author, status, score, normalized_key) "
                "VALUES(?, 999, ?, 'Author', 'recommended', 85.0, ?)",
                (idx, f"Candidate {key}", f"candidate-{key}|author"),
            )
            con.execute(
                "INSERT OR REPLACE INTO candidate_quality(candidate_id, quality_status) "
                "VALUES(?, 'accepted')",
                (idx,),
            )
            cids[key] = idx
            for day_offset in range(8, 1, -1):
                day_iso = (base_now - timedelta(days=day_offset)).strftime("%Y-%m-%dT12:00:00Z")
                run_id = f"run-{idx}-{day_offset}"
                con.execute(
                    "INSERT OR IGNORE INTO recommendation_runs(id, policy, policy_version, candidate_count, created_at) "
                    "VALUES(?, 'default', '1', 4, ?)",
                    (run_id, day_iso),
                )
                con.execute(
                    "INSERT INTO recommendation_impressions(run_id, candidate_id, rank, score, propensity, presented_at, visible_at) "
                    "VALUES(?, ?, 1, 85.0, 1.0, ?, ?)",
                    (run_id, idx, day_iso, day_iso),
                )

        # Legacy undone maybe_later feedback row without a recommendation_events row
        con.execute(
            "INSERT INTO feedback(candidate_id, action, previous_status, created_at, undone_at) "
            "VALUES(?, 'maybe_later', 'recommended', ?, ?)",
            (
                cids["legacy_undone"],
                (base_now - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                (base_now - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            ),
        )

    with TestClient(app, headers=headers) as client:
        for action_key in ("save", "reject", "maybe_later"):
            cid = cids[action_key]
            decided = client.post(
                f"/api/recommendations/{cid}/feedback",
                json={"action": action_key},
            )
            assert decided.status_code == 200
            decision_id = decided.json()["decision_id"]
            undone = client.post(
                f"/api/recommendations/{cid}/undo",
                json={"decision_id": decision_id},
            )
            assert undone.status_code == 200
            assert undone.json() == {"id": cid, "status": "recommended"}

    with transaction() as con:
        counts = load_unacted_visible_impression_counts(
            con,
            window_days=21,
            now=base_now + timedelta(minutes=5),
        )
        for key, cid in cids.items():
            assert counts.get(cid) == 7, f"Expected 7 unacted visible days preserved for {key}, got {counts}"
            ranked, diag = apply_impression_fatigue(
                [{"id": cid, "status": "recommended", "score": 85.0}],
                counts,
                grace_days=3,
                penalty_per_day=0.75,
                max_penalty=4.5,
            )
            assert diag["max_penalty"] == 3.0
            assert ranked[0]["fatigue_penalty"] == 3.0
            assert ranked[0]["score"] == 82.0
