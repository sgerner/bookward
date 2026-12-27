from datetime import UTC, datetime, timedelta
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


def test_fatigue_aggregates_hidden_duplicate_days_with_identity_safeguards(
    tmp_path: Path, monkeypatch
) -> None:
    from afterword_engine.identity import book_row_exact_and_prefix_match_keys
    from afterword_engine.quality import (
        _projected_verified_identity_row,
        _quality_identity_projection,
    )

    db_path = tmp_path / "fatigue-identity.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)
    now = datetime(2026, 11, 15, 12, 0, tzinfo=UTC)

    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    try:
        con.execute(
            "INSERT OR IGNORE INTO sources(id, name, url, kind, enabled) "
            "VALUES(999, 'List', 'https://example.com', 'rss', 1)"
        )

        def add_candidate(
            candidate_id: int,
            title: str,
            author: str,
            *,
            hidden: bool = False,
            isbn: str = "",
            verified: bool = False,
        ) -> None:
            status = "hidden" if hidden else "recommended"
            flags = '["catalog_unmatched","duplicate_identity"]' if hidden else "[]"
            con.execute(
                "INSERT INTO candidates(id, source_id, title, author, status, normalized_key) "
                "VALUES(?, 999, ?, ?, ?, ?)",
                (candidate_id, title, author, status, f"fatigue-identity-{candidate_id}"),
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted', flags_json=?, "
                "isbn13=?, isbn_verified=?, audit_version='candidate-quality-v7' "
                "WHERE candidate_id=?",
                (flags, isbn, verified, candidate_id),
            )

        add_candidate(901, "Shared Work", "N. Author")
        add_candidate(902, "Shared Work", "N. Author", hidden=True)
        add_candidate(903, "Shared Work", "Different Author")
        add_candidate(904, "The Dark Tower: The Gunslinger", "Stephen King")
        add_candidate(905, "The Dark Tower: The Drawing of the Three", "Stephen King", hidden=True)
        add_candidate(906, "Tales", "Author")
        add_candidate(907, "Tales (Tales, #1-3)", "Author", hidden=True)
        isbn = "9780306406157"
        add_candidate(908, "Verified Target", "Target Author", isbn=isbn, verified=True)
        add_candidate(909, "Verified Alias", "Other Author", hidden=True, isbn=isbn, verified=True)
        add_candidate(910, "Unverified Target", "Target Author", isbn=isbn)
        add_candidate(911, "Unverified Alias", "Other Author", hidden=True, isbn=isbn)
        add_candidate(912, "Same Row", "Author")
        add_candidate(913, "Same Name: North", "Ambiguous Author")
        add_candidate(914, "Same Name: South", "Ambiguous Author")
        add_candidate(915, "Same Name", "Ambiguous Author", hidden=True)
        add_candidate(916, "An Anthology", "Nina Reed & Sam Cole")
        add_candidate(917, "An Anthology", "Nina Reed", hidden=True)
        add_candidate(920, "Reset Work", "Reset Author")
        add_candidate(921, "Reset Work", "Reset Author", hidden=True)
        add_candidate(922, "Reset Without Exposure", "Reset Author")
        add_candidate(923, "Reset Without Exposure", "Reset Author", hidden=True)
        add_candidate(924, "Reset Without Exposure", "Reset Author", hidden=True)

        impression_index = 0

        def add_visible_days(candidate_id: int, day_offsets: list[int]) -> None:
            nonlocal impression_index
            for day_offset in day_offsets:
                impression_index += 1
                visible_at = (now - timedelta(days=day_offset)).strftime(
                    "%Y-%m-%dT10:00:00Z"
                )
                run_id = f"identity-fatigue-{impression_index}"
                con.execute(
                    "INSERT INTO recommendation_runs(id, policy, policy_version, candidate_count, created_at) "
                    "VALUES(?, 'default', '1', 1, ?)",
                    (run_id, visible_at),
                )
                con.execute(
                    "INSERT INTO recommendation_impressions"
                    "(run_id, candidate_id, rank, score, propensity, presented_at, visible_at) "
                    "VALUES(?, ?, 1, 80.0, 1.0, ?, ?)",
                    (run_id, candidate_id, visible_at, visible_at),
                )

        # Two impressions on the same UTC date count once. History on the hidden
        # exact duplicate follows its current recommended sibling.
        add_visible_days(902, [10, 10, 9, 7])
        add_visible_days(901, [7])
        for cid in (905, 907, 909, 911, 912, 915, 917):
            add_visible_days(cid, [10, 9, 8, 7])
        add_visible_days(921, [10, 1])
        add_visible_days(924, [10, 1])
        con.execute(
            "INSERT INTO recommendation_events(event_key, candidate_id, event_type, source, occurred_at) "
            "VALUES('restore-reset-work', 920, 'restore', 'ui', '2026-11-12T12:00:00Z'), "
            "('restore-reset-no-exposure', 923, 'restore', 'ui', '2026-11-12T12:00:00Z')"
        )
        con.commit()

        keys = {
            row["id"]: book_row_exact_and_prefix_match_keys(
                _projected_verified_identity_row(dict(row))
            )
            for row in con.execute(
                f"SELECT c.*, {_quality_identity_projection(con, include_flags=True)} "
                "FROM candidates c JOIN candidate_quality q ON q.candidate_id=c.id "
                "WHERE c.status='recommended'"
            )
        }
        counts = load_unacted_visible_impression_counts(
            con,
            window_days=21,
            now=now,
            visible_before=now + timedelta(hours=1),
            exclude_run_id="identity-fatigue-1",
            candidate_match_keys=keys,
        )
        assert counts == {901: 3, 908: 4, 912: 4, 920: 1, 922: 1}

        # Hiding the other sequel cannot turn a bare series title into a
        # reliable work match, either in a filtered view or after a rejection.
        for status in ("recommended", "rejected"):
            con.execute("UPDATE candidates SET status=? WHERE id=913", (status,))
            filtered = load_unacted_visible_impression_counts(
                con, now=now, candidate_match_keys={914: keys[914]},
            )
            assert 914 not in filtered

        adjusted, diagnostics = apply_impression_fatigue(
            [{"id": 901, "status": "recommended", "score": 84.0}],
            counts,
            grace_days=2,
            penalty_per_day=0.75,
            max_penalty=4.5,
        )
        assert adjusted[0]["fatigue_penalty"] == 0.75
        assert adjusted[0]["score"] == 83.25
        assert diagnostics == {
            "applied": True,
            "adjusted_candidates": 1,
            "max_penalty": 0.75,
        }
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
                json={
                    "action": action_key,
                    **({"defer_until": "2199-01-01"} if action_key == "maybe_later" else {}),
                },
            )
            assert decided.status_code == 200
            decision_id = decided.json()["decision_id"]
            undone = client.post(
                f"/api/recommendations/{cid}/undo",
                json={"decision_id": decision_id},
            )
            assert undone.status_code == 200
            assert (undone.json()["id"], undone.json()["status"]) == (cid, "recommended")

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


