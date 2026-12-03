from datetime import UTC, datetime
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
            now=datetime(2026, 11, 15, tzinfo=UTC),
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
    base_now = datetime.now(UTC)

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


def test_load_unacted_visible_impression_counts_preserves_iso_offsets_and_bounds(
    tmp_path: Path, monkeypatch
) -> None:
    db_path = tmp_path / "fatigue-offsets.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)

    # Cutoff at 2026-10-30T04:00:00+00:00 (floor = 2026-10-29).
    now = datetime(2026, 11, 20, 4, 0, tzinfo=UTC)
    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    try:
        con.execute(
            "INSERT OR IGNORE INTO sources(id, name, url, kind, enabled) "
            "VALUES(999, 'List', 'https://example.com', 'rss', 1)"
        )
        for cid, title in [
            (20, "Negative Offset Inside Window"),
            (21, "Negative Offset Outside Window"),
            (22, "Extreme Negative Offset Inside Window"),
            (23, "Positive Offset Boundary"),
        ]:
            con.execute(
                "INSERT INTO candidates(id, source_id, title, author, status, normalized_key) "
                "VALUES(?, 999, ?, 'Author', 'recommended', ?)",
                (cid, title, f"{title.lower()}|author"),
            )

        impressions = [
            # 2026-10-29T21:00:00-08:00 == 2026-10-30T05:00:00Z (1h inside window, local date = Oct 29)
            ("off-1", 20, "2026-10-29T21:00:00-08:00"),
            # Also a Z impression on a later day
            ("off-2", 20, "2026-11-18T09:30:00Z"),
            # 2026-10-29T19:00:00-08:00 == 2026-10-30T03:00:00Z (1h before cutoff, passes floor, rejected by julianday)
            ("off-3", 21, "2026-10-29T19:00:00-08:00"),
            # 2026-10-29T14:30:00-14:00 == 2026-10-30T04:30:00Z (30m inside window at SQLite's -14:00 limit)
            ("off-4", 22, "2026-10-29T14:30:00-14:00"),
            # 2026-10-30T17:00:00+14:00 == 2026-10-30T03:00:00Z (1h before cutoff despite Oct 30 local date)
            ("off-5", 23, "2026-10-30T17:00:00+14:00"),
            # 2026-10-30T19:00:00+14:00 == 2026-10-30T05:00:00Z (1h inside window)
            ("off-6", 23, "2026-10-30T19:00:00+14:00"),
        ]
        for run_id, cid, ts in impressions:
            con.execute(
                "INSERT INTO recommendation_runs(id, policy, policy_version, candidate_count, created_at) "
                "VALUES(?, 'default', '1', 1, ?)",
                (run_id, ts),
            )
            con.execute(
                "INSERT INTO recommendation_impressions(run_id, candidate_id, rank, score, propensity, presented_at, visible_at) "
                "VALUES(?, ?, 1, 80.0, 1.0, ?, ?)",
                (run_id, cid, ts, ts),
            )
        con.commit()

        assert load_unacted_visible_impression_counts(con, window_days=0, now=now) == {}
        assert load_unacted_visible_impression_counts(con, window_days=-5, now=now) == {}
        assert load_unacted_visible_impression_counts(con, window_days=21, now=now) == {
            20: 2,
            22: 1,
            23: 1,
        }

        # Clamping near datetime.min or huge window_days must not raise OverflowError.
        all_counts = load_unacted_visible_impression_counts(
            con,
            window_days=10**9,
            now=now,
        )
        assert all_counts == {20: 2, 21: 1, 22: 1, 23: 1}
        assert load_unacted_visible_impression_counts(
            con,
            window_days=1,
            now=datetime(1, 1, 2, 12, 0, tzinfo=UTC),
        ) == {20: 2, 21: 1, 22: 1, 23: 1}
    finally:
        con.close()


