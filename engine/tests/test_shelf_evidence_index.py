from __future__ import annotations

import hashlib
import json
import sqlite3
import zlib
from pathlib import Path

from afterword_engine import database as db_module
from afterword_engine.config import settings
from afterword_engine.database import (
    MIGRATIONS,
    SHELF_EVIDENCE_MATCH_INDEX_MIGRATION_VERSION,
    connect,
    initialize,
    transaction,
)
from afterword_engine.shelf_evidence_index import (
    COMBINED_TO_READ_EXPLANATION as COMBINED_TO_READ_SHELF_EXPLANATION,
    GOODREADS_TO_READ_EXPLANATION as GOODREADS_TO_READ_SHELF_EXPLANATION,
    STORYGRAPH_TO_READ_EXPLANATION as STORYGRAPH_TO_READ_SHELF_EXPLANATION,
    backfill_shelf_evidence_matches,
    batch_payload_shelf_match_rows_with_status,
    batch_shelf_providers_by_candidate,
    candidate_has_shelf_evidence,
    encode_shelf_match_key,
    exposure_shelf_match_rows_with_status,
    providers_match_filter,
    run_pools_shelf_match_rows_with_status,
    shelf_provider_for_source,
    snapshot_shelf_providers,
)


# Simulated #411 / #457 source-scoped goodreads_shelf_items rebuild SQL so we can verify
# bidirectional migration compatibility in both (37=#454, 38=#411/#457) and (37=#411/#457, 38=#454) orders.
SIMULATED_SOURCE_SCOPED_SHELF_REBUILD_SQL = """
CREATE TABLE goodreads_shelf_items_new (
  id INTEGER PRIMARY KEY,
  shelf TEXT NOT NULL CHECK(shelf IN ('to-read', 'currently-reading', 'did-not-finish')),
  source TEXT NOT NULL DEFAULT 'goodreads_csv'
    CHECK(source IN ('goodreads_rss', 'goodreads_csv', 'storygraph_csv', 'legacy')),
  title TEXT NOT NULL,
  author TEXT NOT NULL DEFAULT '',
  isbn TEXT,
  openlibrary_work_id TEXT,
  added_at TEXT,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  additional_authors TEXT NOT NULL DEFAULT ''
);
INSERT INTO goodreads_shelf_items_new (
  id, shelf, source, title, author, isbn, openlibrary_work_id,
  added_at, updated_at, additional_authors
)
SELECT
  id, shelf, source, title, author, isbn, openlibrary_work_id,
  added_at, updated_at, additional_authors
FROM goodreads_shelf_items;
DROP TABLE goodreads_shelf_items;
ALTER TABLE goodreads_shelf_items_new RENAME TO goodreads_shelf_items;
CREATE INDEX idx_goodreads_shelf_items_shelf ON goodreads_shelf_items(shelf);
CREATE INDEX idx_goodreads_shelf_items_source_shelf ON goodreads_shelf_items(source, shelf);
CREATE INDEX idx_goodreads_shelf_items_isbn ON goodreads_shelf_items(isbn) WHERE isbn IS NOT NULL;
"""