def test_load_unacted_visible_impression_counts_respects_visible_before_and_exclude_run_id(
    tmp_path: Path, monkeypatch
) -> None:
    db_path = tmp_path / "fatigue-cutoff.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)

    seed_ts = datetime(2026, 11, 20, 10, 0, 0, tzinfo=UTC)
    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    try:
        con.execute(
            "INSERT OR IGNORE INTO sources(id, name, url, kind, enabled) "
            "VALUES(999, 'List', 'https://example.com', 'rss', 1)"
        )
        con.execute(
            "INSERT INTO candidates(id, source_id, title, author, status, normalized_key) "
            "VALUES(101, 999, 'Pinned Book', 'Author', 'recommended', 'pinned book|author')"
        )
        rows_to_insert = [
            ("run-d1", "2026-11-17T10:00:00+00:00"),
            ("run-d2", "2026-11-18T10:00:00+00:00"),
            ("run-d3", "2026-11-19T10:00:00+00:00"),
            # Exact seed timestamp (must be excluded by strict '<')
            ("run-seed-same", "2026-11-20T10:00:00+00:00"),
            # After seed timestamp (must be excluded by visible_before)
            ("run-after", "2026-11-20T10:00:05+00:00"),
            # Earlier timestamp tied to active seed run (must be excluded by exclude_run_id)
            ("run-seed-active", "2026-11-16T10:00:00+00:00"),
        ]
        for run_id, ts in rows_to_insert:
            con.execute(
                "INSERT INTO recommendation_runs(id, policy, policy_version, candidate_count, created_at) "
                "VALUES(?, 'default', '1', 1, ?)",
                (run_id, ts),
            )
            con.execute(
                "INSERT INTO recommendation_impressions(run_id, candidate_id, rank, score, propensity, presented_at, visible_at) "
                "VALUES(?, 101, 1, 85.0, 1.0, ?, ?)",
                (run_id, ts, ts),
            )
        con.commit()

        # Live query without upper bound or run exclusion sees all 5 distinct days
        assert load_unacted_visible_impression_counts(con, window_days=21, now=seed_ts) == {
            101: 5
        }
        # Pinned query excludes >= seed_ts (Nov 20) and run-seed-active (Nov 16), leaving Nov 17-19 (3 days)
        assert load_unacted_visible_impression_counts(
            con,
            window_days=21,
            now=seed_ts,
            visible_before=seed_ts,
            exclude_run_id="run-seed-active",
        ) == {101: 3}
    finally:
        con.close()