def test_load_unacted_visible_impression_counts_handles_feedback_timestamps_and_restore_resets(
    tmp_path: Path, monkeypatch
) -> None:
    db_path = tmp_path / "fatigue-lifecycle.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)

    now = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)
    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    try:
        con.execute(
            "INSERT OR IGNORE INTO sources(id, name, url, kind, enabled) "
            "VALUES(999, 'List', 'https://example.com', 'rss', 1)"
        )
        for cid, title in [
            (30, "Space Feedback Reset Partial"),
            (31, "All Pre Reset Dropped"),
            (32, "Restored After Reject"),
            (33, "Acted Date Only Read Post Restore"),
            (34, "Undone Feedback Ignored"),
            (35, "Mirrored Feedback Uses Event Timestamp"),
        ]:
            con.execute(
                "INSERT INTO candidates(id, source_id, title, author, status, normalized_key) "
                "VALUES(?, 999, ?, 'Author', 'recommended', ?)",
                (cid, title, f"{title.lower()}|author"),
            )

        def add_visible(run_id: str, cid: int, visible_at: str) -> None:
            con.execute(
                "INSERT INTO recommendation_runs(id, policy, policy_version, candidate_count, created_at) "
                "VALUES(?, 'default', '1', 1, ?)",
                (run_id, visible_at),
            )
            con.execute(
                "INSERT INTO recommendation_impressions(run_id, candidate_id, rank, score, propensity, presented_at, visible_at) "
                "VALUES(?, ?, 1, 82.0, 1.0, ?, ?)",
                (run_id, cid, visible_at, visible_at),
            )

        # 30: Space-separated feedback row ('2026-11-12 15:00:00') resets earlier ISO-T impression
        # ('2026-11-12T14:00:00Z'), while counting later impression ('2026-11-13T10:00:00Z').
        add_visible("lc-1", 30, "2026-11-12T14:00:00Z")
        add_visible("lc-2", 30, "2026-11-13T10:00:00Z")
        con.execute(
            "INSERT INTO feedback(id, candidate_id, action, created_at, previous_status) "
            "VALUES(101, 30, 'restore', '2026-11-12 15:00:00', 'maybe_later')"
        )

        # 31: Window impressions all precede maybe_later/restore reset -> omitted from result dict (not 0).
        add_visible("lc-3", 31, "2026-11-10T09:00:00Z")
        add_visible("lc-4", 31, "2026-11-11T09:00:00Z")
        con.execute(
            "INSERT INTO recommendation_events(event_key, candidate_id, event_type, source, occurred_at) "
            "VALUES('ev:31:ml', 31, 'maybe_later', 'ui', '2026-11-12T08:00:00Z'), "
            "      ('ev:31:rs', 31, 'restore', 'ui', '2026-11-12T09:00:00Z')"
        )

        # 32: Pre-restore 'reject' is cleared by later space-separated feedback 'restore'; post-restore days count.
        add_visible("lc-5", 32, "2026-11-08T10:00:00Z")
        con.execute(
            "INSERT INTO recommendation_events(event_key, candidate_id, event_type, source, occurred_at) "
            "VALUES('ev:32:rej', 32, 'reject', 'ui', '2026-11-09T10:00:00Z')"
        )
        con.execute(
            "INSERT INTO feedback(id, candidate_id, action, created_at, previous_status) "
            "VALUES(102, 32, 'restore', '2026-11-10 12:00:00', 'hidden')"
        )
        add_visible("lc-6", 32, "2026-11-14T10:00:00Z")
        add_visible("lc-7", 32, "2026-11-15T10:00:00Z")

        # 33: Restored on Nov 10, then acted via date-only 'read' event on '2026-11-16' -> excluded.
        add_visible("lc-8", 33, "2026-11-11T10:00:00Z")
        con.execute(
            "INSERT INTO recommendation_events(event_key, candidate_id, event_type, source, occurred_at) "
            "VALUES('ev:33:rs', 33, 'restore', 'ui', '2026-11-10T10:00:00Z'), "
            "      ('ev:33:read', 33, 'read', 'manual', '2026-11-16')"
        )

        # 34: Undone feedback restore (undone_at IS NOT NULL) is ignored -> both impressions count.
        add_visible("lc-9", 34, "2026-11-11T10:00:00Z")
        add_visible("lc-10", 34, "2026-11-13T10:00:00Z")
        con.execute(
            "INSERT INTO feedback(id, candidate_id, action, created_at, previous_status, undone_at) "
            "VALUES(103, 34, 'restore', '2026-11-12 12:00:00', 'maybe_later', '2026-11-12 12:05:00')"
        )

        # 35: Deduplicated feedback:<id> event in recommendation_events takes precedence over feedback row.
        add_visible("lc-11", 35, "2026-11-12T12:00:00Z")
        con.execute(
            "INSERT INTO feedback(id, candidate_id, action, created_at, previous_status) "
            "VALUES(104, 35, 'restore', '2026-11-13 12:00:00', 'maybe_later')"
        )
        con.execute(
            "INSERT INTO recommendation_events(event_key, candidate_id, event_type, source, occurred_at) "
            "VALUES('feedback:104', 35, 'restore', 'ui', '2026-11-11T12:00:00Z')"
        )
        con.commit()

        counts = load_unacted_visible_impression_counts(con, window_days=21, now=now)
        assert counts == {
            30: 1,
            32: 2,
            34: 2,
            35: 1,
        }
        assert 31 not in counts
        assert 33 not in counts
    finally:
        con.close()