def test_source_and_provider_semantics_coordinate_with_goodreads_and_storygraph() -> None:
    assert shelf_provider_for_source("goodreads_csv") == "goodreads"
    assert shelf_provider_for_source("goodreads_rss") == "goodreads"
    assert shelf_provider_for_source("legacy") == "goodreads"
    assert shelf_provider_for_source("goodreads") == "goodreads"
    assert shelf_provider_for_source("storygraph_csv") == "storygraph"
    assert shelf_provider_for_source("storygraph") == "storygraph"
    assert shelf_provider_for_source("bookwyrm_csv") == "bookwyrm"
    assert shelf_provider_for_source("calibre_csv") == "calibre"
    assert shelf_provider_for_source("openlibrary_csv") == "openlibrary"
    assert shelf_provider_for_source("openreads_csv") == "openreads"
    assert shelf_provider_for_source("librarything_tsv") == "librarything"
    assert shelf_provider_for_source("any") is None
    assert shelf_provider_for_source("all") is None
    assert shelf_provider_for_source(None) is None
    assert shelf_provider_for_source("") is None
    assert shelf_provider_for_source("custom_shelf_provider") == "custom_shelf_provider"

    # StoryGraph-only candidate with legacy on_goodreads_to_read=True in candidate_outputs (#411/#457)
    # must resolve strictly to {'storygraph'} from its explanation label, never leaking 'goodreads'.
    sg_snap = {
        "id": 101,
        "title": "The Spear Cuts Through Water",
        "author": "Simon Jimenez",
        "on_goodreads_to_read": True,
        "shelf_boost": 10.0,
        "explanation": [STORYGRAPH_TO_READ_SHELF_EXPLANATION],
    }
    assert candidate_has_shelf_evidence(sg_snap) is True
    assert snapshot_shelf_providers(sg_snap) == frozenset({"storygraph"})
    assert providers_match_filter(snapshot_shelf_providers(sg_snap), "storygraph") is True
    assert providers_match_filter(snapshot_shelf_providers(sg_snap), "goodreads") is False
    assert providers_match_filter(snapshot_shelf_providers(sg_snap), None) is True

    # Combined Goodreads + StoryGraph shelf explanation resolves to both providers.
    both_snap = {
        "id": 102,
        "title": "Babel",
        "author": "R.F. Kuang",
        "on_goodreads_to_read": True,
        "on_storygraph_to_read": True,
        "shelf_boost": 10.0,
        "explanation": json.dumps(["Strong semantic match", COMBINED_TO_READ_SHELF_EXPLANATION]),
    }
    assert snapshot_shelf_providers(both_snap) == frozenset({"goodreads", "storygraph"})
    assert providers_match_filter(snapshot_shelf_providers(both_snap), "goodreads") is True
    assert providers_match_filter(snapshot_shelf_providers(both_snap), "storygraph") is True

    # Legacy boost-only snapshot without explanation falls back to {'any'} so any shelf purge catches it.
    legacy_boost_snap = {"id": 103, "title": "Legacy Boost", "author": "Anon", "shelf_boost": 5.0}
    assert snapshot_shelf_providers(legacy_boost_snap) == frozenset({"any"})
    assert providers_match_filter(snapshot_shelf_providers(legacy_boost_snap), "goodreads") is True
    assert providers_match_filter(snapshot_shelf_providers(legacy_boost_snap), "storygraph") is True

    # #411 input_selection split lists + #457 to_read_candidate_sources map + v1/v2 candidate_outputs
    batch_411 = {
        "input_selection": {
            "to_read_candidate_ids": [1, 2, 3],
            "goodreads_to_read_candidate_ids": [1, 3],
            "storygraph_to_read_candidate_ids": [2, 3],
        },
        "candidate_outputs": [
            {"candidate_id": 1, "on_goodreads_to_read": True, "explanation": [GOODREADS_TO_READ_SHELF_EXPLANATION]},
            {"candidate_id": 2, "on_goodreads_to_read": True, "explanation": [STORYGRAPH_TO_READ_SHELF_EXPLANATION]},
            {"candidate_id": 3, "on_goodreads_to_read": True, "explanation": [COMBINED_TO_READ_SHELF_EXPLANATION]},
        ],
    }
    by_cid_411 = batch_shelf_providers_by_candidate(batch_411)
    assert by_cid_411 == {
        1: frozenset({"goodreads"}),
        2: frozenset({"storygraph"}),
        3: frozenset({"goodreads", "storygraph"}),
    }

    batch_457 = {
        "input_selection": {
            "to_read_candidate_ids": [10, 20, 30],
            "to_read_candidate_sources": {
                "10": ["goodreads"],
                "20": ["storygraph_csv"],
                "30": ["goodreads_rss", "storygraph"],
            },
        },
        "candidate_inputs": [
            {"id": 10, "title": "GR Only", "author": "Author A"},
            {"id": 20, "title": "SG Only", "author": "Author B"},
            {"id": 30, "title": "Shared Book", "author": "Author C"},
        ],
    }
    rows_457, indexed_457 = batch_payload_shelf_match_rows_with_status("batch-457", batch_457)
    assert indexed_457 is True
    providers_by_cid: dict[int, set[str]] = {}
    for _kind, _mkey, prov, _bid, cid in rows_457:
        providers_by_cid.setdefault(cid, set()).add(prov)
    assert providers_by_cid == {
        10: {"goodreads"},
        20: {"storygraph"},
        30: {"goodreads", "storygraph"},
    }