def _seed_day4_pagination_candidates(
    con,
    *,
    count: int = 16,
    prior_days: list[str],
    genre: str = "Science Fiction",
) -> list[int]:
    con.execute(
        "INSERT OR IGNORE INTO sources(id, name, url, kind, enabled) "
        "VALUES(999, 'List', 'https://example.com', 'rss', 1)"
    )
    cids: list[int] = []
    for idx in range(1, count + 1):
        score = round(90.0 - (idx - 1) * 0.04, 2)
        con.execute(
            "INSERT INTO candidates(id, source_id, title, author, genres, status, score, normalized_key) "
            "VALUES(?, 999, ?, ?, ?, 'recommended', ?, ?)",
            (
                idx,
                f"Book {idx:02d}",
                f"Author {idx:02d}",
                f'["{genre}"]',
                score,
                f"book {idx:02d}|author {idx:02d}",
            ),
        )
        con.execute(
            "INSERT OR REPLACE INTO candidate_quality(candidate_id, quality_status) "
            "VALUES(?, 'accepted')",
            (idx,),
        )
        cids.append(idx)

    # Top 8 candidates have prior visible days right at grace_days=3.
    for day_idx, day_iso in enumerate(prior_days, start=1):
        run_id = f"prior-day-{day_idx}"
        con.execute(
            "INSERT OR IGNORE INTO recommendation_runs(id, policy, policy_version, candidate_count, created_at) "
            "VALUES(?, 'default', '1', 8, ?)",
            (run_id, day_iso),
        )
        for rank, cid in enumerate(cids[:8], start=1):
            con.execute(
                "INSERT INTO recommendation_impressions(run_id, candidate_id, rank, score, propensity, presented_at, visible_at) "
                "VALUES(?, ?, ?, ?, 1.0, ?, ?)",
                (run_id, cid, rank, round(90.0 - (cid - 1) * 0.04, 2), day_iso, day_iso),
            )
    return cids


