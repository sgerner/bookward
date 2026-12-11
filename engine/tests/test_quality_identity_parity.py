"""Parity and regression tests for centralized quality-identity contracts and cache keys."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from auth_helpers import authenticated_headers
from afterword_engine import (
    decision_evidence,
    evaluation,
    identity,
    learning,
    main,
    profiles,
    scoring_evidence,
    shelf_evidence_index,
)
from afterword_engine.config import settings
from afterword_engine.database import connect, initialize, normalize_key, transaction


DUNE_ISBN13 = "9780441172719"


@pytest.fixture()
def database(tmp_path: Path):
    settings.db = str(tmp_path / "quality-identity-parity.db")
    initialize(seed_demo=False)
    profiles.initialize_auth()
    learning._CANDIDATE_IDENTITY_CACHE.clear()
    yield settings.db
    learning._CANDIDATE_IDENTITY_CACHE.clear()


def _insert_flagged_candidate_with_impression(
    con: sqlite3.Connection,
    *,
    title: str,
    author: str,
    isbn13: str,
    flag: str,
    presented_at: str = "2026-01-01T12:00:00+00:00",
    score: float = 0.88,
) -> int:
    source_row = con.execute("SELECT id FROM sources LIMIT 1").fetchone()
    if source_row is None:
        source_id = con.execute(
            "INSERT INTO sources(name, kind, url, weight, enabled) VALUES(?,?,?,?,1)",
            ("Test Feed", "rss", "https://example.invalid/feed.xml", 1.0),
        ).lastrowid
    else:
        source_id = int(source_row["id"])

    cand_id = int(
        con.execute(
            "INSERT INTO candidates("
            "source_id, title, author, normalized_key, isbn13, status, score"
            ") VALUES(?,?,?,?,?,?,?)",
            (
                source_id,
                title,
                author,
                normalize_key(title, author),
                isbn13,
                "recommended",
                score,
            ),
        ).lastrowid
    )
    con.execute(
        "INSERT OR REPLACE INTO candidate_quality("
        "candidate_id, quality_status, quality_score, flags_json, isbn13, isbn10, "
        "isbn_verified, audit_version"
        ") VALUES(?,?,?,?,?,?,?,?)",
        (
            cand_id,
            "accepted",
            0.85,
            json.dumps([flag]),
            "",
            "",
            0,
            "candidate-quality-v7",
        ),
    )
    run_id = f"run-parity-{cand_id}"
    con.execute(
        "INSERT INTO recommendation_runs(id, policy, policy_version, candidate_count, created_at) "
        "VALUES(?,?,?,?,?)",
        (run_id, "test-policy", "v1", 1, presented_at),
    )
    con.execute(
        "INSERT INTO recommendation_impressions("
        "run_id, candidate_id, rank, score, propensity, presented_at, visible_at"
        ") VALUES(?,?,?,?,?,?,?)",
        (run_id, cand_id, 1, score, 1.0, presented_at, presented_at),
    )
    return cand_id


def test_canonical_quality_identity_contract_parity(database):
    canonical = set(identity.CANDIDATE_QUALITY_IDENTITY_FIELDS)
    assert "flags_json" in canonical

    # Archive field contracts must include every canonical quality identity field.
    assert canonical <= set(decision_evidence.POOL_FIELDS)
    assert canonical <= set(scoring_evidence.CANDIDATE_FIELDS)

    # Shelf snapshot identity fields must include all canonical fields + flag aliases.
    assert canonical <= shelf_evidence_index._SNAPSHOT_IDENTITY_FIELDS
    assert set(identity.CANDIDATE_QUALITY_FLAG_FIELDS) <= (
        shelf_evidence_index._SNAPSHOT_IDENTITY_FIELDS
    )

    with connect() as con:
        cid = _insert_flagged_candidate_with_impression(
            con,
            title="Unrelated Cookbook",
            author="Chef Example",
            isbn13=DUNE_ISBN13,
            flag="corrupt_isbn",
        )
        con.commit()

        # 1. identity.candidate_quality_identity_projection (both modes)
        for exclude_quarantined in (False, True):
            proj = identity.candidate_quality_identity_projection(
                con, exclude_quarantined=exclude_quarantined
            )
            row = dict(
                con.execute(
                    f"SELECT c.id, {proj} FROM candidates c "
                    "LEFT JOIN candidate_quality q ON q.candidate_id=c.id "
                    "WHERE c.id=?",
                    (cid,),
                ).fetchone()
            )
            assert canonical <= set(row)
            assert json.loads(row["flags_json"]) == ["corrupt_isbn"]

        # 2. learning._candidate_quality_attribution_sql_parts (both json_array and SELECT)
        json_expr, select_proj = learning._candidate_quality_attribution_sql_parts(con)
        raw_json = con.execute(
            f"SELECT {json_expr} FROM candidates c "
            "LEFT JOIN candidate_quality q ON q.candidate_id=c.id WHERE c.id=?",
            (cid,),
        ).fetchone()[0]
        unpacked = dict(
            zip(
                learning._CANDIDATE_ATTRIBUTION_JSON_FIELDS,
                json.loads(raw_json),
                strict=True,
            )
        )
        assert canonical <= set(unpacked)
        assert json.loads(unpacked["flags_json"]) == ["corrupt_isbn"]

        learning_select_row = dict(
            con.execute(
                f"SELECT c.id, {select_proj} FROM candidates c "
                "LEFT JOIN candidate_quality q ON q.candidate_id=c.id WHERE c.id=?",
                (cid,),
            ).fetchone()
        )
        assert canonical <= set(learning_select_row)
        assert json.loads(learning_select_row["flags_json"]) == ["corrupt_isbn"]

        # 3. main._non_quarantine_quality_identity_projection (including alias safety
        #    when paired with q.flags_json AS quality_flags_json)
        main_proj = main._non_quarantine_quality_identity_projection(con)
        main_row = dict(
            con.execute(
                f"SELECT c.id, q.flags_json AS quality_flags_json, {main_proj} "
                "FROM candidates c LEFT JOIN candidate_quality q ON q.candidate_id=c.id "
                "WHERE c.id=?",
                (cid,),
            ).fetchone()
        )
        assert canonical <= set(main_row)
        assert json.loads(main_row["flags_json"]) == ["corrupt_isbn"]
        assert json.loads(main_row["quality_flags_json"]) == ["corrupt_isbn"]

        # 4. decision_evidence._iter_live_candidate_identities
        existing_tables = {
            str(r[0])
            for r in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }

        def cols_fn(table: str) -> set[str]:
            return {
                str(r[1])
                for r in con.execute(f"PRAGMA table_info({table})").fetchall()
            }

        live_rows = list(
            decision_evidence._iter_live_candidate_identities(
                con, existing_tables, cols_fn
            )
        )
        assert len(live_rows) == 1
        assert canonical <= set(live_rows[0])
        assert json.loads(live_rows[0]["flags_json"]) == ["corrupt_isbn"]

    # 5. evaluation._enrich_candidates_with_quality
    enriched = evaluation._enrich_candidates_with_quality(
        [{"id": 10, "title": "Unrelated Cookbook", "author": "Chef Example", "isbn13": DUNE_ISBN13}],
        [
            {
                "candidate_id": 10,
                "quality_status": "accepted",
                "audit_version": "candidate-quality-v7",
                "flags_json": '["identifier_mismatch"]',
            }
        ],
    )
    assert len(enriched) == 1
    assert canonical <= set(enriched[0])
    assert json.loads(enriched[0]["flags_json"]) == ["identifier_mismatch"]


def test_legacy_sqlite_schema_without_flags_json_or_quality_table_falls_back_safely():
    # Legacy schema with candidate_quality missing flags_json
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    con.execute(
        "CREATE TABLE candidates (id INTEGER PRIMARY KEY, title TEXT, author TEXT, "
        "source_url TEXT, isbn13 TEXT, isbn10 TEXT)"
    )
    con.execute(
        "CREATE TABLE candidate_quality (candidate_id INTEGER PRIMARY KEY, "
        "work_id TEXT, provider TEXT, isbn13 TEXT, isbn10 TEXT, quality_status TEXT)"
    )
    con.execute(
        "INSERT INTO candidates VALUES (1, 'Book', 'Author', '', '9780441172719', '')"
    )
    con.execute(
        "INSERT INTO candidate_quality VALUES (1, 'OL1W', 'openlibrary', '', '', 'accepted')"
    )

    proj = identity.candidate_quality_identity_projection(con, exclude_quarantined=True)
    row = dict(
        con.execute(
            f"SELECT c.id, {proj} FROM candidates c "
            "LEFT JOIN candidate_quality q ON q.candidate_id=c.id"
        ).fetchone()
    )
    assert row["flags_json"] == "[]"

    json_expr, _sel = learning._candidate_quality_attribution_sql_parts(con)
    unpacked = dict(
        zip(
            learning._CANDIDATE_ATTRIBUTION_JSON_FIELDS,
            json.loads(
                con.execute(
                    f"SELECT {json_expr} FROM candidates c "
                    "LEFT JOIN candidate_quality q ON q.candidate_id=c.id"
                ).fetchone()[0]
            ),
            strict=True,
        )
    )
    assert unpacked["flags_json"] == "[]"

    # Legacy schema without candidate_quality table at all
    con_no_q = sqlite3.connect(":memory:")
    con_no_q.row_factory = sqlite3.Row
    con_no_q.execute(
        "CREATE TABLE candidates (id INTEGER PRIMARY KEY, title TEXT, author TEXT)"
    )
    con_no_q.execute("INSERT INTO candidates VALUES (1, 'Book', 'Author')")
    live_rows = list(
        decision_evidence._iter_live_candidate_identities(
            con_no_q,
            {"candidates"},
            lambda table: {"id", "title", "author"} if table == "candidates" else set(),
        )
    )
    assert len(live_rows) == 1
    assert live_rows[0]["flags_json"] == "[]"


@pytest.mark.parametrize("flag", ["corrupt_isbn", "identifier_mismatch"])
def test_single_read_attribution_and_rating_sync_ignore_flagged_raw_isbn(database, flag):
    with transaction() as con:
        _insert_flagged_candidate_with_impression(
            con,
            title="Completely Unrelated Gardening Guide",
            author="Different Author",
            isbn13=DUNE_ISBN13,
            flag=flag,
            presented_at="2026-01-01T12:00:00+00:00",
        )
        read_id = int(
            con.execute(
                "INSERT INTO reads(title, author, rating, read_at, isbn, source) "
                "VALUES(?,?,?,?,?,?)",
                ("Dune", "Frank Herbert", 5, "2026-01-10", DUNE_ISBN13, "goodreads_csv"),
            ).lastrowid
        )
        read_row = dict(con.execute("SELECT * FROM reads WHERE id=?", (read_id,)).fetchone())

        best_cand, best_imp = learning.select_best_candidate_for_read_in_connection(
            con,
            read_row,
            read_time=datetime(2026, 1, 10, tzinfo=UTC),
            day_precision=True,
        )
        assert best_cand is None
        assert best_imp is None

        summary = learning.sync_read_rating_in_connection(con, read_row)
        assert summary.get("outcomes_written", 0) == 0
        outcomes = con.execute("SELECT * FROM recommendation_outcomes").fetchall()
        events = con.execute("SELECT * FROM recommendation_events").fetchall()
        assert outcomes == []
        assert events == []


@pytest.mark.parametrize("flag", ["corrupt_isbn", "identifier_mismatch"])
def test_evaluation_and_reading_history_exclude_flagged_raw_isbn(database, flag):
    # Offline evaluation enrichment + matching
    candidates = [
        {
            "id": 42,
            "title": "Completely Unrelated Gardening Guide",
            "author": "Different Author",
            "isbn13": DUNE_ISBN13,
            "isbn10": "",
            "source_url": "",
        }
    ]
    quality_rows = [
        {
            "candidate_id": 42,
            "quality_status": "accepted",
            "audit_version": "candidate-quality-v7",
            "flags_json": json.dumps([flag]),
        }
    ]
    enriched = evaluation._enrich_candidates_with_quality(candidates, quality_rows)
    reads = [
        {
            "id": 7,
            "title": "Dune",
            "author": "Frank Herbert",
            "isbn": DUNE_ISBN13,
        }
    ]
    assert identity.match_candidates_by_read_id(reads, enriched) == {}

    # GET /api/reading-history endpoint
    with transaction() as con:
        _insert_flagged_candidate_with_impression(
            con,
            title="Completely Unrelated Gardening Guide",
            author="Different Author",
            isbn13=DUNE_ISBN13,
            flag=flag,
            presented_at="2026-01-01T12:00:00+00:00",
            score=0.91,
        )
        con.execute(
            "INSERT INTO reads(title, author, rating, read_at, isbn, source) "
            "VALUES(?,?,?,?,?,?)",
            ("Dune", "Frank Herbert", 5, "2026-01-10", DUNE_ISBN13, "goodreads_csv"),
        )

    with TestClient(main.app) as client:
        response = client.get("/api/reading-history", headers=authenticated_headers())
        assert response.status_code == 200
        payload = response.json()
        assert len(payload) == 1
        assert payload[0]["title"] == "Dune"
        assert payload[0]["rank_score"] is None


def test_shelf_identity_key_cache_separates_clean_and_disqualified_and_coalesces_equivalents():
    base_clean = {
        "id": 1,
        "title": "Unrelated Gardening Guide",
        "author": "Different Author",
        "isbn13": DUNE_ISBN13,
        "quality_status": "accepted",
        "quality_isbn_verified": 0,
        "quality_audit_version": "candidate-quality-v7",
        "flags_json": "[]",
    }
    clean_omitted = {k: v for k, v in base_clean.items() if k != "flags_json"}
    clean_other_flag = {**base_clean, "flags_json": '["catalog_unmatched"]'}
    flagged_corrupt = {**base_clean, "flags_json": '["corrupt_isbn"]'}
    flagged_corrupt_reformatted = {
        **base_clean,
        "flags_json": '[ "catalog_unmatched" , "corrupt_isbn" ]',
    }
    flagged_mismatch_alias = {
        **clean_omitted,
        "quality_flags_json": '["identifier_mismatch"]',
    }

    # Clean variants coalesce to the same cache key.
    clean_key = shelf_evidence_index.snapshot_identity_cache_key(base_clean)
    assert shelf_evidence_index.snapshot_identity_cache_key(clean_omitted) == clean_key
    assert shelf_evidence_index.snapshot_identity_cache_key(clean_other_flag) == clean_key

    # Disqualified variants coalesce with each other and differ from clean.
    disqualified_key = shelf_evidence_index.snapshot_identity_cache_key(flagged_corrupt)
    assert disqualified_key != clean_key
    assert (
        shelf_evidence_index.snapshot_identity_cache_key(flagged_corrupt_reformatted)
        == disqualified_key
    )
    assert (
        shelf_evidence_index.snapshot_identity_cache_key(flagged_mismatch_alias)
        == disqualified_key
    )

    # ShelfIdentityKeyCache returns distinct match entries without collision.
    cache = shelf_evidence_index.ShelfIdentityKeyCache(maxsize=16)
    clean_entries = cache.get_or_compute(base_clean)
    flagged_entries = cache.get_or_compute(flagged_corrupt)
    assert clean_entries != flagged_entries
    assert any(DUNE_ISBN13 in key for _kind, key in clean_entries)
    assert not any(DUNE_ISBN13 in key for _kind, key in flagged_entries)
    assert len(cache) == 2


def test_evidence_archives_preserve_flags_json_and_accept_legacy_snapshots():
    new_snap = decision_evidence._snapshot(
        {
            "id": 1,
            "title": "Book",
            "author": "Author",
            "flags_json": '["corrupt_isbn"]',
        },
        decision_evidence.POOL_FIELDS,
    )
    assert new_snap["flags_json"] == '["corrupt_isbn"]'

    legacy_snap = decision_evidence._snapshot(
        {"id": 1, "title": "Book", "author": "Author"},
        decision_evidence.POOL_FIELDS,
    )
    assert "flags_json" not in legacy_snap
    assert identity.raw_isbn_disqualified(legacy_snap) is False

    new_scoring_row = scoring_evidence._revalidate_projected_row(
        {
            "id": 1,
            "title": "Book",
            "author": "Author",
            "flags_json": '["identifier_mismatch"]',
        },
        scoring_evidence.CANDIDATE_FIELDS,
    )
    assert new_scoring_row["flags_json"] == '["identifier_mismatch"]'

    legacy_scoring_row = scoring_evidence._revalidate_projected_row(
        {"id": 1, "title": "Book", "author": "Author"},
        scoring_evidence.CANDIDATE_FIELDS,
    )
    assert "flags_json" not in legacy_scoring_row
    assert identity.raw_isbn_disqualified(legacy_scoring_row) is False


def test_match_candidates_by_read_id_skips_invalid_ids_and_preserves_candidate_order():
    reads = [
        {"title": "Dune", "author": "Frank Herbert", "isbn": DUNE_ISBN13},
        {"id": None, "title": "Dune", "author": "Frank Herbert", "isbn": DUNE_ISBN13},
        {"id": "not-an-int", "title": "Dune", "author": "Frank Herbert", "isbn": DUNE_ISBN13},
        {"id": "7", "title": "Dune", "author": "Frank Herbert", "isbn": DUNE_ISBN13},
    ]
    candidates = [
        {
            "id": 101,
            "title": "Dune",
            "author": "Unknown Author",
            "isbn13": "",
            "isbn10": "",
            "source_url": "",
        },
        {
            "id": 102,
            "title": "Unrelated Book",
            "author": "Someone Else",
            "isbn13": "",
            "isbn10": "",
            "source_url": "",
        },
        {
            "id": 103,
            "title": "Dune",
            "author": "Frank Herbert",
            "isbn13": DUNE_ISBN13,
            "isbn10": "",
            "source_url": "",
        },
        {
            "id": 104,
            "title": "Dune: Deluxe Edition",
            "author": "Frank Herbert",
            "isbn13": "",
            "isbn10": "",
            "source_url": "",
        },
    ]

    matches = identity.match_candidates_by_read_id(reads, candidates)
    assert list(matches.keys()) == [7]
    assert [cand["id"] for cand in matches[7]] == [101, 103, 104]

    assert identity.match_candidates_by_read_id([], candidates) == {}
    assert identity.match_candidates_by_read_id(reads, []) == {}