def test_minimal_exposures_output_only_batches_and_unkeyed_status() -> None:
    # Minimal exposure (snapshot_json='{}') derives exact/prefix/candidate keys from source_item.
    minimal_source = {
        "id": 77,
        "title": "The House of Infinite Halls: The Lost Notebooks",
        "author": "Susanna Clarke",
        "isbn13": "9781635575637",
        "explanation": [STORYGRAPH_TO_READ_SHELF_EXPLANATION],
    }
    exp_rows, exp_indexed = exposure_shelf_match_rows_with_status(
        "run-minimal", 77, {}, source_item=minimal_source
    )
    assert exp_indexed is True
    assert {r[0] for r in exp_rows} == {"exact", "prefix", "candidate"}
    assert {r[2] for r in exp_rows} == {"storygraph"}
    assert (
        "exact",
        encode_shelf_match_key(("isbn", "9781635575637")),
        "storygraph",
        "run-minimal",
        77,
    ) in exp_rows

    # Unkeyed shelf-evidenced snapshot (no positive id and no title/author/isbn/work_id) stays indexed=False.
    unkeyed_rows, unkeyed_indexed = exposure_shelf_match_rows_with_status(
        "run-unkeyed", 0, {"shelf_boost": 4.0}
    )
    assert unkeyed_rows == []
    assert unkeyed_indexed is False

    # Legacy v1 output-only batch (no candidate_inputs) still extracts candidate & snapshot keys.
    legacy_v1_batch = {
        "schema_version": 1,
        "candidate_outputs": [
            {
                "id": 505,
                "title": "Output Only Legacy Book",
                "author": "Legacy Author",
                "shelf_boost": 8.0,
                "explanation": [GOODREADS_TO_READ_SHELF_EXPLANATION],
            }
        ],
    }
    v1_rows, v1_indexed = batch_payload_shelf_match_rows_with_status("batch-v1-out", legacy_v1_batch)
    assert v1_indexed is True
    assert ("candidate", "505", "goodreads", "batch-v1-out", 505) in v1_rows
    assert any(r[0] == "exact" for r in v1_rows)

    # Compact stage-delta v2 run hydrates StoryGraph explanation on final pool from base pool identity.
    v2_run = {
        "schema_version": 2,
        "pools": {
            "base": [
                {
                    "id": 808,
                    "title": "Hydrated StoryGraph Novel: The Lost Notebooks",
                    "author": "Delta Author",
                }
            ],
            "final": [
                {
                    "id": 808,
                    "score": 91.0,
                    "explanation": [STORYGRAPH_TO_READ_SHELF_EXPLANATION],
                }
            ],
        },
    }
    run_rows, run_indexed = run_pools_shelf_match_rows_with_status("run-v2-sg", v2_run["pools"])
    assert run_indexed is True
    assert {r[2] for r in run_rows} == {"storygraph"}
    assert (
        "prefix",
        encode_shelf_match_key(("set:delta author", "hydrated storygraph novel")),
        "storygraph",
        "run-v2-sg",
    ) in run_rows


def _compress_payload(payload: dict) -> tuple[bytes, str, int]:
    raw = json.dumps(payload).encode("utf-8")
    return zlib.compress(raw, level=1), hashlib.sha256(raw).hexdigest(), len(raw)