def test_continuation_pins_impression_fatigue_on_day_4_and_preserves_next_session_logging(
    tmp_path: Path, monkeypatch
) -> None:
    from datetime import timedelta
    from fastapi.testclient import TestClient
    from afterword_engine.database import transaction
    from afterword_engine.main import app
    from auth_helpers import authenticated_headers

    db_path = tmp_path / "fatigue_day4.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)
    headers = authenticated_headers()
    now_utc = datetime.now(UTC)
    prior_days = [
        (now_utc - timedelta(days=d)).strftime("%Y-%m-%dT12:00:00Z")
        for d in (3, 2, 1)
    ]

    with transaction() as con:
        _seed_day4_pagination_candidates(con, count=16, prior_days=prior_days)

    with TestClient(app, headers=headers) as client:
        page1 = client.get("/api/recommendations?status=recommended&limit=8&offset=0")
        assert page1.status_code == 200
        page1_ids = [item["id"] for item in page1.json()]
        seed_run_id = page1.headers["x-bookward-recommendation-run"]
        assert page1_ids == list(range(1, 9))

        # Log visible events for Page 1 (bringing candidates 1..8 to 4 distinct visible days)
        vis = client.post(
            "/api/telemetry/events",
            json={
                "events": [
                    {
                        "event_key": f"vis:{seed_run_id}:{cid}",
                        "candidate_id": cid,
                        "event_type": "visible",
                        "run_id": seed_run_id,
                    }
                    for cid in page1_ids
                ]
            },
        )
        assert vis.status_code == 200

        # Page 2 continuation with seed_run_id returns unseen candidates 9..16 with zero Page 1 repeats
        page2 = client.get(
            f"/api/recommendations?status=recommended&limit=8&offset=8&seed_run_id={seed_run_id}"
        )
        assert page2.status_code == 200
        page2_ids = [item["id"] for item in page2.json()]
        assert page2_ids == list(range(9, 17))
        assert set(page1_ids).isdisjoint(page2_ids)

        # Next fresh session (offset=0, no seed_run_id) sees Page 1's recorded visibility and applies Day 4 decay
        fresh_page1 = client.get("/api/recommendations?status=recommended&limit=8&offset=0")
        assert fresh_page1.status_code == 200
        fresh_ids = [item["id"] for item in fresh_page1.json()]
        assert fresh_ids == list(range(9, 17))


def test_filtered_continuation_and_utc_midnight_pin_impression_fatigue(
    tmp_path: Path, monkeypatch
) -> None:
    from fastapi.testclient import TestClient
    from afterword_engine.database import transaction
    import afterword_engine.main as main_mod
    from afterword_engine.main import app
    from auth_helpers import authenticated_headers

    db_path = tmp_path / "fatigue_filtered_midnight.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)
    headers = authenticated_headers()

    # Day 1 is 2026-10-31T12:00:00Z (inside 21-day window of 2026-11-20T23:59:30Z,
    # outside 21-day window of 2026-11-21T00:00:30Z if evaluated live).
    page1_time = datetime(2026, 11, 20, 23, 59, 30, tzinfo=UTC)
    page2_time = datetime(2026, 11, 21, 0, 0, 30, tzinfo=UTC)
    prior_days = [
        "2026-10-31T12:00:00Z",
        "2026-11-18T12:00:00Z",
        "2026-11-19T12:00:00Z",
    ]
    with transaction() as con:
        _seed_day4_pagination_candidates(
            con, count=16, prior_days=prior_days, genre="Science Fiction"
        )

    current_time = [page1_time]

    class _FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return current_time[0] if tz is None else current_time[0].astimezone(tz)

    monkeypatch.setattr(main_mod, "datetime", _FrozenDateTime)

    with TestClient(app, headers=headers) as client:
        f_page1 = client.get(
            "/api/recommendations?status=recommended&limit=8&offset=0&genre=Science+Fiction"
        )
        assert f_page1.status_code == 200
        f_page1_ids = [item["id"] for item in f_page1.json()]
        filtered_seed = f_page1.headers["x-bookward-recommendation-run"]
        assert f_page1_ids == list(range(1, 9))

        # Anchor persisted created_at to page1_time and record visible events on Nov 20 23:59:45Z
        with transaction() as con:
            con.execute(
                "UPDATE recommendation_runs SET created_at=? WHERE id=?",
                (page1_time.isoformat(), filtered_seed),
            )
        vis = client.post(
            "/api/telemetry/events",
            json={
                "events": [
                    {
                        "event_key": f"vis:{filtered_seed}:{cid}",
                        "candidate_id": cid,
                        "event_type": "visible",
                        "run_id": filtered_seed,
                        "occurred_at": "2026-11-20T23:59:45Z",
                    }
                    for cid in f_page1_ids
                ]
            },
        )
        assert vis.status_code == 200

        # Cross UTC midnight to Nov 21 00:00:30Z and load Filtered Page 2
        current_time[0] = page2_time
        f_page2 = client.get(
            f"/api/recommendations?status=recommended&limit=8&offset=8&genre=Science+Fiction&seed_run_id={filtered_seed}"
        )
        assert f_page2.status_code == 200
        f_page2_ids = [item["id"] for item in f_page2.json()]
        assert f_page2_ids == list(range(9, 17))
        assert set(f_page1_ids).isdisjoint(f_page2_ids)