def test_unacted_visible_impression_counts_consecutive_reversals_and_empty_undone_at(
    tmp_path: Path, monkeypatch
) -> None:
    db_path = tmp_path / "fatigue-consecutive.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)

    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    try:
        con.execute(
            "INSERT OR IGNORE INTO sources(id, name, url, kind, enabled) "
            "VALUES(999, 'List', 'https://example.com', 'rss', 1)"
        )
        now = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)
        for cid, title in (
            (40, "Consecutive Save Reject Unwound"),
            (41, "Restore Then Reject Undone"),
            (42, "Empty String Undone At Active"),
        ):
            con.execute(
                "INSERT INTO candidates(id, source_id, title, author, status, normalized_key) "
                "VALUES(?, 999, ?, 'Author', 'recommended', ?)",
                (cid, title, f"{title.lower()}|author"),
            )

        def add_visible(run_id: str, cid: int, visible_at: str) -> None:
            con.execute(
                "INSERT INTO recommendation_runs(id, policy, policy_version, candidate_count, created_at) "
                "VALUES(?, 'default', '1', 1, ?)",
                (run_id, visible_at),
            )
            con.execute(
                "INSERT INTO recommendation_impressions(run_id, candidate_id, rank, score, propensity, presented_at, visible_at) "
                "VALUES(?, ?, 1, 82.0, 1.0, ?, ?)",
                (run_id, cid, visible_at, visible_at),
            )

        # 40: Exposed Nov 10 & Nov 11 -> save (id=201) -> reject (id=202) -> undo reject ('undo-feedback:202' save):
        # While save 201 is still active, book 40 is excluded; once save 201 is also undone, both days count again!
        add_visible("cr-1", 40, "2026-11-10T10:00:00Z")
        add_visible("cr-2", 40, "2026-11-11T10:00:00Z")
        con.execute(
            "INSERT INTO feedback(id, candidate_id, action, created_at, previous_status, undone_at) "
            "VALUES(201, 40, 'save', '2026-11-12 10:00:00', 'recommended', NULL), "
            "      (202, 40, 'reject', '2026-11-12 10:05:00', 'saved', '2026-11-12 10:06:00')"
        )
        con.execute(
            "INSERT INTO recommendation_events(event_key, candidate_id, event_type, source, occurred_at) "
            "VALUES('feedback:201', 40, 'save', 'ui', '2026-11-12T10:00:00Z'), "
            "      ('feedback:202', 40, 'reject', 'ui', '2026-11-12T10:05:00Z'), "
            "      ('undo-feedback:202', 40, 'save', 'ui', '2026-11-12T10:06:00Z')"
        )

        # 41: Exposed Nov 08 -> maybe_later (id=203) -> restore (id=204) -> exposed Nov 14 -> reject (id=205, undone):
        # Restore reset on Nov 10 stays active so Nov 08 is ignored and only Nov 14 counts (1).
        add_visible("cr-3", 41, "2026-11-08T10:00:00Z")
        add_visible("cr-4", 41, "2026-11-14T10:00:00Z")
        con.execute(
            "INSERT INTO feedback(id, candidate_id, action, created_at, previous_status, undone_at) "
            "VALUES(203, 41, 'maybe_later', '2026-11-09 10:00:00', 'recommended', NULL), "
            "      (204, 41, 'restore', '2026-11-10 10:00:00', 'maybe_later', NULL), "
            "      (205, 41, 'reject', '2026-11-15 10:00:00', 'recommended', '2026-11-15 10:05:00')"
        )
        con.execute(
            "INSERT INTO recommendation_events(event_key, candidate_id, event_type, source, occurred_at) "
            "VALUES('feedback:203', 41, 'maybe_later', 'ui', '2026-11-09T10:00:00Z'), "
            "      ('feedback:204', 41, 'restore', 'ui', '2026-11-10T10:00:00Z'), "
            "      ('feedback:205', 41, 'reject', 'ui', '2026-11-15T10:00:00Z'), "
            "      ('undo-feedback:205', 41, 'restore', 'ui', '2026-11-15T10:05:00Z')"
        )

        # 42: Empty-string undone_at='' on feedback save is active (not undone) -> excluded from unacted counts.
        add_visible("cr-5", 42, "2026-11-11T10:00:00Z")
        con.execute(
            "INSERT INTO feedback(id, candidate_id, action, created_at, previous_status, undone_at) "
            "VALUES(206, 42, 'save', '2026-11-12 10:00:00', 'recommended', '')"
        )
        con.execute(
            "INSERT INTO recommendation_events(event_key, candidate_id, event_type, source, occurred_at) "
            "VALUES('feedback:206', 42, 'save', 'ui', '2026-11-12T10:00:00Z')"
        )
        con.commit()

        counts_mid = load_unacted_visible_impression_counts(con, window_days=21, now=now)
        assert counts_mid == {41: 1}
        assert 40 not in counts_mid
        assert 42 not in counts_mid

        # Now undo save 201 on book 40 as well -> both Nov 10 and Nov 11 unacted visible days return!
        con.execute(
            "UPDATE feedback SET undone_at='2026-11-12 10:07:00' WHERE id=201"
        )
        con.execute(
            "INSERT INTO recommendation_events(event_key, candidate_id, event_type, source, occurred_at) "
            "VALUES('undo-feedback:201', 40, 'restore', 'ui', '2026-11-12T10:07:00Z')"
        )
        con.commit()

        counts_end = load_unacted_visible_impression_counts(con, window_days=21, now=now)
        assert counts_end == {40: 2, 41: 1}
    finally:
        con.close()
