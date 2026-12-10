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
    query_exposure_shelf_matches,
    query_run_shelf_matches_table,
    query_scoring_batch_shelf_matches,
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
    migrations_by_version = dict(MIGRATIONS)
    multi_tracker_sql = migrations_by_version[37]
    impression_idx_sql = migrations_by_version[38]
    shelf_idx_sql = migrations_by_version[SHELF_EVIDENCE_MATCH_INDEX_MIGRATION_VERSION]
    base_migrations = [item for item in MIGRATIONS if item[0] < 37]
    v_first = 37
    v_second = 38
    v_third = SHELF_EVIDENCE_MATCH_INDEX_MIGRATION_VERSION
    assert v_third == 39

    # Order A: #454 shelf match index at v_first (37), then #470 multi-tracker shelf rebuild (38) and #473 impression index (39).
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
            (v_second, multi_tracker_sql),
            (v_third, impression_idx_sql),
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
        assert applied_a[-3:] == [v_first, v_second, v_third]

    # Order B: #470 (37) and #473 (38) land first, StoryGraph & corrupt legacy
    # archives are recorded, and #454 shelf match index runs afterward at v_third (39)!
    db_order_b = tmp_path / "order_b.db"
    monkeypatch.setattr(settings, "db", str(db_order_b))
    monkeypatch.setattr(
        db_module,
        "MIGRATIONS",
        [
            *base_migrations,
            (v_first, multi_tracker_sql),
            (v_second, impression_idx_sql),
        ],
    )
    monkeypatch.setattr(db_module, "SHELF_EVIDENCE_MATCH_INDEX_MIGRATION_VERSION", v_third)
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

    # Upgrade Order B to v_third with #454 shelf match index migration and run initialize() twice for idempotency.
    monkeypatch.setattr(
        db_module,
        "MIGRATIONS",
        [
            *base_migrations,
            (v_first, multi_tracker_sql),
            (v_second, impression_idx_sql),
            (v_third, shelf_idx_sql),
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


def test_provider_scoped_purge_across_migrated_and_legacy_rows_through_rotation_and_replay(
    tmp_path: Path, monkeypatch
) -> None:
    import ast
    import copy

    import afterword_engine.decision_evidence as decision_evidence_module
    import afterword_engine.scoring_evidence as scoring_evidence_module
    import afterword_engine.shelf_evidence_index as shelf_index_module
    import numpy as np
    from afterword_engine import evidence_archive
    from afterword_engine.decision_evidence import (
        build_decision_evidence,
        evidence_budget_summary,
        load_decision_evidence,
        persist_run_evidence,
        set_evidence_rotation_enabled,
        verify_decision_evidence_replay,
    )
    from afterword_engine.embeddings import content_hash, vector_blob
    from afterword_engine.ingestion import purge_deleted_shelf_evidence
    from afterword_engine.learning import (
        create_recommendation_run,
        record_event_in_connection,
    )
    from afterword_engine.ranking import rank_candidates
    from afterword_engine.scoring import SCORING_BATCH_SIZE, document
    from afterword_engine.scoring_evidence import (
        build_scoring_batch_evidence,
        load_scoring_batch,
        persist_scoring_batch,
        verify_scoring_batch_replay,
    )
    from tests.test_evidence_archive import _expected_evidence_budget_bytes

    # 0) Verify both evidence writers and shelf_evidence_index delegate zlib codec, quota,
    #    and checksum validation to evidence_archive rather than importing zlib directly.
    for mod in (decision_evidence_module, scoring_evidence_module, shelf_index_module):
        tree = ast.parse(Path(mod.__file__).read_text(encoding="utf-8"))
        imported_modules = {
            alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.Import)
            for alias in node.names
        } | {
            node.module
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom) and node.module
        }
        assert "zlib" not in imported_modules

    # 1) Initialize at pre-index migration 37 (which includes multi-tracker goodreads_shelf_items)
    #    so migrated archives are genuinely captured BEFORE migration 38 exists.
    shelf_idx_sql = dict(MIGRATIONS)[SHELF_EVIDENCE_MATCH_INDEX_MIGRATION_VERSION]
    base_migrations = [
        item for item in MIGRATIONS if item[0] < SHELF_EVIDENCE_MATCH_INDEX_MIGRATION_VERSION
    ]
    v_shelf_index = SHELF_EVIDENCE_MATCH_INDEX_MIGRATION_VERSION

    db_path = tmp_path / "provider_rotation_replay.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    monkeypatch.setattr(settings, "backup_dir", "")
    monkeypatch.setattr(
        db_module,
        "MIGRATIONS",
        base_migrations,
    )
    monkeypatch.setattr(
        db_module, "SHELF_EVIDENCE_MATCH_INDEX_MIGRATION_VERSION", v_shelf_index
    )
    initialize(seed_demo=False)

    vec_read = np.asarray([0.8, 0.6, 0.0, 0.0], dtype=np.float32)
    vec_rot_mig = np.asarray([0.0, 0.0, 1.0, 0.0], dtype=np.float32)
    vec_rot_leg = np.asarray([0.0, 0.0, 0.0, 1.0], dtype=np.float32)
    vec_overlap = np.asarray([0.7, 0.7, 0.1, 0.0], dtype=np.float32)
    vec_gr = np.asarray([0.9, 0.4, 0.1, 0.0], dtype=np.float32)
    vec_sg_mig = np.asarray([0.3, 0.9, 0.2, 0.0], dtype=np.float32)
    vec_sg_leg = np.asarray([0.2, 0.8, 0.5, 0.0], dtype=np.float32)
    vec_trigger = np.asarray([0.5, 0.5, 0.5, 0.5], dtype=np.float32)

    def _boosted_ranked(read_row_in, read_vec_in, cand_items, cand_vecs_list, labels_by_cid):
        ranked = rank_candidates([read_row_in], [read_vec_in], cand_items, cand_vecs_list)
        out = []
        for item in ranked:
            copied = copy.deepcopy(item)
            cid = int(copied["id"])
            base_s = float(copied["score"])
            label = labels_by_cid.get(cid)
            if label:
                copied["score"] = round(min(100.0, base_s + 10.0), 1)
                copied["explanation"] = [label, *list(copied.get("explanation") or [])]
                copied["on_goodreads_to_read"] = True
            else:
                copied["on_goodreads_to_read"] = False
            copied["base_score"] = base_s
            copied["shelf_boost"] = round(float(copied["score"]) - base_s, 1)
            out.append(copied)
        return out

    def _serving_card(cand_row_in, ranked_item, batch_id_str):
        return {
            **dict(cand_row_in),
            "score": float(ranked_item["score"]),
            "explanation": list(ranked_item["explanation"]),
            "score_batch_id": batch_id_str,
            "status": "recommended",
        }

    with transaction() as con:
        source_id = int(
            con.execute("SELECT id FROM sources WHERE is_default=1 LIMIT 1").fetchone()[0]
        )
        con.execute("UPDATE settings SET value='local' WHERE key='embedding_backend'")
        con.execute("UPDATE settings SET value='hashing-768' WHERE key='embedding_model'")
        read_id = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) "
                "VALUES('Anchor Literary Read','A. Reader',5.0,'2026-01-01','fixture')"
            ).lastrowid
        )
        read_row = dict(con.execute("SELECT * FROM reads WHERE id=?", (read_id,)).fetchone())

        def _incompressible_synopsis(slug: str) -> str:
            import hashlib

            return " ".join(
                f"ch-{idx}-{hashlib.sha256(f'{slug}:{idx}'.encode('utf-8')).hexdigest()[:16]}"
                for idx in range(220)
            )

        def _make_cand(
            slug: str,
            title: str,
            author: str,
            isbn13: str,
            vec: np.ndarray,
            *,
            synopsis: str | None = None,
        ) -> dict:
            desc = synopsis if synopsis is not None else f"Synopsis for {title}"
            cid = int(
                con.execute(
                    "INSERT INTO candidates(source_id,normalized_key,title,author,description,genres,isbn13,score,status) "
                    "VALUES(?,?,?,?,?,'[]',?,84.0,'recommended')",
                    (source_id, slug, title, author, desc, isbn13),
                ).lastrowid
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.9,"
                "metadata_confidence=0.85,isbn13=? WHERE candidate_id=?",
                (isbn13, cid),
            )
            row = {
                **dict(con.execute("SELECT * FROM candidates WHERE id=?", (cid,)).fetchone()),
                "genres": [],
                "source_weight": 1.0,
                "catalog_confidence": 0.9,
                "quality_status": "accepted",
                "quality_score": 0.9,
                "quality_isbn13": isbn13,
            }
            con.execute(
                "INSERT INTO embeddings(entity_type,entity_id,backend,model,vector,dimensions,content_hash) "
                "VALUES('candidate',?,'local','hashing-768',?,?,?)",
                (cid, vector_blob(vec), int(vec.size), content_hash(document(row))),
            )
            return row

        con.execute(
            "INSERT INTO embeddings(entity_type,entity_id,backend,model,vector,dimensions,content_hash) "
            "VALUES('read',?,'local','hashing-768',?,?,?)",
            (read_id, vector_blob(vec_read), int(vec_read.size), content_hash(document(read_row))),
        )
        cand_rot_mig = _make_cand(
            "rot-mig",
            "Aged Migrated Ephemeral",
            "R. Ephemeral",
            "9780062315007",
            vec_rot_mig,
            synopsis=_incompressible_synopsis("rot-mig"),
        )
        cand_rot_leg = _make_cand(
            "rot-leg",
            "Aged Legacy Ephemeral",
            "L. Ephemeral",
            "9780062316097",
            vec_rot_leg,
            synopsis=_incompressible_synopsis("rot-leg"),
        )
        cand_overlap = _make_cand(
            "overlap-book", "Overlap Shelf Novel", "O. Author", "9780593135204", vec_overlap
        )
        cand_gr = _make_cand(
            "gr-only-book", "Goodreads Exclusive Novel", "G. Author", "9780143127741", vec_gr
        )
        cand_sg_mig = _make_cand(
            "sg-mig-book", "StoryGraph Exclusive Novel", "S. Author", "9780316769488", vec_sg_mig
        )
        cand_sg_leg = _make_cand(
            "sg-leg-book", "StoryGraph Legacy Novel", "S. Legacy", "9781250865939", vec_sg_leg
        )
        cand_trigger = _make_cand(
            "fresh-trigger", "Fresh Non-Shelf Discovery", "N. Author", "9780374533557", vec_trigger
        )

        con.executemany(
            "INSERT INTO goodreads_shelf_items(shelf, source, title, author, isbn) "
            "VALUES(?, ?, ?, ?, ?)",
            [
                ("to-read", "goodreads_csv", "Overlap Shelf Novel", "O. Author", "9780593135204"),
                ("to-read", "storygraph_csv", "Overlap Shelf Novel", "O. Author", "9780593135204"),
                ("to-read", "goodreads_csv", "Goodreads Exclusive Novel", "G. Author", "9780143127741"),
                ("to-read", "storygraph_csv", "StoryGraph Exclusive Novel", "S. Author", "9780316769488"),
                ("to-read", "storygraph_csv", "StoryGraph Legacy Novel", "S. Legacy", "9781250865939"),
            ],
        )

        # Pre-migration 1: Aged unreferenced StoryGraph batch + unattributed run (to be evicted by rotation).
        rot_mig_ranked = _boosted_ranked(
            read_row,
            vec_read,
            [cand_rot_mig],
            [vec_rot_mig],
            {int(cand_rot_mig["id"]): STORYGRAPH_TO_READ_SHELF_EXPLANATION},
        )
        rot_mig_batch_ev = build_scoring_batch_evidence(
            con,
            captured_at="2026-01-05T00:00:00+00:00",
            read_history=[read_row],
            rated_reads=[read_row],
            candidates=[cand_rot_mig],
            ranked=rot_mig_ranked,
            read_vectors=[vec_read],
            candidate_vectors={int(cand_rot_mig["id"]): vec_rot_mig},
            backend="local",
            model="hashing-768",
            scoring_batch_size=SCORING_BATCH_SIZE,
            to_read_candidate_ids=[int(cand_rot_mig["id"])],
        )
        rot_mig_vec_hash = next(
            item["artifact_hash"]
            for item in rot_mig_batch_ev["_vector_artifacts"]
            if item["entity_type"] == "candidate"
        )
        assert persist_scoring_batch(con, batch_id="mig-aged-rot-batch", evidence=rot_mig_batch_ev) == "complete"

        # Pre-migration 2: Goodreads-only batch + attributed run (includes Overlap Shelf Novel + Goodreads Exclusive).
        gr_mig_ranked = _boosted_ranked(
            read_row,
            vec_read,
            [cand_gr, cand_overlap],
            [vec_gr, vec_overlap],
            {
                int(cand_gr["id"]): GOODREADS_TO_READ_SHELF_EXPLANATION,
                int(cand_overlap["id"]): GOODREADS_TO_READ_SHELF_EXPLANATION,
            },
        )
        gr_mig_batch_ev = build_scoring_batch_evidence(
            con,
            captured_at="2026-02-01T00:00:00+00:00",
            read_history=[read_row],
            rated_reads=[read_row],
            candidates=[cand_gr, cand_overlap],
            ranked=gr_mig_ranked,
            read_vectors=[vec_read],
            candidate_vectors={
                int(cand_gr["id"]): vec_gr,
                int(cand_overlap["id"]): vec_overlap,
            },
            backend="local",
            model="hashing-768",
            scoring_batch_size=SCORING_BATCH_SIZE,
            to_read_candidate_ids=[int(cand_gr["id"]), int(cand_overlap["id"])],
        )
        assert persist_scoring_batch(con, batch_id="mig-gr-batch", evidence=gr_mig_batch_ev) == "complete"
        con.execute(
            "UPDATE candidates SET score_batch_id='mig-gr-batch', explanation=? WHERE id=?",
            (json.dumps(gr_mig_ranked[0]["explanation"]), int(cand_gr["id"])),
        )

        # Pre-migration 3: StoryGraph-only batch + attributed run (with legacy on_goodreads_to_read=True).
        sg_mig_ranked = _boosted_ranked(
            read_row,
            vec_read,
            [cand_sg_mig],
            [vec_sg_mig],
            {int(cand_sg_mig["id"]): STORYGRAPH_TO_READ_SHELF_EXPLANATION},
        )
        sg_mig_batch_ev = build_scoring_batch_evidence(
            con,
            captured_at="2026-02-02T00:00:00+00:00",
            read_history=[read_row],
            rated_reads=[read_row],
            candidates=[cand_sg_mig],
            ranked=sg_mig_ranked,
            read_vectors=[vec_read],
            candidate_vectors={int(cand_sg_mig["id"]): vec_sg_mig},
            backend="local",
            model="hashing-768",
            scoring_batch_size=SCORING_BATCH_SIZE,
            to_read_candidate_ids=[int(cand_sg_mig["id"])],
        )
        sg_mig_vec_hash = next(
            item["artifact_hash"]
            for item in sg_mig_batch_ev["_vector_artifacts"]
            if item["entity_type"] == "candidate"
        )
        assert persist_scoring_batch(con, batch_id="mig-sg-batch", evidence=sg_mig_batch_ev) == "complete"

        # Pre-migration 4: Combined Goodreads+StoryGraph batch on Overlap Shelf Novel.
        both_mig_ranked = _boosted_ranked(
            read_row,
            vec_read,
            [cand_overlap],
            [vec_overlap],
            {int(cand_overlap["id"]): COMBINED_TO_READ_SHELF_EXPLANATION},
        )
        both_mig_batch_ev = build_scoring_batch_evidence(
            con,
            captured_at="2026-02-03T00:00:00+00:00",
            read_history=[read_row],
            rated_reads=[read_row],
            candidates=[cand_overlap],
            ranked=both_mig_ranked,
            read_vectors=[vec_read],
            candidate_vectors={int(cand_overlap["id"]): vec_overlap},
            backend="local",
            model="hashing-768",
            scoring_batch_size=SCORING_BATCH_SIZE,
            to_read_candidate_ids=[int(cand_overlap["id"])],
        )
        assert persist_scoring_batch(con, batch_id="mig-both-batch", evidence=both_mig_batch_ev) == "complete"
        con.execute(
            "UPDATE candidates SET score_batch_id='mig-both-batch', explanation=? WHERE id=?",
            (json.dumps(both_mig_ranked[0]["explanation"]), int(cand_overlap["id"])),
        )

    def _create_run_from_cards(cards, vec_map, ts: str, *, attributed_cid: int | None = None) -> str:
        with connect() as con:
            ev = build_decision_evidence(
                con,
                base_pool=cards,
                personalized_pool=cards,
                final_pool=cards,
                interaction_events=[],
                cached_vectors=vec_map,
                ranking_metadata={},
                discovery_slate_metadata={},
                request_context={"ranking_at": ts},
            )
            ev["captured_at"] = ts
        run_id = create_recommendation_run(cards, decision_evidence=ev)
        if attributed_cid is not None:
            with transaction() as con:
                record_event_in_connection(
                    con,
                    event_key=f"attr-{run_id}",
                    candidate_id=attributed_cid,
                    event_type="save",
                    run_id=run_id,
                    label=1.0,
                    label_kind="save",
                    confidence=0.9,
                    occurred_at=ts,
                )
        return run_id

    # Create pre-migration runs (aged unattributed run omits score_batch_id link to mig-aged-rot-batch
    # so mig-aged-rot-batch is immediately unreferenced, while mig_aged_rot_run_id itself rotates as oldest run).
    rot_mig_card = _serving_card(cand_rot_mig, rot_mig_ranked[0], None)
    mig_aged_rot_run_id = _create_run_from_cards(
        [rot_mig_card], {int(cand_rot_mig["id"]): vec_rot_mig}, "2026-01-06T00:00:00+00:00"
    )
    gr_mig_cards = [
        _serving_card(cand_gr, gr_mig_ranked[0], "mig-gr-batch"),
        _serving_card(cand_overlap, gr_mig_ranked[1], "mig-gr-batch"),
    ]
    mig_gr_run_id = _create_run_from_cards(
        gr_mig_cards,
        {int(cand_gr["id"]): vec_gr, int(cand_overlap["id"]): vec_overlap},
        "2026-02-01T01:00:00+00:00",
        attributed_cid=int(cand_gr["id"]),
    )
    sg_mig_card = _serving_card(cand_sg_mig, sg_mig_ranked[0], "mig-sg-batch")
    mig_sg_run_id = _create_run_from_cards(
        [sg_mig_card],
        {int(cand_sg_mig["id"]): vec_sg_mig},
        "2026-02-02T01:00:00+00:00",
        attributed_cid=int(cand_sg_mig["id"]),
    )
    both_mig_card = _serving_card(cand_overlap, both_mig_ranked[0], "mig-both-batch")
    mig_both_run_id = _create_run_from_cards(
        [both_mig_card],
        {int(cand_overlap["id"]): vec_overlap},
        "2026-02-03T01:00:00+00:00",
        attributed_cid=int(cand_overlap["id"]),
    )

    # Simulate catalog feed cleanup removing cand_sg_mig before migration 37 runs so its
    # backfill + purge must rely on archived exact/prefix keys rather than live candidates!
    with transaction() as con:
        con.execute("DELETE FROM candidates WHERE id=?", (int(cand_sg_mig["id"]),))

    # 2) Upgrade to migration 38 (shelf_evidence_index DDL + backfill) and verify migrated rows.
    monkeypatch.setattr(
        db_module,
        "MIGRATIONS",
        [
            *base_migrations,
            (v_shelf_index, shelf_idx_sql),
        ],
    )
    initialize(seed_demo=False)

    with connect() as con:
        for bid, expected_provs in (
            ("mig-aged-rot-batch", {"storygraph"}),
            ("mig-gr-batch", {"goodreads"}),
            ("mig-sg-batch", {"storygraph"}),
            ("mig-both-batch", {"goodreads", "storygraph"}),
        ):
            row = con.execute(
                "SELECT shelf_evidence_indexed FROM scoring_batches WHERE id=?", (bid,)
            ).fetchone()
            assert int(row["shelf_evidence_indexed"]) == 1
            provs = {
                str(r["shelf_provider"])
                for r in con.execute(
                    "SELECT DISTINCT shelf_provider FROM scoring_batch_shelf_matches WHERE batch_id=?",
                    (bid,),
                ).fetchall()
            }
            assert provs == expected_provs

    # 3) Seed post-migration LEGACY unindexed rows (shelf_evidence_indexed=0, zero *_shelf_matches rows):
    #    - Aged unreferenced legacy batch ("leg-aged-rot-batch") + unattributed legacy run (leg_aged_rot_run_id)
    #    - Legacy schema v1 Goodreads-only batch ("leg-gr-v1-batch") + v1 Goodreads run ("leg-gr-v1-run")
    #      on Overlap Shelf Novel (must SURVIVE StoryGraph purge and replay with zero drift!)
    #    - Legacy unindexed v2 StoryGraph-only batch ("leg-sg-unindexed-batch") + StoryGraph run
    #      (must be PURGED by StoryGraph purge via read_zlib_json_mapping fallback!)
    real_table_exists = decision_evidence_module._sqlite_table_exists
    monkeypatch.setattr(
        decision_evidence_module,
        "_sqlite_table_exists",
        lambda connection, table_name: False
        if table_name.endswith("_shelf_matches")
        else real_table_exists(connection, table_name),
    )
    with transaction() as con:
        # Legacy aged unreferenced batch
        rot_leg_ranked = _boosted_ranked(
            read_row,
            vec_read,
            [cand_rot_leg],
            [vec_rot_leg],
            {int(cand_rot_leg["id"]): GOODREADS_TO_READ_SHELF_EXPLANATION},
        )
        rot_leg_batch_ev = build_scoring_batch_evidence(
            con,
            captured_at="2026-01-07T00:00:00+00:00",
            read_history=[read_row],
            rated_reads=[read_row],
            candidates=[cand_rot_leg],
            ranked=rot_leg_ranked,
            read_vectors=[vec_read],
            candidate_vectors={int(cand_rot_leg["id"]): vec_rot_leg},
            backend="local",
            model="hashing-768",
            scoring_batch_size=SCORING_BATCH_SIZE,
            to_read_candidate_ids=[int(cand_rot_leg["id"])],
        )
        rot_leg_vec_hash = next(
            item["artifact_hash"]
            for item in rot_leg_batch_ev["_vector_artifacts"]
            if item["entity_type"] == "candidate"
        )
        assert persist_scoring_batch(con, batch_id="leg-aged-rot-batch", evidence=rot_leg_batch_ev) == "complete"

        # Legacy schema v1 Goodreads-only batch + run on Overlap Shelf Novel
        leg_gr_ranked = _boosted_ranked(
            read_row,
            vec_read,
            [cand_overlap],
            [vec_overlap],
            {int(cand_overlap["id"]): GOODREADS_TO_READ_SHELF_EXPLANATION},
        )
        leg_gr_v2_ev = build_scoring_batch_evidence(
            con,
            captured_at="2026-02-04T00:00:00+00:00",
            read_history=[read_row],
            rated_reads=[read_row],
            candidates=[cand_overlap],
            ranked=leg_gr_ranked,
            read_vectors=[vec_read],
            candidate_vectors={int(cand_overlap["id"]): vec_overlap},
            backend="local",
            model="hashing-768",
            scoring_batch_size=SCORING_BATCH_SIZE,
            to_read_candidate_ids=[int(cand_overlap["id"])],
        )
        leg_gr_v1_public = {
            k: v
            for k, v in leg_gr_v2_ev.items()
            if not k.startswith("_")
        }
        leg_gr_v1_public["schema_version"] = 1
        leg_gr_v1_public["input_selection"] = {
            k: v
            for k, v in leg_gr_v1_public["input_selection"].items()
            if k != "to_read_candidate_ids"
        }
        leg_gr_v1_public["candidate_outputs"] = [
            {
                k: v
                for k, v in item.items()
                if k not in {"base_score", "shelf_boost", "on_goodreads_to_read"}
            }
            for item in leg_gr_v1_public["candidate_outputs"]
        ]
        leg_gr_v1_ev = {
            **dict(leg_gr_v2_ev),
            "schema_version": 1,
            "input_selection": leg_gr_v1_public["input_selection"],
            "candidate_outputs": leg_gr_v1_public["candidate_outputs"],
            "_raw_json": evidence_archive.canonical_json(leg_gr_v1_public),
        }
        leg_gr_v1_ev.pop("_raw_json_state", None)
        assert persist_scoring_batch(con, batch_id="leg-gr-v1-batch", evidence=leg_gr_v1_ev) == "complete"

        leg_gr_card = _serving_card(cand_overlap, leg_gr_ranked[0], "leg-gr-v1-batch")
        leg_gr_run_v2 = build_decision_evidence(
            con,
            base_pool=[leg_gr_card],
            personalized_pool=[leg_gr_card],
            final_pool=[leg_gr_card],
            interaction_events=[],
            cached_vectors={int(cand_overlap["id"]): vec_overlap},
            ranking_metadata={},
            discovery_slate_metadata={},
            request_context={"ranking_at": "2026-02-04T01:00:00+00:00"},
        )
        leg_gr_run_raw = json.loads(leg_gr_run_v2["_raw_json"])
        leg_gr_run_v1_payload = {
            **{k: v for k, v in leg_gr_run_raw.items() if k != "stage_inputs"},
            "schema_version": 1,
            "pools": {
                "base": leg_gr_run_raw["pools"]["base"],
                "personalized": leg_gr_run_raw["pools"]["base"],
                "final": leg_gr_run_raw["pools"]["base"],
            },
        }
        leg_gr_run_v1_ev = {
            **{k: v for k, v in dict(leg_gr_run_v2).items() if k != "stage_inputs"},
            "schema_version": 1,
            "pools": leg_gr_run_v1_payload["pools"],
            "_raw_json": evidence_archive.canonical_json(leg_gr_run_v1_payload),
        }
        leg_gr_run_v1_ev.pop("_raw_json_state", None)
        # Legacy unindexed v2 StoryGraph-only batch + run
        sg_leg_ranked = _boosted_ranked(
            read_row,
            vec_read,
            [cand_sg_leg],
            [vec_sg_leg],
            {int(cand_sg_leg["id"]): STORYGRAPH_TO_READ_SHELF_EXPLANATION},
        )
        sg_leg_batch_ev = build_scoring_batch_evidence(
            con,
            captured_at="2026-02-05T00:00:00+00:00",
            read_history=[read_row],
            rated_reads=[read_row],
            candidates=[cand_sg_leg],
            ranked=sg_leg_ranked,
            read_vectors=[vec_read],
            candidate_vectors={int(cand_sg_leg["id"]): vec_sg_leg},
            backend="local",
            model="hashing-768",
            scoring_batch_size=SCORING_BATCH_SIZE,
            to_read_candidate_ids=[int(cand_sg_leg["id"])],
        )
        sg_leg_vec_hash = next(
            item["artifact_hash"]
            for item in sg_leg_batch_ev["_vector_artifacts"]
            if item["entity_type"] == "candidate"
        )
        assert persist_scoring_batch(con, batch_id="leg-sg-unindexed-batch", evidence=sg_leg_batch_ev) == "complete"

    leg_gr_v1_run_id = create_recommendation_run([leg_gr_card], decision_evidence=leg_gr_run_v1_ev)
    with transaction() as con:
        record_event_in_connection(
            con,
            event_key="attr-leg-gr-v1",
            candidate_id=int(cand_overlap["id"]),
            event_type="save",
            run_id=leg_gr_v1_run_id,
            label=1.0,
            label_kind="save",
            confidence=0.9,
            occurred_at="2026-02-04T01:05:00+00:00",
        )
    rot_leg_card = _serving_card(cand_rot_leg, rot_leg_ranked[0], None)
    leg_aged_rot_run_id = _create_run_from_cards(
        [rot_leg_card], {int(cand_rot_leg["id"]): vec_rot_leg}, "2026-01-08T00:00:00+00:00"
    )
    sg_leg_card = _serving_card(cand_sg_leg, sg_leg_ranked[0], "leg-sg-unindexed-batch")
    leg_sg_unindexed_run_id = _create_run_from_cards(
        [sg_leg_card],
        {int(cand_sg_leg["id"]): vec_sg_leg},
        "2026-02-05T01:00:00+00:00",
        attributed_cid=int(cand_sg_leg["id"]),
    )
    monkeypatch.setattr(decision_evidence_module, "_sqlite_table_exists", real_table_exists)

    # Delete cand_sg_leg from live candidates too so legacy fallback must match snapshot keys directly.
    with transaction() as con:
        con.execute("DELETE FROM candidates WHERE id=?", (int(cand_sg_leg["id"]),))

    with connect() as con:
        for bid in ("leg-aged-rot-batch", "leg-gr-v1-batch", "leg-sg-unindexed-batch"):
            assert (
                int(
                    con.execute(
                        "SELECT shelf_evidence_indexed FROM scoring_batches WHERE id=?", (bid,)
                    ).fetchone()[0]
                )
                == 0
            )
            assert (
                int(
                    con.execute(
                        "SELECT COUNT(*) FROM scoring_batch_shelf_matches WHERE batch_id=?", (bid,)
                    ).fetchone()[0]
                )
                == 0
            )
        for rid in (leg_aged_rot_run_id, leg_gr_v1_run_id, leg_sg_unindexed_run_id):
            assert (
                int(
                    con.execute(
                        "SELECT shelf_evidence_indexed FROM recommendation_run_evidence WHERE run_id=?",
                        (rid,),
                    ).fetchone()[0]
                )
                == 0
            )

        # Verify StoryGraph-only, combined, and Goodreads-only migrated + legacy batches/runs
        # all pass checksum validation and zero-drift replay BEFORE rotation/purge!
        for bid in (
            "mig-gr-batch",
            "mig-sg-batch",
            "mig-both-batch",
            "leg-gr-v1-batch",
            "leg-sg-unindexed-batch",
        ):
            loaded_b = load_scoring_batch(con, bid)
            assert loaded_b is not None
            assert verify_scoring_batch_replay(loaded_b)["matches_archived"] is True
        for rid in (
            mig_gr_run_id,
            mig_sg_run_id,
            mig_both_run_id,
            leg_gr_v1_run_id,
            leg_sg_unindexed_run_id,
        ):
            loaded_r = load_decision_evidence(con, rid)
            assert loaded_r is not None
            assert verify_decision_evidence_replay(loaded_r)["matches_archived"] is True

        used_pre_rotation = evidence_archive.archive_used_bytes(con)
        assert used_pre_rotation == _expected_evidence_budget_bytes(con)

        # Measure exact byte contribution of the 4 aged unattributed artifacts via rolled-back
        # savepoints so tightening MAX_STORED_EVIDENCE_BYTES forces watermark rotation (80% -> <=65%)
        # to evict ALL 4 aged migrated + legacy artifacts while retaining every attributed artifact.
        con.execute("SAVEPOINT measure_last_run")
        con.execute(
            "DELETE FROM recommendation_evidence_exposures WHERE run_id=?",
            (leg_aged_rot_run_id,),
        )
        con.execute(
            "DELETE FROM recommendation_run_evidence WHERE run_id=?",
            (leg_aged_rot_run_id,),
        )
        last_aged_run_bytes = used_pre_rotation - evidence_archive.archive_used_bytes(con)
        con.execute("ROLLBACK TO measure_last_run")
        con.execute("RELEASE measure_last_run")

        con.execute("SAVEPOINT measure_floor")
        con.execute(
            "DELETE FROM scoring_batches WHERE id IN ('mig-aged-rot-batch', 'leg-aged-rot-batch')"
        )
        con.execute(
            "DELETE FROM recommendation_evidence_exposures WHERE run_id IN (?, ?)",
            (mig_aged_rot_run_id, leg_aged_rot_run_id),
        )
        con.execute(
            "DELETE FROM recommendation_run_evidence WHERE run_id IN (?, ?)",
            (mig_aged_rot_run_id, leg_aged_rot_run_id),
        )
        decision_evidence_module._prune_unreferenced_evidence_vectors(con)
        retained_floor = evidence_archive.archive_used_bytes(con)
        con.execute("ROLLBACK TO measure_floor")
        con.execute("RELEASE measure_floor")
        aged_bytes = used_pre_rotation - retained_floor
        assert aged_bytes > last_aged_run_bytes > 2_000

    # 4) Enable rotation and set quota so persisting a fresh non-shelf batch + run crosses the 80%
    #    high watermark and rotates out ALL 4 aged migrated + legacy artifacts down below 65%
    #    (unreferenced batches evict first, then unattributed runs ordered by captured_at, so
    #    leg_aged_rot_run_id is the 4th item evicted).
    with transaction() as con:
        set_evidence_rotation_enabled(True, connection=con)
    desired_low_watermark = retained_floor + (last_aged_run_bytes // 2)
    tight_quota = int(desired_low_watermark / 0.65)
    assert used_pre_rotation > int(tight_quota * 0.80)
    monkeypatch.setattr(decision_evidence_module, "MAX_STORED_EVIDENCE_BYTES", tight_quota)

    with transaction() as con:
        trigger_ranked = _boosted_ranked(
            read_row, vec_read, [cand_trigger], [vec_trigger], {}
        )
        trigger_batch_ev = build_scoring_batch_evidence(
            con,
            captured_at="2026-03-01T00:00:00+00:00",
            read_history=[read_row],
            rated_reads=[read_row],
            candidates=[cand_trigger],
            ranked=trigger_ranked,
            read_vectors=[vec_read],
            candidate_vectors={int(cand_trigger["id"]): vec_trigger},
            backend="local",
            model="hashing-768",
            scoring_batch_size=SCORING_BATCH_SIZE,
        )
        assert persist_scoring_batch(con, batch_id="fresh-trigger-batch", evidence=trigger_batch_ev) == "complete"
        con.execute(
            "UPDATE candidates SET score_batch_id='fresh-trigger-batch' WHERE id=?",
            (int(cand_trigger["id"]),),
        )
    trigger_card = _serving_card(cand_trigger, trigger_ranked[0], "fresh-trigger-batch")
    trigger_run_id = _create_run_from_cards(
        [trigger_card],
        {int(cand_trigger["id"]): vec_trigger},
        "2026-03-01T01:00:00+00:00",
        attributed_cid=int(cand_trigger["id"]),
    )

    with connect() as con:
        # Both migrated and legacy aged unreferenced batches + unattributed runs rotated out!
        assert load_scoring_batch(con, "mig-aged-rot-batch") is None
        assert load_scoring_batch(con, "leg-aged-rot-batch") is None
        assert load_decision_evidence(con, mig_aged_rot_run_id) is None
        assert load_decision_evidence(con, leg_aged_rot_run_id) is None
        assert (
            int(
                con.execute(
                    "SELECT COUNT(*) FROM scoring_batch_shelf_matches WHERE batch_id='mig-aged-rot-batch'"
                ).fetchone()[0]
            )
            == 0
        )
        assert (
            int(
                con.execute(
                    "SELECT COUNT(*) FROM recommendation_run_shelf_matches WHERE run_id=?",
                    (mig_aged_rot_run_id,),
                ).fetchone()[0]
            )
            == 0
        )
        stored_hashes_after_rot = {
            str(r["artifact_hash"])
            for r in con.execute("SELECT artifact_hash FROM recommendation_evidence_vectors").fetchall()
        }
        assert rot_mig_vec_hash not in stored_hashes_after_rot
        assert rot_leg_vec_hash not in stored_hashes_after_rot
        assert evidence_archive.archive_used_bytes(con) == _expected_evidence_budget_bytes(con)

    # 5) Provider-scoped shelf purge: remove ALL StoryGraph shelf items while Goodreads `to-read`
    #    STILL retains Overlap Shelf Novel and Goodreads Exclusive Novel!
    decompressed_payloads: list[bytes] = []
    real_read_zlib = evidence_archive.read_zlib_json_mapping

    def _spy_read_zlib(encoding, payload):
        if payload:
            decompressed_payloads.append(bytes(payload))
        return real_read_zlib(encoding, payload)

    monkeypatch.setattr(decision_evidence_module, "read_zlib_json_mapping", _spy_read_zlib)

    with transaction() as con:
        mig_gr_batch_blob = bytes(
            con.execute("SELECT payload FROM scoring_batches WHERE id='mig-gr-batch'").fetchone()[0]
        )
        mig_gr_run_blob = bytes(
            con.execute(
                "SELECT payload FROM recommendation_run_evidence WHERE run_id=?",
                (mig_gr_run_id,),
            ).fetchone()[0]
        )
        previous_shelf_rows = [
            dict(r)
            for r in con.execute(
                "SELECT shelf, source, title, author, additional_authors, isbn, openlibrary_work_id "
                "FROM goodreads_shelf_items"
            ).fetchall()
        ]
        con.execute("DELETE FROM goodreads_shelf_items WHERE source='storygraph_csv'")
        decompressed_payloads.clear()
        purged_sg = purge_deleted_shelf_evidence(con, previous_shelf_rows)

    assert purged_sg is not None
    assert purged_sg["scoring_batches_removed"] == 3  # mig-sg-batch, mig-both-batch, leg-sg-unindexed-batch
    assert purged_sg["runs_removed"] == 3  # mig_sg_run_id, mig_both_run_id, leg_sg_unindexed_run_id

    # Migrated Goodreads archives were never decompressed during the StoryGraph purge!
    assert mig_gr_batch_blob not in decompressed_payloads
    assert mig_gr_run_blob not in decompressed_payloads

    with connect() as con:
        # Migrated + legacy StoryGraph and combined Goodreads+StoryGraph archives are gone:
        for purged_bid in ("mig-sg-batch", "mig-both-batch", "leg-sg-unindexed-batch"):
            assert load_scoring_batch(con, purged_bid) is None
            assert (
                int(
                    con.execute(
                        "SELECT COUNT(*) FROM scoring_batch_shelf_matches WHERE batch_id=?",
                        (purged_bid,),
                    ).fetchone()[0]
                )
                == 0
            )
        for purged_rid in (mig_sg_run_id, mig_both_run_id, leg_sg_unindexed_run_id):
            assert load_decision_evidence(con, purged_rid) is None
            assert (
                int(
                    con.execute(
                        "SELECT COUNT(*) FROM recommendation_run_shelf_matches WHERE run_id=?",
                        (purged_rid,),
                    ).fetchone()[0]
                )
                == 0
            )
            assert (
                int(
                    con.execute(
                        "SELECT COUNT(*) FROM recommendation_exposure_shelf_matches WHERE run_id=?",
                        (purged_rid,),
                    ).fetchone()[0]
                )
                == 0
            )

        # Unique StoryGraph vectors (both migrated and legacy) were pruned with zero orphans!
        stored_hashes_after_sg_purge = {
            str(r["artifact_hash"])
            for r in con.execute("SELECT artifact_hash FROM recommendation_evidence_vectors").fetchall()
        }
        assert sg_mig_vec_hash not in stored_hashes_after_sg_purge
        assert sg_leg_vec_hash not in stored_hashes_after_sg_purge

        # Budget counter matches exact ground-truth byte sum after rotation + provider-scoped purge!
        expected_after_sg_purge = _expected_evidence_budget_bytes(con)
        assert evidence_archive.archive_used_bytes(con) == expected_after_sg_purge
        assert evidence_budget_summary(con)["used_bytes"] == expected_after_sg_purge

        # 6) Surviving MIGRATED ("mig-gr-batch", mig_gr_run_id) AND LEGACY ("leg-gr-v1-batch",
        #    leg_gr_v1_run_id) Goodreads-only archives (even for Overlap Shelf Novel!) remain intact
        #    and pass full payload/vector checksum verification + zero-drift deterministic replay!
        for surviving_bid in ("mig-gr-batch", "leg-gr-v1-batch", "fresh-trigger-batch"):
            loaded_batch = load_scoring_batch(con, surviving_bid)
            assert loaded_batch is not None
            assert loaded_batch["capture_status"] == "complete"
            batch_ver = verify_scoring_batch_replay(loaded_batch)
            assert batch_ver["matches_archived"] is True
            assert batch_ver["max_score_drift"] == 0.0

        for surviving_rid in (mig_gr_run_id, leg_gr_v1_run_id, trigger_run_id):
            loaded_run = load_decision_evidence(con, surviving_rid)
            assert loaded_run is not None
            assert loaded_run["capture_status"] == "complete"
            run_ver = verify_decision_evidence_replay(loaded_run)
            assert run_ver["matches_archived"] is True
            assert run_ver["max_score_drift"] == 0.0

    # 7) Finally remove the remaining Goodreads `to-read` rows and verify both migrated and legacy
    #    Goodreads archives are purged while the non-shelf trigger run/batch survives and replays cleanly.
    with transaction() as con:
        remaining_gr_rows = [
            dict(r)
            for r in con.execute(
                "SELECT shelf, source, title, author, additional_authors, isbn, openlibrary_work_id "
                "FROM goodreads_shelf_items"
            ).fetchall()
        ]
        con.execute("DELETE FROM goodreads_shelf_items WHERE source='goodreads_csv'")
        purged_gr = purge_deleted_shelf_evidence(con, remaining_gr_rows)

    assert purged_gr is not None
    assert purged_gr["scoring_batches_removed"] == 2  # mig-gr-batch, leg-gr-v1-batch
    assert purged_gr["runs_removed"] == 2  # mig_gr_run_id, leg_gr_v1_run_id

    with connect() as con:
        assert load_scoring_batch(con, "mig-gr-batch") is None
        assert load_scoring_batch(con, "leg-gr-v1-batch") is None
        assert load_decision_evidence(con, mig_gr_run_id) is None
        assert load_decision_evidence(con, leg_gr_v1_run_id) is None

        surviving_trigger_batch = load_scoring_batch(con, "fresh-trigger-batch")
        surviving_trigger_run = load_decision_evidence(con, trigger_run_id)
        assert surviving_trigger_batch is not None
        assert surviving_trigger_run is not None
        assert verify_scoring_batch_replay(surviving_trigger_batch)["matches_archived"] is True
        assert verify_decision_evidence_replay(surviving_trigger_run)["matches_archived"] is True
        assert evidence_archive.archive_used_bytes(con) == _expected_evidence_budget_bytes(con)


def test_identity_cache_single_parse_across_tables_stage_deltas_and_all_fields(
    tmp_path: Path, monkeypatch
) -> None:
    from afterword_engine import identity as identity_module
    from afterword_engine.shelf_evidence_index import (
        ShelfIdentityKeyCache,
        shelf_evidence_match_entries,
        snapshot_identity_cache_key,
    )

    real_parse_fn = identity_module.book_row_exact_and_prefix_match_keys
    parse_calls: list[dict] = []

    def _counting_parse(item):
        parse_calls.append(dict(item))
        return real_parse_fn(item)

    monkeypatch.setattr(
        identity_module, "book_row_exact_and_prefix_match_keys", _counting_parse
    )

    # 1) Verify every title, author, ISBN, audit-version, and work-ID field read by
    #    archive_snapshot_identity_row and _parse_row_identity participates in
    #    snapshot_identity_cache_key and matches uncached shelf_evidence_match_entries.
    base_snap = {
        "id": 900,
        "title": "The Spear Cuts Through Water: A Novel",
        "author": "Simon Jimenez",
        "additional_authors": "",
        "isbn": "",
        "isbn10": "",
        "isbn13": "",
        "quality_isbn10": "0593156781",
        "quality_isbn13": "9780593156780",
        "quality_isbn_verified": 0,
        "isbn_verified": None,
        "quality_status": "accepted",
        "quality_audit_version": "candidate-quality-v5",
        "audit_version": "",
        "openlibrary_work_id": "",
        "quality_openlibrary_work_id": "",
        "publication_work_id": "",
        "quality_provider": "google_books",
        "work_id_provider": "",
        "provider": "",
        "quality_work_id": "",
        "work_id": "",
        "quality_provider_id": "",
        "source_url": "https://example.com/books/spear",
    }
    field_mutations = [
        ("title", {"title": "The Vanished Birds: The Lost Captain"}),
        ("author", {"author": "R.F. Kuang"}),
        ("additional_authors", {"additional_authors": "Ursula K. Le Guin"}),
        ("isbn", {"isbn": "9780143127741"}),
        ("isbn10", {"isbn10": "0143127748"}),
        ("isbn13", {"isbn13": "9780143127741"}),
        ("quality_isbn10", {"quality_isbn_verified": 1, "quality_isbn10": "0316769487"}),
        ("quality_isbn13", {"quality_isbn_verified": 1, "quality_isbn13": "9780316769488"}),
        (
            "quality_isbn_verified",
            {
                "quality_audit_version": "candidate-quality-v6",
                "quality_isbn_verified": 1,
            },
        ),
        (
            "isbn_verified",
            {
                "quality_isbn_verified": None,
                "isbn_verified": 1,
                "quality_audit_version": "candidate-quality-v6",
            },
        ),
        ("quality_status", {"quality_status": "pending"}),
        ("quality_audit_version", {"quality_audit_version": "candidate-quality-v6"}),
        (
            "audit_version",
            {"quality_audit_version": "", "audit_version": "candidate-quality-v6"},
        ),
        ("openlibrary_work_id", {"openlibrary_work_id": "OL11111W"}),
        ("quality_openlibrary_work_id", {"quality_openlibrary_work_id": "OL22222W"}),
        ("publication_work_id", {"publication_work_id": "OL33333W"}),
        (
            "quality_provider",
            {"quality_provider": "apple_books", "quality_provider_id": "id-apple-1"},
        ),
        (
            "work_id_provider",
            {"quality_provider": "", "work_id_provider": "librarything", "work_id": "lt-7"},
        ),
        (
            "provider",
            {"quality_provider": "", "provider": "bookwyrm", "work_id": "bw-9"},
        ),
        ("quality_work_id", {"quality_work_id": "gb-vol-CaseSensitiveAbC"}),
        ("work_id", {"work_id": "gb-work-XyZ"}),
        (
            "quality_provider_id",
            {"quality_provider": "apple_books", "quality_provider_id": "apple-777"},
        ),
        ("source_url", {"source_url": "https://openlibrary.org/works/OL44444W/Spear"}),
    ]
    base_key = snapshot_identity_cache_key(base_snap)
    shared_cache = ShelfIdentityKeyCache(maxsize=128)
    assert shelf_evidence_match_entries(
        base_snap, identity_cache=shared_cache
    ) == shelf_evidence_match_entries(base_snap)
    for field_name, patch in field_mutations:
        mutated = {**base_snap, **patch}
        mutated_key = snapshot_identity_cache_key(mutated)
        if patch == {"quality_audit_version": "candidate-quality-v6"}:
            assert mutated_key != base_key, field_name
        else:
            compare_against = (
                snapshot_identity_cache_key(
                    {
                        **base_snap,
                        "quality_audit_version": "candidate-quality-v6",
                        "quality_isbn_verified": 0,
                    }
                )
                if field_name in {"quality_isbn_verified", "isbn_verified"}
                else snapshot_identity_cache_key(
                    {**base_snap, "quality_audit_version": "", "audit_version": "candidate-quality-v5"}
                )
                if field_name == "audit_version"
                else snapshot_identity_cache_key(
                    {**base_snap, "quality_provider": "apple_books", "quality_provider_id": "other"}
                )
                if field_name == "quality_provider_id"
                else base_key
            )
            assert mutated_key != compare_against, f"Expected cache key change for {field_name}"
        cached_entries = shelf_evidence_match_entries(mutated, identity_cache=shared_cache)
        uncached_entries = shelf_evidence_match_entries(mutated)
        assert cached_entries == uncached_entries, f"Mismatch for {field_name}"

    # Non-OpenLibrary feed URL in CANDIDATE_FIELDS vs omitted source_url in POOL_FIELDS
    # must produce the exact same identity signature.
    pool_equivalent = {k: v for k, v in base_snap.items() if k != "source_url"}
    pool_equivalent["isbn13"] = "978-0-593-13520-4"
    batch_equivalent = {**base_snap, "isbn13": "9780593135204"}
    assert snapshot_identity_cache_key(pool_equivalent) == snapshot_identity_cache_key(
        batch_equivalent
    )

    # 2) Verify bounded LRU eviction and MRU promotion on ShelfIdentityKeyCache.
    parse_calls.clear()
    tiny_cache = ShelfIdentityKeyCache(maxsize=2)
    b1 = {"id": 1, "title": "First Distinct Title", "author": "Author One"}
    b2 = {"id": 2, "title": "Second Distinct Title", "author": "Author Two"}
    b3 = {"id": 3, "title": "Third Distinct Title", "author": "Author Three"}
    shelf_evidence_match_entries(b1, identity_cache=tiny_cache)
    shelf_evidence_match_entries(b2, identity_cache=tiny_cache)
    assert len(parse_calls) == 2
    assert len(tiny_cache) == 2
    # Touch b1 so b2 becomes LRU, then insert b3 to evict b2.
    shelf_evidence_match_entries(b1, identity_cache=tiny_cache)
    assert len(parse_calls) == 2
    shelf_evidence_match_entries(b3, identity_cache=tiny_cache)
    assert len(parse_calls) == 3
    assert len(tiny_cache) == 2
    # b1 is still cached (no reparse), whereas b2 was evicted (reparsed once).
    shelf_evidence_match_entries(b1, identity_cache=tiny_cache)
    assert len(parse_calls) == 3
    shelf_evidence_match_entries(b2, identity_cache=tiny_cache)
    assert len(parse_calls) == 4

    # 3) Verify hydrated compact stage deltas in run_pools_shelf_match_rows_with_status
    #    reuse cached base-pool keys without reparsing unchanged metadata.
    parse_calls.clear()
    stage_delta_pools = {
        "base": [
            {
                "id": 501,
                "title": "Base Delta Reuse: The First Notebook",
                "author": "Clare North",
                "explanation": [GOODREADS_TO_READ_SHELF_EXPLANATION],
            },
            {
                "id": 502,
                "title": "Late Shelf Delta: The Hidden City",
                "author": "N. K. Jemisin",
            },
        ],
        "personalized": [
            {
                "id": 501,
                "score": 91.0,
                "explanation": [COMBINED_TO_READ_SHELF_EXPLANATION],
            },
            {
                "id": 502,
                "score": 89.0,
                "explanation": [GOODREADS_TO_READ_SHELF_EXPLANATION],
            },
        ],
        "final": [
            {
                "id": 501,
                "score": 92.0,
                "explanation": ["On your BookWyrm to-read shelf"],
            },
            {
                "id": 502,
                "score": 90.0,
                "explanation": [COMBINED_TO_READ_SHELF_EXPLANATION],
            },
        ],
    }
    delta_rows, delta_indexed = run_pools_shelf_match_rows_with_status(
        "run-stage-deltas", stage_delta_pools
    )
    assert delta_indexed is True
    assert len(parse_calls) == 2
    assert {r[2] for r in delta_rows} == {"goodreads", "storygraph", "bookwyrm"}

    # 4) Seed a pre-v39 database with 6 distinct books repeated across 5 batches,
    #    5 runs (with compact stage deltas), and 20 exposures, then upgrade via
    #    backfill_shelf_evidence_matches and verify parse count == 6!
    base_migrations = [
        item for item in MIGRATIONS if item[0] < SHELF_EVIDENCE_MATCH_INDEX_MIGRATION_VERSION
    ]
    db_path = tmp_path / "single_parse_backfill.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    monkeypatch.setattr(settings, "backup_dir", "")
    monkeypatch.setattr(db_module, "MIGRATIONS", base_migrations)
    initialize(seed_demo=False)

    distinct_books = [
        {
            "id": 100 + idx,
            "title": f"Repeated Archive Book {idx}: The Long Subtitle",
            "author": f"Archive Writer {idx}",
            "isbn13": "9780593135204" if idx == 0 else "",
            "quality_status": "accepted",
            "quality_isbn_verified": 0,
            "quality_audit_version": "candidate-quality-v6",
            "source_url": f"https://feeds.example.org/item/{idx}",
        }
        for idx in range(6)
    ]
    with transaction() as con:
        for b_idx in range(5):
            bid = f"rep-batch-{b_idx:02d}"
            b_blob, b_sha, b_len = _compress_payload(
                {
                    "schema_version": 2,
                    "input_selection": {
                        "to_read_candidate_ids": [b["id"] for b in distinct_books],
                        "to_read_candidate_sources": {
                            str(b["id"]): ["goodreads_csv", "storygraph_csv"]
                            for b in distinct_books
                        },
                    },
                    "candidate_inputs": distinct_books,
                    "candidate_outputs": [
                        {
                            "candidate_id": b["id"],
                            "on_goodreads_to_read": True,
                            "explanation": [COMBINED_TO_READ_SHELF_EXPLANATION],
                        }
                        for b in distinct_books
                    ],
                }
            )
            con.execute(
                "INSERT INTO scoring_batches(id, schema_version, capture_status, captured_at, "
                "payload_encoding, payload, payload_sha256, payload_bytes) "
                "VALUES(?, 2, 'complete', '2026-11-01T00:00:00Z', 'zlib-json', ?, ?, ?)",
                (bid, b_blob, b_sha, b_len),
            )

        for r_idx in range(5):
            rid = f"rep-run-{r_idx:02d}"
            con.execute(
                "INSERT INTO recommendation_runs(id, policy, policy_version, candidate_count) "
                "VALUES(?, 'p', 'v1', ?)",
                (rid, len(distinct_books)),
            )
            pool_base = [
                {
                    k: v
                    for k, v in b.items()
                    if k != "source_url"
                }
                | {"explanation": [GOODREADS_TO_READ_SHELF_EXPLANATION]}
                for b in distinct_books
            ]
            r_blob, r_sha, r_len = _compress_payload(
                {
                    "schema_version": 2,
                    "pools": {
                        "base": pool_base,
                        "personalized": [
                            {"id": b["id"], "score": 88.0 + r_idx}
                            for b in distinct_books
                        ],
                        "final": [
                            {
                                "id": b["id"],
                                "score": 90.0 + r_idx,
                                "explanation": [COMBINED_TO_READ_SHELF_EXPLANATION],
                            }
                            for b in distinct_books
                        ],
                    },
                }
            )
            con.execute(
                "INSERT INTO recommendation_run_evidence(run_id, schema_version, capture_status, "
                "captured_at, payload_encoding, payload, payload_sha256, payload_bytes) "
                "VALUES(?, 2, 'complete', '2026-11-01T00:00:00Z', 'zlib-json', ?, ?, ?)",
                (rid, r_blob, r_sha, r_len),
            )
            for b in distinct_books[:4]:
                exp_snap = {
                    k: v for k, v in b.items() if k != "source_url"
                } | {
                    "score": 90.0,
                    "explanation": [STORYGRAPH_TO_READ_SHELF_EXPLANATION],
                }
                con.execute(
                    "INSERT INTO recommendation_evidence_exposures("
                    "run_id, candidate_id, identity_hash, rank, score, propensity, "
                    "presented_at, candidate_snapshot_json, snapshot_status"
                    ") VALUES(?, ?, ?, 1, 90.0, 1.0, '2026-11-01T00:00:00Z', ?, 'complete')",
                    (rid, b["id"], f"h-{b['id']}", json.dumps(exp_snap)),
                )

    parse_calls.clear()
    with transaction() as con:
        backfill_shelf_evidence_matches(
            con,
            archive_page_size=2,
            exposure_page_size=3,
            flush_match_rows=10,
            flush_parent_rows=2,
        )
    assert len(parse_calls) == len(distinct_books)


def test_seeded_v38_upgrade_and_staged_restore_match_uncached_backfill(
    tmp_path: Path, monkeypatch
) -> None:
    import shutil
    from afterword_engine import backups

    base_migrations = [
        item for item in MIGRATIONS if item[0] < SHELF_EVIDENCE_MATCH_INDEX_MIGRATION_VERSION
    ]
    full_migrations = list(MIGRATIONS)

    seed_db = tmp_path / "seed_v38.db"
    monkeypatch.setattr(settings, "db", str(seed_db))
    monkeypatch.setattr(settings, "backup_dir", "")
    monkeypatch.setattr(db_module, "MIGRATIONS", base_migrations)
    initialize(seed_demo=False)

    books = [
        {
            "id": 700 + i,
            "title": f"Seeded Novel {i}: An Autumn Chronicle",
            "author": f"Writer {i % 3}",
            "isbn13": "9780593135204" if i == 0 else "",
            "quality_openlibrary_work_id": f"OL900{i}W" if i % 2 == 0 else "",
            "quality_status": "accepted",
            "quality_isbn_verified": 1 if i == 0 else 0,
            "quality_audit_version": "candidate-quality-v6",
            "source_url": f"https://catalog.example/items/{i}",
        }
        for i in range(8)
    ]

    with transaction() as con:
        # Interleave corrupt, incomplete, unkeyed, and valid batches across keyset order.
        con.execute(
            "INSERT INTO scoring_batches(id, schema_version, capture_status, captured_at, "
            "payload_encoding, payload, payload_sha256, payload_bytes) "
            "VALUES('batch-00-corrupt', 2, 'complete', '2026-11-01T00:00:00Z', 'zlib-json', ?, 'bad', 5)",
            (b"bad!!",),
        )
        con.execute(
            "INSERT INTO scoring_batches(id, schema_version, capture_status, reason, captured_at) "
            "VALUES('batch-01-incomplete', 2, 'incomplete', 'quota', '2026-11-01T00:00:00Z')"
        )
        unkeyed_blob, unkeyed_sha, unkeyed_len = _compress_payload(
            {"candidate_outputs": [{"shelf_boost": 6.0}]}
        )
        con.execute(
            "INSERT INTO scoring_batches(id, schema_version, capture_status, captured_at, "
            "payload_encoding, payload, payload_sha256, payload_bytes) "
            "VALUES('batch-02-unkeyed', 1, 'complete', '2026-11-01T00:00:00Z', 'zlib-json', ?, ?, ?)",
            (unkeyed_blob, unkeyed_sha, unkeyed_len),
        )
        for idx in range(6):
            subset = books[idx % 4 : (idx % 4) + 4]
            blob, sha, raw_len = _compress_payload(
                {
                    "schema_version": 2,
                    "input_selection": {
                        "to_read_candidate_ids": [b["id"] for b in subset],
                        "to_read_candidate_sources": {
                            str(b["id"]): (
                                ["goodreads_csv"]
                                if b["id"] % 2 == 0
                                else ["storygraph_csv", "bookwyrm_csv"]
                            )
                            for b in subset
                        },
                    },
                    "candidate_inputs": subset,
                    "candidate_outputs": [
                        {
                            "candidate_id": b["id"],
                            "on_goodreads_to_read": True,
                            "explanation": [
                                GOODREADS_TO_READ_SHELF_EXPLANATION
                                if b["id"] % 2 == 0
                                else STORYGRAPH_TO_READ_SHELF_EXPLANATION
                            ],
                        }
                        for b in subset
                    ],
                }
            )
            con.execute(
                "INSERT INTO scoring_batches(id, schema_version, capture_status, captured_at, "
                "payload_encoding, payload, payload_sha256, payload_bytes) "
                "VALUES(?, 2, 'complete', '2026-11-01T00:00:00Z', 'zlib-json', ?, ?, ?)",
                (f"batch-1{idx}-valid", blob, sha, raw_len),
            )

        for idx in range(7):
            rid = f"run-{idx:02d}"
            con.execute(
                "INSERT INTO recommendation_runs(id, policy, policy_version, candidate_count) "
                "VALUES(?, 'p', 'v1', 4)",
                (rid,),
            )
            if idx == 0:
                con.execute(
                    "INSERT INTO recommendation_run_evidence(run_id, schema_version, capture_status, "
                    "captured_at, payload_encoding, payload, payload_sha256, payload_bytes) "
                    "VALUES(?, 2, 'complete', '2026-11-01T00:00:00Z', 'zlib-json', ?, 'bad', 6)",
                    (rid, b"corrupt"),
                )
                con.execute(
                    "INSERT INTO recommendation_evidence_exposures("
                    "run_id, candidate_id, identity_hash, rank, score, propensity, "
                    "presented_at, candidate_snapshot_json, snapshot_status"
                    ") VALUES(?, 999, 'bad', 1, 80.0, 1.0, '2026-11-01T00:00:00Z', '{bad', 'complete')",
                    (rid,),
                )
                continue
            if idx == 1:
                con.execute(
                    "INSERT INTO recommendation_run_evidence(run_id, schema_version, capture_status, "
                    "reason, captured_at) VALUES(?, 2, 'incomplete', 'limit', '2026-11-01T00:00:00Z')",
                    (rid,),
                )
                continue
            subset = books[(idx % 3) : (idx % 3) + 4]
            rblob, rsha, rlen = _compress_payload(
                {
                    "schema_version": 2,
                    "pools": {
                        "base": [
                            {k: v for k, v in b.items() if k != "source_url"}
                            | {"explanation": [GOODREADS_TO_READ_SHELF_EXPLANATION]}
                            for b in subset
                        ],
                        "personalized": [
                            {"id": b["id"], "score": 87.5} for b in subset
                        ],
                        "final": [
                            {
                                "id": b["id"],
                                "score": 91.0,
                                "explanation": [COMBINED_TO_READ_SHELF_EXPLANATION],
                            }
                            for b in subset
                        ],
                    },
                }
            )
            con.execute(
                "INSERT INTO recommendation_run_evidence(run_id, schema_version, capture_status, "
                "captured_at, payload_encoding, payload, payload_sha256, payload_bytes) "
                "VALUES(?, 2, 'complete', '2026-11-01T00:00:00Z', 'zlib-json', ?, ?, ?)",
                (rid, rblob, rsha, rlen),
            )
            for rank_idx, b in enumerate(subset, 1):
                esnap = {k: v for k, v in b.items() if k != "source_url"} | {
                    "score": 91.0,
                    "explanation": [COMBINED_TO_READ_SHELF_EXPLANATION],
                }
                con.execute(
                    "INSERT INTO recommendation_evidence_exposures("
                    "run_id, candidate_id, identity_hash, rank, score, propensity, "
                    "presented_at, candidate_snapshot_json, snapshot_status"
                    ") VALUES(?, ?, ?, ?, 91.0, 1.0, '2026-11-01T00:00:00Z', ?, 'complete')",
                    (rid, b["id"], f"h-{b['id']}", rank_idx, json.dumps(esnap)),
                )

    with connect() as con:
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")

    init_db = tmp_path / "upgraded_init.db"
    uncached_db = tmp_path / "upgraded_uncached.db"
    backup_src = tmp_path / "backup_v38_source.db"
    stage_dir = tmp_path / "stage_dir"
    stage_dir.mkdir()
    shutil.copy2(seed_db, init_db)
    shutil.copy2(seed_db, uncached_db)
    shutil.copy2(seed_db, backup_src)

    # Path A: Upgrade via initialize() with full MIGRATIONS (Migration 39).
    monkeypatch.setattr(db_module, "MIGRATIONS", full_migrations)
    monkeypatch.setattr(backups, "MIGRATIONS", full_migrations)
    monkeypatch.setattr(settings, "db", str(init_db))
    initialize(seed_demo=False)

    # Path B: Upgrade via uncached backfill + tight byte/row/page limits for cross-check.
    monkeypatch.setattr(settings, "db", str(uncached_db))
    with transaction() as con:
        backfill_shelf_evidence_matches(
            con,
            identity_cache_size=0,
            archive_page_size=1000,
            exposure_page_size=1000,
            flush_match_rows=100_000,
            flush_parent_rows=100_000,
            flush_match_bytes=50_000_000,
        )

    # Path C: Upgrade via backups._stage_restored_database synchronous restore path.
    staged_db, _ = backups._stage_restored_database(
        backup_src, stage_dir, minimum_epoch=0, migrate=True
    )

    def _snapshot_index_state(path: Path) -> dict:
        with sqlite3.connect(path) as c:
            return {
                "batch_matches": c.execute(
                    "SELECT key_kind, match_key, shelf_provider, batch_id, candidate_id "
                    "FROM scoring_batch_shelf_matches "
                    "ORDER BY key_kind, match_key, shelf_provider, batch_id, candidate_id"
                ).fetchall(),
                "run_matches": c.execute(
                    "SELECT key_kind, match_key, shelf_provider, run_id "
                    "FROM recommendation_run_shelf_matches "
                    "ORDER BY key_kind, match_key, shelf_provider, run_id"
                ).fetchall(),
                "exp_matches": c.execute(
                    "SELECT key_kind, match_key, shelf_provider, run_id, candidate_id "
                    "FROM recommendation_exposure_shelf_matches "
                    "ORDER BY key_kind, match_key, shelf_provider, run_id, candidate_id"
                ).fetchall(),
                "batch_flags": c.execute(
                    "SELECT id, shelf_evidence_indexed FROM scoring_batches ORDER BY id"
                ).fetchall(),
                "run_flags": c.execute(
                    "SELECT run_id, shelf_evidence_indexed FROM recommendation_run_evidence ORDER BY run_id"
                ).fetchall(),
                "exp_flags": c.execute(
                    "SELECT run_id, candidate_id, shelf_evidence_indexed "
                    "FROM recommendation_evidence_exposures ORDER BY run_id, candidate_id"
                ).fetchall(),
            }

    state_init = _snapshot_index_state(init_db)
    state_uncached = _snapshot_index_state(uncached_db)
    state_staged = _snapshot_index_state(staged_db)
    assert state_init == state_uncached
    assert state_staged == state_uncached
    assert dict(state_init["batch_flags"])["batch-00-corrupt"] == 0
    assert dict(state_init["batch_flags"])["batch-02-unkeyed"] == 0
    assert dict(state_init["batch_flags"])["batch-01-incomplete"] == 1
    assert dict(state_init["batch_flags"])["batch-10-valid"] == 1
    assert dict(state_init["run_flags"])["run-00"] == 0
    assert dict(state_init["run_flags"])["run-01"] == 1
    assert dict(state_init["run_flags"])["run-02"] == 1


def test_streaming_backfill_peak_tracemalloc_stays_bounded_across_archive_scale(
    tmp_path: Path, monkeypatch
) -> None:
    import gc
    import tracemalloc

    base_migrations = [
        item for item in MIGRATIONS if item[0] < SHELF_EVIDENCE_MATCH_INDEX_MIGRATION_VERSION
    ]
    monkeypatch.setattr(settings, "backup_dir", "")
    monkeypatch.setattr(db_module, "MIGRATIONS", base_migrations)

    def _seed_and_measure_peak_bytes(label: str, scale: int) -> int:
        db_path = tmp_path / f"{label}.db"
        monkeypatch.setattr(settings, "db", str(db_path))
        initialize(seed_demo=False)

        catalog = [
            {
                "id": 1000 + i,
                "title": f"Memory Bounded Catalog Title {i}: A Collected Chronicle",
                "author": f"Author {i % 25}",
                "isbn13": "9780593135204" if i % 10 == 0 else "",
                "quality_openlibrary_work_id": f"OL77{i:04d}W",
                "quality_status": "accepted",
                "quality_isbn_verified": 1 if i % 10 == 0 else 0,
                "quality_audit_version": "candidate-quality-v6",
                "description": f"Detailed synopsis block {i} " + ("word " * 40),
            }
            for i in range(60)
        ]

        with transaction() as con:
            for idx in range(scale):
                bid = f"scale-batch-{idx:04d}"
                b_blob, b_sha, b_len = _compress_payload(
                    {
                        "schema_version": 2,
                        "input_selection": {
                            "to_read_candidate_ids": [b["id"] for b in catalog],
                            "to_read_candidate_sources": {
                                str(b["id"]): ["goodreads_csv", "storygraph_csv"]
                                for b in catalog
                            },
                        },
                        "candidate_inputs": catalog,
                        "candidate_outputs": [
                            {
                                "candidate_id": b["id"],
                                "on_goodreads_to_read": True,
                                "explanation": [COMBINED_TO_READ_SHELF_EXPLANATION],
                            }
                            for b in catalog
                        ],
                    }
                )
                con.execute(
                    "INSERT INTO scoring_batches(id, schema_version, capture_status, captured_at, "
                    "payload_encoding, payload, payload_sha256, payload_bytes) "
                    "VALUES(?, 2, 'complete', '2026-11-01T00:00:00Z', 'zlib-json', ?, ?, ?)",
                    (bid, b_blob, b_sha, b_len),
                )
                rid = f"scale-run-{idx:04d}"
                con.execute(
                    "INSERT INTO recommendation_runs(id, policy, policy_version, candidate_count) "
                    "VALUES(?, 'p', 'v1', ?)",
                    (rid, len(catalog)),
                )
                r_blob, r_sha, r_len = _compress_payload(
                    {
                        "schema_version": 2,
                        "pools": {
                            "base": [
                                {
                                    **b,
                                    "explanation": [GOODREADS_TO_READ_SHELF_EXPLANATION],
                                }
                                for b in catalog
                            ],
                            "personalized": [
                                {"id": b["id"], "score": 85.0} for b in catalog
                            ],
                            "final": [
                                {
                                    "id": b["id"],
                                    "score": 90.0,
                                    "explanation": [COMBINED_TO_READ_SHELF_EXPLANATION],
                                }
                                for b in catalog
                            ],
                        },
                    }
                )
                con.execute(
                    "INSERT INTO recommendation_run_evidence(run_id, schema_version, capture_status, "
                    "captured_at, payload_encoding, payload, payload_sha256, payload_bytes) "
                    "VALUES(?, 2, 'complete', '2026-11-01T00:00:00Z', 'zlib-json', ?, ?, ?)",
                    (rid, r_blob, r_sha, r_len),
                )
                for b in catalog[:12]:
                    con.execute(
                        "INSERT INTO recommendation_evidence_exposures("
                        "run_id, candidate_id, identity_hash, rank, score, propensity, "
                        "presented_at, candidate_snapshot_json, snapshot_status"
                        ") VALUES(?, ?, ?, 1, 90.0, 1.0, '2026-11-01T00:00:00Z', ?, 'complete')",
                        (
                            rid,
                            b["id"],
                            f"h-{b['id']}",
                            json.dumps(
                                {
                                    "id": b["id"],
                                    "title": b["title"],
                                    "author": b["author"],
                                    "explanation": [STORYGRAPH_TO_READ_SHELF_EXPLANATION],
                                }
                            ),
                        ),
                    )

        with connect() as con:
            gc.collect()
            tracemalloc.start()
            try:
                con.execute("BEGIN IMMEDIATE")
                backfill_shelf_evidence_matches(
                    con,
                    archive_page_size=4,
                    exposure_page_size=32,
                    flush_match_rows=512,
                    flush_parent_rows=16,
                    flush_match_bytes=128 * 1024,
                    identity_cache_size=64,
                )
                con.commit()
                _current, peak = tracemalloc.get_traced_memory()
            finally:
                tracemalloc.stop()
            unindexed_batches = int(
                con.execute(
                    "SELECT COUNT(*) FROM scoring_batches WHERE shelf_evidence_indexed = 0"
                ).fetchone()[0]
            )
            unindexed_runs = int(
                con.execute(
                    "SELECT COUNT(*) FROM recommendation_run_evidence WHERE shelf_evidence_indexed = 0"
                ).fetchone()[0]
            )
            unindexed_exps = int(
                con.execute(
                    "SELECT COUNT(*) FROM recommendation_evidence_exposures WHERE shelf_evidence_indexed = 0"
                ).fetchone()[0]
            )
            assert (unindexed_batches, unindexed_runs, unindexed_exps) == (0, 0, 0)
        return peak

    small_peak = _seed_and_measure_peak_bytes("small_scale", scale=8)
    large_peak = _seed_and_measure_peak_bytes("large_scale", scale=64)
    # 8x archive volume (thousands more parent rows and hundreds of thousands of match rows)
    # must stay within a flat bounded ceiling instead of scaling 8x with total archive size.
    assert large_peak < 8 * 1024 * 1024
    assert large_peak < max(small_peak * 2.0, small_peak + 1_500_000)


def test_backfill_finally_preserves_primary_operational_error_on_page_exhaustion(
    tmp_path: Path, monkeypatch
) -> None:
    import pytest

    base_migrations = [
        item for item in MIGRATIONS if item[0] < SHELF_EVIDENCE_MATCH_INDEX_MIGRATION_VERSION
    ]
    db_path = tmp_path / "max_page_exhaustion.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    monkeypatch.setattr(settings, "backup_dir", "")
    monkeypatch.setattr(db_module, "MIGRATIONS", base_migrations)
    initialize(seed_demo=False)

    books = [
        {
            "id": 2000 + idx,
            "title": f"Disk Full Candidate {idx}: A Long Subtitle Edition",
            "author": f"Disk Full Author {idx}",
            "isbn13": "9780593135204" if idx == 0 else "",
            "quality_openlibrary_work_id": f"OL88{idx:04d}W",
        }
        for idx in range(80)
    ]
    with transaction() as con:
        for b_idx in range(6):
            blob, sha, raw_len = _compress_payload(
                {
                    "schema_version": 2,
                    "input_selection": {
                        "to_read_candidate_ids": [b["id"] for b in books],
                        "to_read_candidate_sources": {
                            str(b["id"]): ["goodreads_csv", "storygraph_csv"]
                            for b in books
                        },
                    },
                    "candidate_inputs": books,
                }
            )
            con.execute(
                "INSERT INTO scoring_batches(id, schema_version, capture_status, captured_at, "
                "payload_encoding, payload, payload_sha256, payload_bytes) "
                "VALUES(?, 2, 'complete', '2026-11-01T00:00:00Z', 'zlib-json', ?, ?, ?)",
                (f"full-batch-{b_idx}", blob, sha, raw_len),
            )

    with connect() as con:
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")

    # 1) Real SQLite PRAGMA max_page_count exhaustion during backfill writes:
    #    allow enough pages for table DDL, then exhaust pages while inserting match rows
    #    so CREATE TRIGGER in `finally` also hits disk-full OperationalError.
    with connect() as con:
        current_pages = int(con.execute("PRAGMA page_count").fetchone()[0])
        con.execute(f"PRAGMA max_page_count = {current_pages + 12}")
        con.execute("BEGIN IMMEDIATE")
        with pytest.raises(sqlite3.OperationalError) as exc_info:
            backfill_shelf_evidence_matches(con, flush_match_rows=64)
        con.rollback()
        con.execute("PRAGMA max_page_count = 1073741823")

    assert "full" in str(exc_info.value).lower()
    # Primary write error must surface directly without an unhandled secondary
    # exception from `finally` trigger DDL replacing it.
    assert exc_info.value.__context__ is None

    # Original parent immutability trigger remains active after rollback.
    with connect() as con:
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            con.execute("UPDATE scoring_batches SET reason='mutated' WHERE id='full-batch-0'")

    # 2) Also verify proxy connection where BOTH data write AND finally CREATE TRIGGER
    #    raise distinct sqlite3.OperationalError messages: primary write error wins,
    #    whereas when no primary error occurs, trigger DDL errors still propagate.
    class _TriggerFailingConnectionProxy:
        def __init__(self, inner: sqlite3.Connection, *, fail_write: bool) -> None:
            self._inner = inner
            self._fail_write = fail_write

        @property
        def row_factory(self):
            return self._inner.row_factory

        @row_factory.setter
        def row_factory(self, value) -> None:
            self._inner.row_factory = value

        def execute(self, sql: str, *args):
            if "CREATE TRIGGER IF NOT EXISTS scoring_batches_immutable" in sql:
                raise sqlite3.OperationalError("secondary trigger DDL failure")
            return self._inner.execute(sql, *args)

        def executemany(self, sql: str, *args):
            if self._fail_write and "INSERT OR IGNORE INTO scoring_batch_shelf_matches" in sql:
                raise sqlite3.OperationalError("primary batch match write failure")
            return self._inner.executemany(sql, *args)

    with connect() as con:
        con.execute("BEGIN IMMEDIATE")
        proxy_both_fail = _TriggerFailingConnectionProxy(con, fail_write=True)
        with pytest.raises(
            sqlite3.OperationalError, match="primary batch match write failure"
        ) as proxy_exc:
            backfill_shelf_evidence_matches(proxy_both_fail, flush_match_rows=16)
        assert proxy_exc.value.__context__ is None
        con.rollback()

        # When backfill succeeds without a primary error, trigger restoration errors are NOT swallowed.
        con.execute("BEGIN IMMEDIATE")
        proxy_trigger_only = _TriggerFailingConnectionProxy(con, fail_write=False)
        with pytest.raises(
            sqlite3.OperationalError, match="secondary trigger DDL failure"
        ):
            backfill_shelf_evidence_matches(proxy_trigger_only, flush_match_rows=16)
        con.rollback()


def test_query_run_shelf_matches_table_rejects_unsupported_table_names() -> None:
    import pytest

    class _NoExecuteConnection:
        def execute(self, *args, **kwargs):
            raise AssertionError("SQL should not execute for unsupported table names")

    conn = _NoExecuteConnection()
    for bad_table in (
        "",
        "scoring_batches",
        "scoring_batch_shelf_matches",
        "scoring_batch",
        "exposure",
        "recommendation_run_shelf_matches; DROP TABLE scoring_batches",
    ):
        with pytest.raises(ValueError, match="Unsupported run shelf match table"):
            query_run_shelf_matches_table(
                conn,
                bad_table,
                key_kind="exact",
                encoded_keys=["k1"],
                providers=[],
            )


def test_shelf_match_queries_return_empty_without_executing_sql_for_empty_providers() -> None:
    class _NoExecuteConnection:
        def execute(self, *args, **kwargs):
            raise AssertionError("SQL should not execute when providers is empty")

    conn = _NoExecuteConnection()
    for empty_providers in ([], ()):
        assert query_scoring_batch_shelf_matches(
            conn,
            key_kind="exact",
            encoded_keys=["k1", "k2"],
            providers=empty_providers,
        ) == (set(), set())
        assert (
            query_run_shelf_matches_table(
                conn,
                "recommendation_run_shelf_matches",
                key_kind="exact",
                encoded_keys=["k1", "k2"],
                providers=empty_providers,
            )
            == set()
        )
        assert (
            query_run_shelf_matches_table(
                conn,
                "recommendation_exposure_shelf_matches",
                key_kind="exact",
                encoded_keys=["k1", "k2"],
                providers=empty_providers,
            )
            == set()
        )
        assert query_exposure_shelf_matches(
            conn,
            key_kind="exact",
            encoded_keys=["k1", "k2"],
            providers=empty_providers,
        ) == (set(), set(), set())