def test_seed_fatigue_anchor_fences_unowned_and_malformed_seed_run_ids(
    tmp_path: Path, monkeypatch
) -> None:
    from datetime import timedelta
    from fastapi.testclient import TestClient
    from afterword_engine import profiles
    from afterword_engine.database import transaction
    from afterword_engine.main import _resolve_seed_fatigue_anchor, app
    from auth_helpers import authenticated_headers

    db_path = tmp_path / "fatigue_fence.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)
    headers_a = authenticated_headers()

    session_a = headers_a["x-bookward-session"]
    admin = profiles.resolve_session(session_a)
    assert admin is not None
    profile_a = admin["profile_id"]
    other_session, _ = profiles.create_session(admin["id"])
    headers_a_session2 = {
        "x-bookward-session": other_session,
        "x-bookward-profile": profile_a,
    }
    import uuid
    user_b = profiles.create_account("reader-b", f"cred-{uuid.uuid4().hex}")
    session_b, _ = profiles.create_session(user_b["id"])
    profile_b = user_b["profile_id"]

    now_utc = datetime.now(UTC)
    prior_days = [
        (now_utc - timedelta(days=d)).strftime("%Y-%m-%dT12:00:00Z")
        for d in (3, 2, 1)
    ]
    with transaction() as con:
        _seed_day4_pagination_candidates(con, count=16, prior_days=prior_days)

    with TestClient(app, headers=headers_a) as client:
        page1 = client.get("/api/recommendations?status=recommended&limit=8&offset=0")
        assert page1.status_code == 200
        seed_run_id = page1.headers["x-bookward-recommendation-run"]
        vis = client.post(
            "/api/telemetry/events",
            json={
                "events": [
                    {
                        "event_key": f"vis:{seed_run_id}:{cid}",
                        "candidate_id": cid,
                        "event_type": "visible",
                        "run_id": seed_run_id,
                    }
                    for cid in range(1, 9)
                ]
            },
        )
        assert vis.status_code == 200

        with transaction() as con:
            stored_session_id = con.execute(
                "SELECT session_id FROM recommendation_runs WHERE id=?",
                (seed_run_id,),
            ).fetchone()[0]

        # 1. Valid owned seed_run_id resolves cleanly
        anchor = _resolve_seed_fatigue_anchor(
            None,
            offset=8,
            profile_id=profile_a,
            session_id=stored_session_id,
            seed_run_id=seed_run_id,
        )
        assert anchor is not None
        assert anchor[1] == seed_run_id

        # 2. Wrong session on same profile fails closed
        assert (
            _resolve_seed_fatigue_anchor(
                None,
                offset=8,
                profile_id=profile_a,
                session_id="sess:different-session-id",
                seed_run_id=seed_run_id,
            )
            is None
        )
        # HTTP call from another session falls back to live fatigue (does NOT use session A's timestamp)
        unowned_page2 = client.get(
            f"/api/recommendations?status=recommended&limit=8&offset=8&seed_run_id={seed_run_id}",
            headers=headers_a_session2,
        )
        assert unowned_page2.status_code == 200
        assert [item["id"] for item in unowned_page2.json()] == list(range(1, 9))

        # 3. Different profile fails closed
        assert (
            _resolve_seed_fatigue_anchor(
                None,
                offset=8,
                profile_id=profile_b,
                session_id=stored_session_id,
                seed_run_id=seed_run_id,
            )
            is None
        )

        # 4. Malformed seed_run_id fails closed in helper and is rejected at HTTP boundary
        assert (
            _resolve_seed_fatigue_anchor(
                None,
                offset=8,
                profile_id=profile_a,
                session_id=stored_session_id,
                seed_run_id="bad",
            )
            is None
        )
        malformed_resp = client.get(
            "/api/recommendations?status=recommended&limit=8&offset=8&seed_run_id=bad"
        )
        assert malformed_resp.status_code == 422

        # 5. digest_review run fails closed
        with transaction() as con:
            con.execute(
                "INSERT INTO recommendation_runs(id, policy, policy_version, session_id, candidate_count, metadata, created_at) "
                "VALUES('digest-run-0001', 'default', '1', ?, 1, ?, ?)",
                (
                    stored_session_id,
                    f'{{"status":"recommended","profile_id":"{profile_a}","surface":"digest_review"}}',
                    now_utc.isoformat(),
                ),
            )
        assert (
            _resolve_seed_fatigue_anchor(
                None,
                offset=8,
                profile_id=profile_a,
                session_id=stored_session_id,
                seed_run_id="digest-run-0001",
            )
            is None
        )