def test_bidirectional_migration_order_with_source_scoped_shelves_and_truthful_backfill(
    tmp_path: Path, monkeypatch
) -> None:
    shelf_idx_sql = dict(MIGRATIONS)[SHELF_EVIDENCE_MATCH_INDEX_MIGRATION_VERSION]
    base_migrations = [
        item for item in MIGRATIONS if item[0] < SHELF_EVIDENCE_MATCH_INDEX_MIGRATION_VERSION
    ]
    v_first = SHELF_EVIDENCE_MATCH_INDEX_MIGRATION_VERSION
    v_second = v_first + 1

    # Order A: #454 shelf match index at v_first, then #411/#457 shelf table rebuild at v_second.
    db_order_a = tmp_path / "order_a.db"
    monkeypatch.setattr(settings, "db", str(db_order_a))
    monkeypatch.setattr(settings, "backup_dir", "")
    monkeypatch.setattr(db_module, "MIGRATIONS", base_migrations)
    initialize(seed_demo=False)

    monkeypatch.setattr(
        db_module,
        "MIGRATIONS",
        [*base_migrations, (v_first, shelf_idx_sql)],
    )
    monkeypatch.setattr(db_module, "SHELF_EVIDENCE_MATCH_INDEX_MIGRATION_VERSION", v_first)
    initialize(seed_demo=False)

    monkeypatch.setattr(
        db_module,
        "MIGRATIONS",
        [
            *base_migrations,
            (v_first, shelf_idx_sql),
            (v_second, SIMULATED_SOURCE_SCOPED_SHELF_REBUILD_SQL),
        ],
    )
    initialize(seed_demo=False)
    with connect() as con:
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf, source, title, author) "
            "VALUES('to-read', 'storygraph_csv', 'StoryGraph Queued', 'SG Author'), "
            "      ('did-not-finish', 'storygraph_csv', 'StoryGraph DNF', 'SG Author')"
        )
        applied_a = [
            int(r[0]) for r in con.execute("SELECT version FROM schema_migrations ORDER BY version").fetchall()
        ]
        assert applied_a[-2:] == [v_first, v_second]

    # Order B: #411/#457 shelf table rebuild lands first at v_first, StoryGraph & corrupt legacy
    # archives are recorded, and #454 shelf match index runs afterward at v_second!
    db_order_b = tmp_path / "order_b.db"
    monkeypatch.setattr(settings, "db", str(db_order_b))
    monkeypatch.setattr(
        db_module,
        "MIGRATIONS",
        [*base_migrations, (v_first, SIMULATED_SOURCE_SCOPED_SHELF_REBUILD_SQL)],
    )
    monkeypatch.setattr(db_module, "SHELF_EVIDENCE_MATCH_INDEX_MIGRATION_VERSION", v_second)
    initialize(seed_demo=False)

    with transaction() as con:
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf, source, title, author, isbn) "
            "VALUES('to-read', 'storygraph_csv', 'StoryGraph Pre38 Book', 'SG Writer', '9780593135204')"
        )
        sg_batch_blob, sg_batch_sha, sg_batch_len = _compress_payload(
            {
                "input_selection": {
                    "to_read_candidate_ids": [301, 302],
                    "to_read_candidate_sources": {
                        "301": ["storygraph_csv"],
                        "302": ["goodreads_csv", "storygraph_csv"],
                    },
                },
                "candidate_inputs": [
                    {"id": 301, "title": "StoryGraph Pre38 Book", "author": "SG Writer", "isbn13": "9780593135204"},
                    {"id": 302, "title": "Shared Pre38 Book", "author": "Both Writer"},
                ],
                "candidate_outputs": [
                    {"candidate_id": 301, "on_goodreads_to_read": True, "explanation": [STORYGRAPH_TO_READ_SHELF_EXPLANATION]},
                    {"candidate_id": 302, "on_goodreads_to_read": True, "explanation": [COMBINED_TO_READ_SHELF_EXPLANATION]},
                ],
            }
        )
        con.execute(
            "INSERT INTO scoring_batches(id, schema_version, capture_status, captured_at, "
            "payload_encoding, payload, payload_sha256, payload_bytes) "
            "VALUES('sg-pre38-batch', 2, 'complete', '2026-11-01T00:00:00Z', 'zlib-json', ?, ?, ?)",
            (sg_batch_blob, sg_batch_sha, sg_batch_len),
        )
        # Seed a corrupt 'complete' batch and an unkeyed shelf-evidenced batch: backfill must NOT mark them indexed!
        con.execute(
            "INSERT INTO scoring_batches(id, schema_version, capture_status, captured_at, "
            "payload_encoding, payload, payload_sha256, payload_bytes) "
            "VALUES('corrupt-pre38-batch', 2, 'complete', '2026-11-01T00:00:00Z', 'zlib-json', ?, 'bad', 7)",
            (b"not-zlib",),
        )
        unkeyed_blob, unkeyed_sha, unkeyed_len = _compress_payload(
            {"candidate_outputs": [{"shelf_boost": 5.0}]}
        )
        con.execute(
            "INSERT INTO scoring_batches(id, schema_version, capture_status, captured_at, "
            "payload_encoding, payload, payload_sha256, payload_bytes) "
            "VALUES('unkeyed-pre38-batch', 1, 'complete', '2026-11-01T00:00:00Z', 'zlib-json', ?, ?, ?)",
            (unkeyed_blob, unkeyed_sha, unkeyed_len),
        )

        con.execute(
            "INSERT INTO recommendation_runs(id, policy, policy_version, candidate_count) "
            "VALUES('sg-pre38-run', 'p', 'v1', 2), ('corrupt-pre38-run', 'p', 'v1', 1)"
        )
        sg_run_blob, sg_run_sha, sg_run_len = _compress_payload(
            {
                "schema_version": 2,
                "pools": {
                    "base": [
                        {"id": 301, "title": "StoryGraph Pre38 Book", "author": "SG Writer"},
                        {"id": 302, "title": "Shared Pre38 Book", "author": "Both Writer"},
                    ],
                    "final": [
                        {"id": 301, "score": 92.0, "explanation": [STORYGRAPH_TO_READ_SHELF_EXPLANATION]},
                        {"id": 302, "score": 90.0, "explanation": [COMBINED_TO_READ_SHELF_EXPLANATION]},
                    ],
                },
            }
        )
        con.execute(
            "INSERT INTO recommendation_run_evidence(run_id, schema_version, capture_status, captured_at, "
            "payload_encoding, payload, payload_sha256, payload_bytes) "
            "VALUES('sg-pre38-run', 2, 'complete', '2026-11-01T00:00:00Z', 'zlib-json', ?, ?, ?)",
            (sg_run_blob, sg_run_sha, sg_run_len),
        )
        con.execute(
            "INSERT INTO recommendation_run_evidence(run_id, schema_version, capture_status, captured_at, "
            "payload_encoding, payload, payload_sha256, payload_bytes) "
            "VALUES('corrupt-pre38-run', 2, 'complete', '2026-11-01T00:00:00Z', 'zlib-json', ?, 'bad', 8)",
            (b"not-zlib",),
        )
        con.execute(
            "INSERT INTO recommendation_evidence_exposures("
            "run_id, candidate_id, identity_hash, rank, score, propensity, presented_at, "
            "candidate_snapshot_json, snapshot_status"
            ") VALUES('sg-pre38-run', 301, 'h301', 1, 92.0, 1.0, '2026-11-01T00:00:00Z', ?, 'complete'), "
            "        ('corrupt-pre38-run', 999, 'h999', 1, 80.0, 1.0, '2026-11-01T00:00:00Z', '{bad-json', 'complete')",
            (
                json.dumps(
                    {
                        "id": 301,
                        "title": "StoryGraph Pre38 Book",
                        "author": "SG Writer",
                        "explanation": [STORYGRAPH_TO_READ_SHELF_EXPLANATION],
                    }
                ),
            ),
        )

    # Upgrade Order B to v_second with #454 shelf match index migration and run initialize() twice for idempotency.
    monkeypatch.setattr(
        db_module,
        "MIGRATIONS",
        [
            *base_migrations,
            (v_first, SIMULATED_SOURCE_SCOPED_SHELF_REBUILD_SQL),
            (v_second, shelf_idx_sql),
        ],
    )
    initialize(seed_demo=False)
    initialize(seed_demo=False)

    with connect() as con:
        batch_providers = {
            (int(r["candidate_id"]), str(r["shelf_provider"]))
            for r in con.execute(
                "SELECT DISTINCT candidate_id, shelf_provider FROM scoring_batch_shelf_matches "
                "WHERE batch_id='sg-pre38-batch'"
            ).fetchall()
        }
        assert batch_providers == {
            (301, "storygraph"),
            (302, "goodreads"),
            (302, "storygraph"),
        }
        run_providers = {
            str(r["shelf_provider"])
            for r in con.execute(
                "SELECT DISTINCT shelf_provider FROM recommendation_run_shelf_matches "
                "WHERE run_id='sg-pre38-run'"
            ).fetchall()
        }
        assert run_providers == {"goodreads", "storygraph"}
        exp_providers = {
            str(r["shelf_provider"])
            for r in con.execute(
                "SELECT DISTINCT shelf_provider FROM recommendation_exposure_shelf_matches "
                "WHERE run_id='sg-pre38-run'"
            ).fetchall()
        }
        assert exp_providers == {"storygraph"}

        # Healthy archives are marked shelf_evidence_indexed=1, while corrupt/unkeyed stay 0 for fallback!
        indexed_batches = {
            str(r["id"]): int(r["shelf_evidence_indexed"])
            for r in con.execute("SELECT id, shelf_evidence_indexed FROM scoring_batches").fetchall()
        }
        assert indexed_batches == {
            "sg-pre38-batch": 1,
            "corrupt-pre38-batch": 0,
            "unkeyed-pre38-batch": 0,
        }
        indexed_runs = {
            str(r["run_id"]): int(r["shelf_evidence_indexed"])
            for r in con.execute(
                "SELECT run_id, shelf_evidence_indexed FROM recommendation_run_evidence"
            ).fetchall()
        }
        assert indexed_runs == {"sg-pre38-run": 1, "corrupt-pre38-run": 0}
        indexed_exps = {
            str(r["run_id"]): int(r["shelf_evidence_indexed"])
            for r in con.execute(
                "SELECT run_id, shelf_evidence_indexed FROM recommendation_evidence_exposures"
            ).fetchall()
        }
        assert indexed_exps == {"sg-pre38-run": 1, "corrupt-pre38-run": 0}

        # Re-running backfill directly is idempotent and preserves immutability triggers.
        backfill_shelf_evidence_matches(con)
        try:
            con.execute("UPDATE scoring_batches SET reason='x' WHERE id='sg-pre38-batch'")
        except sqlite3.IntegrityError as exc:
            assert "immutable" in str(exc)
        else:
            raise AssertionError("Expected immutability trigger on scoring_batches")

        # Both unscoped and provider-scoped queries use WITHOUT ROWID PRIMARY KEY without table scans.
        for match_table, cols in (
            ("scoring_batch_shelf_matches", "batch_id, candidate_id"),
            ("recommendation_run_shelf_matches", "run_id"),
            ("recommendation_exposure_shelf_matches", "run_id"),
        ):
            scoped_plan = " | ".join(
                str(r["detail"])
                for r in con.execute(
                    f"EXPLAIN QUERY PLAN SELECT {cols} FROM {match_table} "
                    "WHERE key_kind='exact' AND match_key IN ('k1', 'k2') "
                    "AND shelf_provider IN ('storygraph', 'any')"
                ).fetchall()
            )
            assert "PRIMARY KEY" in scoped_plan
            assert "SCAN" not in scoped_plan