def test_continuation_llm_rerank_replay_receives_unshifted_pre_rerank_pool(
    tmp_path: Path, monkeypatch
) -> None:
    from datetime import timedelta
    from fastapi.testclient import TestClient
    from afterword_engine.database import transaction
    from afterword_engine.llm_reranker import apply_llm_rerank_adjustments
    import afterword_engine.main as main_mod
    from afterword_engine.main import app
    from auth_helpers import authenticated_headers

    db_path = tmp_path / "fatigue_llm_replay.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    monkeypatch.setattr(settings, "llm_rerank_enabled", True)
    monkeypatch.setattr(settings, "llm_rerank_mode", "")
    monkeypatch.setattr(settings, "llm_rerank_api_url", "https://api.openai.com/v1/chat/completions")
    monkeypatch.setattr(settings, "llm_rerank_api_key", "sk-test-rerank")
    monkeypatch.setattr(settings, "llm_rerank_model", "gpt-4o-mini")
    monkeypatch.setattr(settings, "llm_rerank_top_k", 16)
    monkeypatch.setattr(settings, "llm_rerank_max_delta", 1.2)
    initialize(seed_demo=False)
    headers = authenticated_headers()

    now_utc = datetime.now(UTC)
    prior_days = [
        (now_utc - timedelta(days=d)).strftime("%Y-%m-%dT12:00:00Z")
        for d in (3, 2, 1)
    ]
    with transaction() as con:
        _seed_day4_pagination_candidates(con, count=16, prior_days=prior_days)

    rerank_calls: list[list[int]] = []

    def _fake_rerank(_read_rows, candidates, **kwargs):
        rerank_calls.append([int(c["id"]) for c in candidates])
        adjustments = [{"id": 10, "delta": 1.2, "reason": "Strong thematic fit"}]
        reranked, diag = apply_llm_rerank_adjustments(
            candidates,
            adjustments,
            top_k=int(kwargs.get("top_k", 16)),
            max_delta=float(kwargs.get("max_delta", 1.2)),
        )
        return reranked, {
            **diag,
            "mode": "adjustments",
            "adjustments": adjustments,
            "top_k": int(kwargs.get("top_k", 16)),
            "max_delta": float(kwargs.get("max_delta", 1.2)),
        }

    monkeypatch.setattr(main_mod, "rerank_with_llm_sync", _fake_rerank)

    with TestClient(app, headers=headers) as client:
        page1 = client.get("/api/recommendations?status=recommended&limit=8&offset=0")
        assert page1.status_code == 200
        page1_ids = [item["id"] for item in page1.json()]
        seed_run_id = page1.headers["x-bookward-recommendation-run"]
        assert page1_ids == [10, 1, 2, 3, 4, 5, 6, 7]
        assert len(rerank_calls) == 1

        # Record visible events for Page 1
        vis = client.post(
            "/api/telemetry/events",
            json={
                "events": [
                    {
                        "event_key": f"vis:{seed_run_id}:{cid}",
                        "candidate_id": cid,
                        "event_type": "visible",
                        "run_id": seed_run_id,
                    }
                    for cid in page1_ids
                ]
            },
        )
        assert vis.status_code == 200

        # Page 2 replays LLM rerank against the unshifted candidate list (no live rerank call, no duplicates)
        page2 = client.get(
            f"/api/recommendations?status=recommended&limit=8&offset=8&seed_run_id={seed_run_id}"
        )
        assert page2.status_code == 200
        page2_ids = [item["id"] for item in page2.json()]
        assert len(rerank_calls) == 1
        assert page2_ids == [8, 9, 11, 12, 13, 14, 15, 16]
        assert set(page1_ids).isdisjoint(page2_ids)

