from __future__ import annotations

import asyncio
import inspect
import logging
import re
import shutil
import sqlite3
import threading
from collections import namedtuple
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from auth_helpers import authenticated_headers
import afterword_engine.backups as backups
import afterword_engine.decision_evidence as decision_evidence_module
import afterword_engine.ingestion as ingestion_module
import afterword_engine.main as main_module
from afterword_engine.config import Settings, settings
from afterword_engine.database import (
    MIGRATIONS,
    OUTCOME_EVIDENCE_INDEX_MIGRATION_VERSION,
    SHELF_EVIDENCE_MATCH_INDEX_MIGRATION_VERSION,
    ProfileDeletedError,
    connect,
    database_lock,
    initialize,
    transaction,
)
from afterword_engine.decision_evidence import (
    build_decision_evidence,
    is_evidence_rotation_enabled,
    is_storage_retention_enabled,
    load_decision_evidence,
    rotate_recommendation_evidence_if_needed,
)
from afterword_engine.embeddings import (
    content_hash,
    resolve_embedding_target,
    vector_blob,
)
from afterword_engine.evaluation import build_report, load_rows
from afterword_engine.impression_fatigue import load_unacted_visible_impression_counts
from afterword_engine.learning import (
    create_recommendation_run,
    record_events,
)
from afterword_engine.main import app
from afterword_engine.maintenance import (
    ASSOCIATION_CACHE_EXPIRED_GRACE_DAYS,
    ASSOCIATION_REQUESTS_RETENTION_DAYS,
    ASSOCIATION_RUNS_RETENTION_DAYS,
    DELIVERIES_KEEP_PER_CHANNEL,
    DELIVERIES_RETENTION_DAYS,
    TELEMETRY_RETENTION_DAYS,
    TERMINAL_JOBS_RETENTION_DAYS,
    run_storage_maintenance,
)
from afterword_engine.scoring import document, score_all
from afterword_engine.scoring_evidence import load_scoring_batch


class _DeterministicEmbedder:
    name = "local"
    model = settings.embedding_model

    async def embed(self, texts: list[str]) -> np.ndarray:
        vectors = []
        for index, text in enumerate(texts, start=1):
            seed = sum(ord(ch) for ch in text) % 97 + index
            vec = np.asarray(
                [float(seed), float((seed % 13) + 1), float((seed % 7) + 2), 1.0],
                dtype=np.float32,
            )
            vec /= np.linalg.norm(vec)
            vectors.append(vec)
        return np.vstack(vectors) if vectors else np.zeros((0, 4), dtype=np.float32)


@pytest.fixture()
def database(tmp_path: Path, monkeypatch):
    db_path = tmp_path / "retention.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    monkeypatch.setattr(settings, "backup_dir", str(tmp_path / "afterword-backups"))
    monkeypatch.setattr(settings, "backup_interval_hours", 24)
    monkeypatch.setattr(settings, "backup_retention_count", 7)
    initialize(seed_demo=False)
    return tmp_path


def _seed_source_and_candidates(con) -> tuple[int, list[int]]:
    cur = con.execute(
        "INSERT INTO sources(name, url, kind, enabled, weight) VALUES(?, ?, 'rss', 1, 1.0)",
        ("Retention Feed", "https://example.test/feed.xml"),
    )
    source_id = int(cur.lastrowid)
    statuses = ["recommended", "saved", "rejected", "maybe_later"]
    candidate_ids: list[int] = []
    for idx, status in enumerate(statuses, start=1):
        c_cur = con.execute(
            """
            INSERT INTO candidates(
                source_id, normalized_key, title, author, description, genres,
                score, explanation, status
            ) VALUES (?, ?, ?, ?, ?, '["Fiction"]', ?, '["Strong match"]', ?)
            """,
            (
                source_id,
                f"book-{idx}::author-{idx}",
                f"Retention Book {idx}",
                f"Author {idx}",
                f"Detailed synopsis for book {idx}. " * 8,
                90.0 - idx,
                status,
            ),
        )
        cid = int(c_cur.lastrowid)
        con.execute(
            """
            INSERT INTO candidate_quality(
                candidate_id, quality_status, quality_score, audit_version
            ) VALUES (?, 'accepted', 0.92, 'test-v1')
            ON CONFLICT(candidate_id) DO UPDATE SET
                quality_status='accepted',
                quality_score=0.92,
                audit_version='test-v1'
            """,
            (cid,),
        )
        candidate_ids.append(cid)
    return source_id, candidate_ids


def _build_complete_run(rec_id: int, idx: int) -> str:
    with connect() as con:
        cand = dict(
            con.execute(
                """
                SELECT c.*, s.name AS source_name, s.weight AS source_weight,
                       q.quality_status, q.quality_score,
                       q.work_id AS quality_work_id,
                       q.provider AS quality_provider,
                       q.isbn13 AS quality_isbn13, q.isbn10 AS quality_isbn10,
                       0.92 AS catalog_confidence
                FROM candidates c
                JOIN sources s ON s.id = c.source_id
                JOIN candidate_quality q ON q.candidate_id = c.id
                WHERE c.id = ?
                """,
                (rec_id,),
            ).fetchone()
        )
        cand["description"] = f"Run {idx} unique snapshot padding " + ("x" * 1200)
        vec = np.asarray([0.2 * idx, 0.3, 0.4, 0.5], dtype=np.float32)
        ev = build_decision_evidence(
            con,
            base_pool=[cand],
            personalized_pool=[cand],
            final_pool=[cand],
            interaction_events=[],
            cached_vectors={int(cand["id"]): vec},
            ranking_metadata={"mode": "test", "applied": False},
            discovery_slate_metadata={"applied": False},
            request_context={"status": "recommended", "limit": 20, "offset": 0},
        )
        ev["captured_at"] = (
            datetime(2026, 10, 1, tzinfo=UTC) + timedelta(minutes=idx)
        ).isoformat()
    return create_recommendation_run(
        [cand], decision_evidence=ev, status="recommended", limit=20
    )


def test_non_ranking_recommendation_statuses_skip_run_creation_and_preserve_attribution(
    database, monkeypatch
):
    assert (
        '"base_ranker_fallback" if can_personalize else "non_ranking_request"'
        in inspect.getsource(main_module._complete_tracked_recommendations)
    )
    monkeypatch.setattr(main_module, "enqueue_job", lambda *_a, **_kw: "job-noop")
    with transaction() as con:
        _source_id, candidate_ids = _seed_source_and_candidates(con)
        rec_id = candidate_ids[0]
        con.execute(
            "INSERT INTO feedback(candidate_id, action) VALUES(?, 'reject')",
            (candidate_ids[2],),
        )

    with TestClient(app, headers=authenticated_headers()) as client:
        for non_ranking_status in ("decisions", "rejected", "maybe_later", "saved"):
            resp = client.get(f"/api/recommendations?status={non_ranking_status}")
            assert resp.status_code == 200
            body = resp.json()
            assert len(body) >= 1
            assert all(item["recommendation_run_id"] == "" for item in body)
            assert "X-Bookward-Recommendation-Run" not in resp.headers

        with connect() as con:
            assert con.execute("SELECT COUNT(*) FROM recommendation_runs").fetchone()[0] == 0
            assert con.execute("SELECT COUNT(*) FROM recommendation_impressions").fetchone()[0] == 0
            assert con.execute("SELECT COUNT(*) FROM recommendation_run_evidence").fetchone()[0] == 0

        ranked_resp = client.get("/api/recommendations?status=recommended")
        assert ranked_resp.status_code == 200
        discover_run_id = ranked_resp.headers.get("X-Bookward-Recommendation-Run")
        assert discover_run_id
        assert all(item["recommendation_run_id"] == discover_run_id for item in ranked_resp.json())

        # Save from Discover with run_id, then browse non-ranking Shortlist/Decisions,
        # restore without run_id, and mark read without run_id: attribution must stay
        # anchored to the ranked Discover run without synthetic non-ranking impressions.
        save_resp = client.post(
            f"/api/recommendations/{rec_id}/feedback",
            json={"action": "save", "run_id": discover_run_id},
        )
        assert save_resp.status_code == 200

        saved_browse = client.get("/api/recommendations?status=saved")
        assert saved_browse.status_code == 200
        assert "X-Bookward-Recommendation-Run" not in saved_browse.headers
        saved_by_id = {item["id"]: item for item in saved_browse.json()}
        assert saved_by_id[rec_id]["recommendation_run_id"] == discover_run_id
        assert all(
            item["recommendation_run_id"] == ""
            for cid, item in saved_by_id.items()
            if cid != rec_id
        )

        decisions_browse = client.get("/api/recommendations?status=decisions")
        assert decisions_browse.status_code == 200
        assert "X-Bookward-Recommendation-Run" not in decisions_browse.headers
        assert all(item["recommendation_run_id"] == "" for item in decisions_browse.json())

        restore_resp = client.post(
            f"/api/recommendations/{rec_id}/feedback",
            json={"action": "restore"},
        )
        assert restore_resp.status_code == 200

        read_resp = client.post(
            f"/api/recommendations/{rec_id}/read",
            json={"rating": 5},
        )
        assert read_resp.status_code == 200

        with connect() as con:
            assert con.execute("SELECT COUNT(*) FROM recommendation_runs").fetchone()[0] == 1
            outcomes = con.execute(
                """
                SELECT i.run_id, o.label, o.label_kind
                FROM recommendation_outcomes o
                JOIN recommendation_impressions i ON i.id = o.impression_id
                WHERE i.candidate_id = ?
                ORDER BY o.id ASC
                """,
                (rec_id,),
            ).fetchall()
            # Restoring the saved book retracts its explicit save label; the later
            # read rating is the only outcome left, still anchored to the Discover run.
            assert [(r["run_id"], float(r["label"]), r["label_kind"]) for r in outcomes] == [
                (discover_run_id, 1.0, "rating_positive"),
            ]


def test_impression_fatigue_query_uses_partial_visible_index(database):
    now = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)
    with transaction() as con:
        _source_id, candidate_ids = _seed_source_and_candidates(con)
        rec_id = candidate_ids[0]
        con.execute(
            "INSERT INTO recommendation_runs(id, policy, policy_version, candidate_count) "
            "VALUES('fatigue-run-1', 'test', 'v1', 1)"
        )
        con.execute(
            """
            INSERT INTO recommendation_impressions(
                run_id, candidate_id, rank, score, propensity, presented_at, visible_at
            ) VALUES ('fatigue-run-1', ?, 1, 88.0, 1.0, ?, ?)
            """,
            (rec_id, (now - timedelta(days=2)).isoformat(), (now - timedelta(days=2)).isoformat()),
        )

    with connect() as con:
        index_names = {
            str(row["name"])
            for row in con.execute("PRAGMA index_list('recommendation_events')").fetchall()
        }
        assert "idx_recommendation_events_candidate_time" in index_names
        assert "idx_recommendation_events_candidate_type_time" in index_names
        applied_versions = {
            int(row[0])
            for row in con.execute("SELECT version FROM schema_migrations").fetchall()
        }
        assert 35 in applied_versions

        traced_queries: list[str] = []
        con.set_trace_callback(traced_queries.append)
        try:
            counts = load_unacted_visible_impression_counts(con, window_days=21, now=now)
        finally:
            con.set_trace_callback(None)
        assert counts == {rec_id: 1}

        live_queries = [sql for sql in traced_queries if "recommendation_impressions" in sql]
        assert len(live_queries) == 1
        plan_rows = con.execute(f"EXPLAIN QUERY PLAN {live_queries[0]}").fetchall()
        plan_details = [str(row["detail"]) for row in plan_rows]
        plan_detail = " | ".join(plan_details)
        assert (
            "USING COVERING INDEX idx_recommendation_impressions_visible "
            "(candidate_id=? AND visible_at>?)"
        ) in plan_detail
        assert (
            "USING COVERING INDEX idx_recommendation_events_candidate_type_time "
            "(candidate_id=? AND event_type=?)"
        ) in plan_detail
        assert any("MATERIALIZE" in detail for detail in plan_details)


def test_migration_35_upgrades_pre_35_database_idempotently(tmp_path: Path, monkeypatch):
    db_path = tmp_path / "upgrade-m35.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    monkeypatch.setattr(settings, "backup_dir", "")

    pre_35 = [item for item in MIGRATIONS if item[0] < 35]
    with monkeypatch.context() as mp:
        mp.setattr("afterword_engine.database.MIGRATIONS", pre_35)
        initialize(seed_demo=False)

        with connect() as con:
            pre_index_names = {
                str(row["name"])
                for row in con.execute("PRAGMA index_list('recommendation_events')").fetchall()
            }
            assert "idx_recommendation_events_candidate_type_time" not in pre_index_names
            con.execute(
                "INSERT INTO sources(id, name, url, kind, enabled) "
                "VALUES(901, 'Feed', 'https://example.com/feed.xml', 'rss', 1)"
            )
            con.execute(
                "INSERT INTO candidates(id, source_id, title, author, status, normalized_key) "
                "VALUES(501, 901, 'Upgrade Book', 'Upgrade Author', 'recommended', 'upgrade book|upgrade author')"
            )
            con.execute(
                "INSERT INTO recommendation_events(event_key, candidate_id, event_type, source, occurred_at) "
                "VALUES('vis:501', 501, 'visible', 'ui', '2026-11-18T10:00:00Z')"
            )
            con.commit()

    initialize(seed_demo=False)
    initialize(seed_demo=False)

    with connect() as con:
        versions = [
            int(row[0])
            for row in con.execute("SELECT version FROM schema_migrations ORDER BY version").fetchall()
        ]
        assert versions == [version for version, _ in MIGRATIONS]
        index_names = {
            str(row["name"])
            for row in con.execute("PRAGMA index_list('recommendation_events')").fetchall()
        }
        assert "idx_recommendation_events_candidate_time" in index_names
        assert "idx_recommendation_events_candidate_type_time" in index_names


def test_migration_37_backfills_shelf_evidence_matches_idempotently(tmp_path: Path, monkeypatch):
    import zlib
    from afterword_engine.database import _LEGACY_PERSONAL_TABLES
    from afterword_engine.decision_evidence import purge_recommendation_evidence
    from afterword_engine.main import tracked_recommendations

    assert SHELF_EVIDENCE_MATCH_INDEX_MIGRATION_VERSION in dict(MIGRATIONS)
    assert MIGRATIONS[-1][0] >= SHELF_EVIDENCE_MATCH_INDEX_MIGRATION_VERSION
    assert _LEGACY_PERSONAL_TABLES.index("recommendation_exposure_shelf_matches") < _LEGACY_PERSONAL_TABLES.index(
        "recommendation_runs"
    )
    assert _LEGACY_PERSONAL_TABLES.index("recommendation_run_shelf_matches") < _LEGACY_PERSONAL_TABLES.index(
        "recommendation_runs"
    )
    assert _LEGACY_PERSONAL_TABLES.index("scoring_batch_shelf_matches") < _LEGACY_PERSONAL_TABLES.index(
        "scoring_batches"
    )

    db_path = tmp_path / "upgrade-m37.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    monkeypatch.setattr(settings, "backup_dir", "")

    pre_37 = [
        item for item in MIGRATIONS if item[0] < SHELF_EVIDENCE_MATCH_INDEX_MIGRATION_VERSION
    ]
    with monkeypatch.context() as mp:
        mp.setattr("afterword_engine.database.MIGRATIONS", pre_37)
        initialize(seed_demo=False)

        embedder = _DeterministicEmbedder()
        with transaction() as con:
            con.execute(
                "INSERT INTO reads(title, author, rating, read_at, source) "
                "VALUES('Anchor Read', 'Anchor Author', 5, '2026-01-10', 'test')"
            )
            cur = con.execute(
                "INSERT INTO sources(name, url, kind, enabled, weight) "
                "VALUES('Pre37 Feed', 'https://example.test/pre37.xml', 'rss', 1, 1.0)"
            )
            source_id = int(cur.lastrowid)
            clean_cid = int(
                con.execute(
                    "INSERT INTO candidates(source_id, normalized_key, title, author, description, genres, status) "
                    "VALUES(?, 'clean-pre37::author', 'Clean Pre37 Book', 'Clean Author', 'Speculative', '[\"Fiction\"]', 'new')",
                    (source_id,),
                ).lastrowid
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted', quality_score=0.95, metadata_confidence=1.0 "
                "WHERE candidate_id=?",
                (clean_cid,),
            )

        assert asyncio.run(score_all(embedder=embedder)) == 1
        with connect() as con:
            _, clean_run_id = tracked_recommendations(
                status="recommended", limit=10, offset=0, connection=con
            )
            clean_batch_id = str(
                con.execute("SELECT score_batch_id FROM candidates WHERE id=?", (clean_cid,)).fetchone()[0]
            )

        with transaction() as con:
            con.execute("UPDATE candidates SET status='saved' WHERE id=?", (clean_cid,))
            shelf_cid = int(
                con.execute(
                    "INSERT INTO candidates(source_id, normalized_key, title, author, description, genres, status) "
                    "VALUES(?, 'shelf-pre37::author', 'Pre37 Shelf Target: Extended Edition', 'Shelf Writer', 'Speculative', '[\"Fiction\"]', 'new')",
                    (source_id,),
                ).lastrowid
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted', quality_score=0.95, "
                "metadata_confidence=1.0, isbn13='9780316769488' WHERE candidate_id=?",
                (shelf_cid,),
            )
            con.execute(
                "INSERT INTO goodreads_shelf_items(shelf, source, title, author, isbn) "
                "VALUES('to-read', 'goodreads_rss', 'Pre37 Shelf Target: Extended Edition', 'Shelf Writer', '9780316769488')"
            )
            con.execute(
                "INSERT INTO scoring_batches(id, schema_version, capture_status, reason, captured_at) "
                "VALUES('pre37-incomplete-batch', 1, 'incomplete', 'budget', '2026-10-01T00:00:00Z')"
            )
            con.execute(
                "INSERT INTO recommendation_runs(id, policy, policy_version, candidate_count) "
                "VALUES('pre37-incomplete-run', 'p', 'v1', 0)"
            )
            con.execute(
                "INSERT INTO recommendation_run_evidence(run_id, schema_version, capture_status, reason, captured_at) "
                "VALUES('pre37-incomplete-run', 2, 'incomplete', 'budget', '2026-10-01T00:00:00Z')"
            )

        assert asyncio.run(score_all(embedder=embedder)) == 2
        with connect() as con:
            _, shelf_run_id = tracked_recommendations(
                status="recommended", limit=10, offset=0, connection=con
            )
            shelf_batch_id = str(
                con.execute("SELECT score_batch_id FROM candidates WHERE id=?", (shelf_cid,)).fetchone()[0]
            )
            existing_pre_tables = {
                str(r[0])
                for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
            assert "scoring_batch_shelf_matches" not in existing_pre_tables
            assert "recommendation_run_shelf_matches" not in existing_pre_tables
            assert "recommendation_exposure_shelf_matches" not in existing_pre_tables
            budget_before = int(
                con.execute("SELECT used_bytes FROM recommendation_evidence_budget WHERE id=1").fetchone()[0]
            )
            assert budget_before > 0

    initialize(seed_demo=False)
    initialize(seed_demo=False)

    with connect() as con:
        versions = [
            int(row[0])
            for row in con.execute("SELECT version FROM schema_migrations ORDER BY version").fetchall()
        ]
        assert versions == [version for version, _ in MIGRATIONS]
        budget_after = int(
            con.execute("SELECT used_bytes FROM recommendation_evidence_budget WHERE id=1").fetchone()[0]
        )
        assert budget_after == budget_before

        for table in (
            "scoring_batches",
            "recommendation_run_evidence",
            "recommendation_evidence_exposures",
        ):
            unindexed = con.execute(
                f"SELECT COUNT(*) FROM {table} WHERE shelf_evidence_indexed != 1"
            ).fetchone()[0]
            assert unindexed == 0

        assert (
            con.execute(
                "SELECT COUNT(*) FROM scoring_batch_shelf_matches WHERE batch_id=?",
                (shelf_batch_id,),
            ).fetchone()[0]
            > 0
        )
        assert (
            con.execute(
                "SELECT COUNT(*) FROM scoring_batch_shelf_matches WHERE batch_id=?",
                (clean_batch_id,),
            ).fetchone()[0]
            == 0
        )
        assert (
            con.execute(
                "SELECT COUNT(*) FROM recommendation_run_shelf_matches WHERE run_id=?",
                (shelf_run_id,),
            ).fetchone()[0]
            > 0
        )
        assert (
            con.execute(
                "SELECT COUNT(*) FROM recommendation_run_shelf_matches WHERE run_id=?",
                (clean_run_id,),
            ).fetchone()[0]
            == 0
        )
        assert (
            con.execute(
                "SELECT COUNT(*) FROM recommendation_exposure_shelf_matches WHERE run_id=?",
                (shelf_run_id,),
            ).fetchone()[0]
            > 0
        )
        assert (
            con.execute(
                "SELECT COUNT(*) FROM recommendation_exposure_shelf_matches WHERE run_id=?",
                (clean_run_id,),
            ).fetchone()[0]
            == 0
        )

        # Verify parent and child immutability triggers remain active after backfill.
        for update_sql, params in (
            ("UPDATE scoring_batches SET reason='mutated' WHERE id=?", (shelf_batch_id,)),
            ("UPDATE recommendation_run_evidence SET reason='mutated' WHERE run_id=?", (shelf_run_id,)),
            ("UPDATE recommendation_evidence_exposures SET score=0.0 WHERE run_id=?", (shelf_run_id,)),
            ("UPDATE scoring_batch_shelf_matches SET candidate_id=0 WHERE batch_id=?", (shelf_batch_id,)),
            ("UPDATE recommendation_run_shelf_matches SET run_id=run_id WHERE run_id=?", (shelf_run_id,)),
            ("UPDATE recommendation_exposure_shelf_matches SET run_id=run_id WHERE run_id=?", (shelf_run_id,)),
        ):
            with pytest.raises(sqlite3.IntegrityError, match="immutable"):
                con.execute(update_sql, params)

        # Verify query plans use WITHOUT ROWID PRIMARY KEY (both unscoped and provider-scoped)
        # and partial unindexed indexes.
        assert {
            str(r[0])
            for r in con.execute(
                "SELECT DISTINCT shelf_provider FROM scoring_batch_shelf_matches WHERE batch_id=?",
                (shelf_batch_id,),
            ).fetchall()
        } == {"goodreads"}
        for match_table, col in (
            ("scoring_batch_shelf_matches", "batch_id, candidate_id"),
            ("recommendation_run_shelf_matches", "run_id"),
            ("recommendation_exposure_shelf_matches", "run_id"),
        ):
            for provider_clause in ("", " AND shelf_provider IN ('goodreads', 'any')"):
                plan = " | ".join(
                    str(r["detail"])
                    for r in con.execute(
                        f"EXPLAIN QUERY PLAN SELECT {col} FROM {match_table} "
                        f"WHERE key_kind='exact' AND match_key IN ('a', 'b'){provider_clause}"
                    ).fetchall()
                )
                assert "PRIMARY KEY" in plan
                assert "SCAN" not in plan

        for fallback_sql, idx_name in (
            (
                "SELECT id, payload_encoding, payload FROM scoring_batches "
                "WHERE shelf_evidence_indexed=0 AND capture_status='complete'",
                "idx_scoring_batches_shelf_unindexed",
            ),
            (
                "SELECT run_id, payload_encoding, payload FROM recommendation_run_evidence "
                "WHERE shelf_evidence_indexed=0 AND capture_status='complete'",
                "idx_recommendation_run_evidence_shelf_unindexed",
            ),
            (
                "SELECT run_id, candidate_id, candidate_snapshot_json "
                "FROM recommendation_evidence_exposures WHERE shelf_evidence_indexed=0",
                "idx_recommendation_evidence_exposures_shelf_unindexed",
            ),
        ):
            fallback_plan = " | ".join(
                str(r["detail"])
                for r in con.execute(f"EXPLAIN QUERY PLAN {fallback_sql}").fetchall()
            )
            assert idx_name in fallback_plan

    monkeypatch.setattr(
        zlib,
        "decompress",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("zlib.decompress must not be called on indexed shelf purge")
        ),
    )
    with transaction() as con:
        con.execute("DELETE FROM goodreads_shelf_items")
        con.execute("DELETE FROM candidates WHERE id=?", (shelf_cid,))
        purged = purge_recommendation_evidence(
            con,
            shelf_items=[{"title": "Pre37 Shelf Target", "author": "Shelf Writer"}],
        )
        assert purged["scoring_batches_removed"] == 1
        assert purged["runs_removed"] == 1
        assert (
            con.execute("SELECT 1 FROM scoring_batches WHERE id=?", (shelf_batch_id,)).fetchone()
            is None
        )
        assert (
            con.execute("SELECT 1 FROM recommendation_runs WHERE id=?", (shelf_run_id,)).fetchone()
            is not None
        )
        assert (
            con.execute(
                "SELECT 1 FROM recommendation_run_evidence WHERE run_id=?",
                (shelf_run_id,),
            ).fetchone()
            is None
        )
        assert (
            con.execute(
                "SELECT COUNT(*) FROM scoring_batch_shelf_matches WHERE batch_id=?",
                (shelf_batch_id,),
            ).fetchone()[0]
            == 0
        )
        assert (
            con.execute(
                "SELECT COUNT(*) FROM recommendation_run_shelf_matches WHERE run_id=?",
                (shelf_run_id,),
            ).fetchone()[0]
            == 0
        )
        assert (
            con.execute(
                "SELECT COUNT(*) FROM recommendation_exposure_shelf_matches WHERE run_id=?",
                (shelf_run_id,),
            ).fetchone()[0]
            == 0
        )
        assert (
            con.execute("SELECT 1 FROM scoring_batches WHERE id=?", (clean_batch_id,)).fetchone()
            is not None
        )
        assert (
            con.execute("SELECT 1 FROM recommendation_runs WHERE id=?", (clean_run_id,)).fetchone()
            is not None
        )


def test_evidence_watermark_rotation_evicts_unattributed_and_protects_outcomes(
    database, monkeypatch
):
    monkeypatch.setattr(settings, "evidence_rotation_enabled", True)
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source) VALUES(?, ?, 5, '2026-01-10', 'test')",
            ("Anchor Read", "Anchor Author"),
        )
        source_id, candidate_ids = _seed_source_and_candidates(con)
        rec_id = candidate_ids[0]
        saved_id = candidate_ids[1]
        churn_cur = con.execute(
            """
            INSERT INTO candidates(
                source_id, normalized_key, title, author, description, genres,
                score, explanation, status
            ) VALUES (?, 'churn-book::author', 'Churn Book', 'Churn Author', ?, '["Fiction"]', 91.0, '["Great"]', 'recommended')
            """,
            (source_id, "Transient candidate description. " * 8),
        )
        churn_cid = int(churn_cur.lastrowid)
        con.execute(
            "INSERT INTO candidate_quality(candidate_id, quality_status, quality_score, audit_version) "
            "VALUES (?, 'accepted', 0.95, 'test-v1') "
            "ON CONFLICT(candidate_id) DO UPDATE SET quality_status='accepted', quality_score=0.95, audit_version='test-v1'",
            (churn_cid,),
        )

    embedder = _DeterministicEmbedder()
    assert asyncio.run(score_all(embedder=embedder)) >= 1
    with connect() as con:
        first_batch_id = str(
            con.execute("SELECT score_batch_id FROM candidates WHERE id=?", (rec_id,)).fetchone()[0]
        )
        assert first_batch_id
    # An identical pass reuses its batch, so change an input to supersede it.
    with transaction() as con:
        con.execute("UPDATE candidates SET isbn13='9780000000002' WHERE id=?", (rec_id,))
    assert asyncio.run(score_all(embedder=embedder)) >= 1
    with connect() as con:
        active_batch_id = str(
            con.execute("SELECT score_batch_id FROM candidates WHERE id=?", (rec_id,)).fetchone()[0]
        )
        assert active_batch_id and active_batch_id != first_batch_id

    with transaction() as con:
        con.execute("INSERT INTO feedback(candidate_id, action) VALUES(?, 'save')", (saved_id,))

    # Oldest run 1: attributed outcome on a candidate later deleted by source refresh
    # (leaving ONLY recommendation_evidence_outcomes).
    churned_attributed_run = _build_complete_run(churn_cid, 1)
    record_events(
        [
            {
                "event_key": "test-churn-save-1",
                "event_type": "save",
                "candidate_id": churn_cid,
                "run_id": churned_attributed_run,
                "label": 1.0,
                "label_kind": "save",
                "confidence": 0.8,
                "source": "test",
            }
        ]
    )
    with transaction() as con:
        con.execute("DELETE FROM candidates WHERE id = ?", (churn_cid,))
        assert (
            con.execute(
                "SELECT COUNT(*) FROM recommendation_outcomes o "
                "JOIN recommendation_impressions i ON i.id = o.impression_id "
                "WHERE i.run_id = ?",
                (churned_attributed_run,),
            ).fetchone()[0]
            == 0
        )
        assert (
            con.execute(
                "SELECT COUNT(*) FROM recommendation_evidence_outcomes WHERE run_id = ?",
                (churned_attributed_run,),
            ).fetchone()[0]
            == 1
        )

    # Oldest run 2: live attributed outcome in both recommendation_outcomes and recommendation_evidence_outcomes.
    live_attributed_run = _build_complete_run(rec_id, 2)
    record_events(
        [
            {
                "event_key": "test-live-save-2",
                "event_type": "save",
                "candidate_id": rec_id,
                "run_id": live_attributed_run,
                "label": 1.0,
                "label_kind": "save",
                "confidence": 0.8,
                "source": "test",
            }
        ]
    )

    # Runs 3..8: unattributed complete runs eligible for watermark eviction.
    unattributed_runs = [_build_complete_run(rec_id, idx) for idx in range(3, 9)]
    with connect() as con:
        used_before = int(
            con.execute("SELECT used_bytes FROM recommendation_evidence_budget WHERE id=1").fetchone()[0]
        )

    tight_quota = int(used_before / 0.85)
    monkeypatch.setattr(decision_evidence_module, "MAX_STORED_EVIDENCE_BYTES", tight_quota)

    rotation_results = []
    real_rotate = decision_evidence_module.rotate_recommendation_evidence_if_needed

    def capture_rotation_result(connection, **kwargs):
        result = real_rotate(connection, **kwargs)
        rotation_results.append(result)
        return result

    monkeypatch.setattr(
        decision_evidence_module,
        "rotate_recommendation_evidence_if_needed",
        capture_rotation_result,
    )
    newest_run = _build_complete_run(rec_id, 9)
    actual_rotations = [
        result
        for result in rotation_results
        if result["rotated_runs"] or result["rotated_scoring_batches"]
    ]
    assert actual_rotations
    assert any(
        result["used_bytes_after"] < result["used_bytes_before"]
        for result in actual_rotations
    )

    with connect() as con:
        used_after = int(
            con.execute("SELECT used_bytes FROM recommendation_evidence_budget WHERE id=1").fetchone()[0]
        )
        assert used_after <= tight_quota
        assert actual_rotations[-1]["used_bytes_after"] < actual_rotations[-1]["used_bytes_before"]
        assert actual_rotations[-1]["used_bytes_after"] <= tight_quota

        # Unreferenced batch 1 and oldest unattributed run(s) rotated out.
        assert load_scoring_batch(con, first_batch_id) is None
        assert load_decision_evidence(con, unattributed_runs[0]) is None

        # BOTH attributed runs (including the catalog-churned one!) and their
        # recommendation_evidence_outcomes rows survived watermark rotation intact.
        for protected_run in (churned_attributed_run, live_attributed_run, newest_run):
            verified = load_decision_evidence(con, protected_run)
            assert verified is not None
            assert verified["capture_status"] == "complete"
            # Loading verifies both the compressed payload checksum and each linked
            # vector's artifact and byte checksums after the real rotation.
            assert verified["decision"]["vectors"]
            assert all(
                isinstance(vector["vector_bytes"], bytes)
                for vector in verified["decision"]["vectors"]
            )
        assert (
            con.execute(
                "SELECT COUNT(*) FROM recommendation_evidence_outcomes WHERE run_id IN (?, ?)",
                (churned_attributed_run, live_attributed_run),
            ).fetchone()[0]
            == 2
        )
        active_batch = load_scoring_batch(con, active_batch_id)
        assert active_batch is not None
        assert active_batch["capture_status"] == "complete"
        assert active_batch["decision"]["vectors"]
        assert all(
            isinstance(vector["vector_bytes"], bytes)
            for vector in active_batch["decision"]["vectors"]
        )

        # When quota is lowered below the non-evictable attributed footprint,
        # new captures fail open to 'incomplete' without evicting attributed runs.
        attributed_floor = int(
            con.execute("SELECT used_bytes FROM recommendation_evidence_budget WHERE id=1").fetchone()[0]
        )
    monkeypatch.setattr(decision_evidence_module, "MAX_STORED_EVIDENCE_BYTES", max(1024, attributed_floor // 4))
    degraded_run = _build_complete_run(rec_id, 10)
    with connect() as con:
        degraded_row = con.execute(
            "SELECT capture_status, reason FROM recommendation_run_evidence WHERE run_id = ?",
            (degraded_run,),
        ).fetchone()
        assert degraded_row is not None
        assert degraded_row["capture_status"] == "incomplete"
        assert degraded_row["reason"] == "storage_quota_exceeded"
        assert load_decision_evidence(con, churned_attributed_run)["capture_status"] == "complete"
        assert load_decision_evidence(con, live_attributed_run)["capture_status"] == "complete"


def test_telemetry_pruning_removes_aged_unattributed_rows_and_preserves_outcomes(
    database, monkeypatch
):
    monkeypatch.setattr(settings, "retention_enabled", True)
    now = datetime(2026, 11, 21, 12, 0, tzinfo=UTC)
    old_ts = (now - timedelta(days=TELEMETRY_RETENTION_DAYS + 30)).isoformat()
    recent_ts = (now - timedelta(days=TELEMETRY_RETENTION_DAYS - 15)).isoformat()

    with transaction() as con:
        source_id, candidate_ids = _seed_source_and_candidates(con)
        c1, c2 = candidate_ids[0], candidate_ids[1]
        churn_cur = con.execute(
            "INSERT INTO candidates(source_id, normalized_key, title, author, status) "
            "VALUES(?, 'churn-telemetry::a', 'Churned Telemetry', 'Author', 'recommended')",
            (source_id,),
        )
        churn_cid = int(churn_cur.lastrowid)
        con.execute(
            "INSERT INTO candidate_quality(candidate_id, quality_status, quality_score, audit_version) "
            "VALUES(?, 'accepted', 0.9, 'test-v1') "
            "ON CONFLICT(candidate_id) DO UPDATE SET quality_status='accepted', quality_score=0.9, audit_version='test-v1'",
            (churn_cid,),
        )

    # Aged run whose candidate is later deleted, leaving only recommendation_evidence_outcomes.
    churned_evidence_run = _build_complete_run(churn_cid, 1)
    record_events(
        [
            {
                "event_key": "test-telemetry-churn-save-1",
                "event_type": "save",
                "candidate_id": churn_cid,
                "run_id": churned_evidence_run,
                "label": 1.0,
                "label_kind": "save",
                "confidence": 0.8,
                "source": "test",
            }
        ]
    )
    with transaction() as con:
        con.execute(
            "UPDATE recommendation_runs SET created_at = ? WHERE id = ?",
            (old_ts, churned_evidence_run),
        )
        con.execute("DELETE FROM candidates WHERE id = ?", (churn_cid,))

        # 1. Old unattributed run (>90d) -> pruned; event survives with run_id=NULL
        con.execute(
            "INSERT INTO recommendation_runs(id, policy, policy_version, candidate_count, created_at) "
            "VALUES('old-unattributed', 'p', 'v1', 1, ?)",
            (old_ts,),
        )
        con.execute(
            "INSERT INTO recommendation_impressions(run_id, candidate_id, rank, score, propensity, presented_at) "
            "VALUES('old-unattributed', ?, 1, 80.0, 1.0, ?)",
            (c1, old_ts),
        )
        con.execute(
            "INSERT INTO recommendation_events(event_key, run_id, candidate_id, event_type, source, occurred_at) "
            "VALUES('evt-old-save', 'old-unattributed', ?, 'save', 'web', ?)",
            (c1, old_ts),
        )

        # 2. Old attributed run (>90d) -> MUST survive with its impression and outcome
        con.execute(
            "INSERT INTO recommendation_runs(id, policy, policy_version, candidate_count, created_at) "
            "VALUES('old-attributed', 'p', 'v1', 1, ?)",
            (old_ts,),
        )
        imp_cur = con.execute(
            "INSERT INTO recommendation_impressions(run_id, candidate_id, rank, score, propensity, presented_at, visible_at) "
            "VALUES('old-attributed', ?, 1, 89.0, 1.0, ?, ?)",
            (c2, old_ts, old_ts),
        )
        imp_id = int(imp_cur.lastrowid)
        evt_cur = con.execute(
            "INSERT INTO recommendation_events(event_key, run_id, candidate_id, event_type, value, source, occurred_at) "
            "VALUES('evt-old-outcome', 'old-attributed', ?, 'read', 5.0, 'web', ?)",
            (c2, old_ts),
        )
        evt_id = int(evt_cur.lastrowid)
        con.execute(
            "INSERT INTO recommendation_outcomes(impression_id, event_id, label, label_kind, confidence, attributed_at) "
            "VALUES(?, ?, 1.0, 'explicit_rating', 1.0, ?)",
            (imp_id, evt_id, old_ts),
        )

        # 3. Recent unattributed run (<90d) -> MUST survive
        con.execute(
            "INSERT INTO recommendation_runs(id, policy, policy_version, candidate_count, created_at) "
            "VALUES('recent-unattributed', 'p', 'v1', 1, ?)",
            (recent_ts,),
        )
        con.execute(
            "INSERT INTO recommendation_impressions(run_id, candidate_id, rank, score, propensity, presented_at) "
            "VALUES('recent-unattributed', ?, 1, 85.0, 1.0, ?)",
            (c1, recent_ts),
        )
        con.execute("INSERT INTO feedback(candidate_id, action) VALUES(?, 'save')", (c1,))

    stats = run_storage_maintenance(now=now)
    assert stats["telemetry"]["pruned_runs"] == 1

    with connect() as con:
        remaining_runs = {
            str(r["id"]) for r in con.execute("SELECT id FROM recommendation_runs").fetchall()
        }
        assert remaining_runs == {
            "old-attributed",
            "recent-unattributed",
            churned_evidence_run,
        }
        assert load_decision_evidence(con, churned_evidence_run)["capture_status"] == "complete"
        assert (
            con.execute(
                "SELECT COUNT(*) FROM recommendation_evidence_outcomes WHERE run_id = ?",
                (churned_evidence_run,),
            ).fetchone()[0]
            == 1
        )
        assert con.execute("SELECT COUNT(*) FROM feedback").fetchone()[0] == 1
        assert con.execute("SELECT COUNT(*) FROM recommendation_outcomes").fetchone()[0] == 1

    eval_rows = load_rows(settings.db)
    attributed = [r for r in eval_rows if r["run_id"] == "old-attributed"]
    assert len(attributed) == 1
    assert attributed[0]["label"] == 1.0
    assert attributed[0]["run_created_at"] == old_ts
    report = build_report(eval_rows, bootstrap_iterations=10)
    assert report["sample"]["runs"] == 2


def test_embedding_triggers_scan_source_rotation_virtual_history_and_thrashing_guard(
    database, monkeypatch
):
    monkeypatch.setattr(settings, "retention_enabled", True)
    assert resolve_embedding_target("fastembed", "hashing-768") == (
        "fastembed",
        "BAAI/bge-small-en-v1.5",
    )
    assert resolve_embedding_target("local", "BAAI/bge-small-en-v1.5") == (
        "local",
        "hashing-768",
    )

    vec = vector_blob(np.asarray([0.5, 0.5, 0.5, 0.5], dtype=np.float32))
    with transaction() as con:
        source_id, candidate_ids = _seed_source_and_candidates(con)
        rec_id, saved_id, rejected_id, _later_id = candidate_ids
        read_cur = con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source) VALUES('Read One', 'Writer A', 5, '2026-02-01', 'test')"
        )
        read_id_1 = int(read_cur.lastrowid)
        read_cur_2 = con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source) VALUES('Read Two', 'Writer B', 4, '2026-03-01', 'test')"
        )
        read_id_2 = int(read_cur_2.lastrowid)

        for cid in candidate_ids:
            item = dict(con.execute("SELECT * FROM candidates WHERE id=?", (cid,)).fetchone())
            con.execute(
                "INSERT INTO embeddings(entity_type, entity_id, backend, model, vector, dimensions, content_hash) "
                "VALUES('candidate', ?, ?, ?, ?, 4, ?)",
                (cid, settings.embedding_backend, settings.embedding_model, vec, content_hash(document(item))),
            )
        for rid in (read_id_1, read_id_2):
            item = dict(con.execute("SELECT * FROM reads WHERE id=?", (rid,)).fetchone())
            con.execute(
                "INSERT INTO embeddings(entity_type, entity_id, backend, model, vector, dimensions, content_hash) "
                "VALUES('read', ?, ?, ?, ?, 4, ?)",
                (rid, settings.embedding_backend, settings.embedding_model, vec, content_hash(document(item))),
            )

    async def _fake_fetch(_url):
        return (
            "rss",
            [
                {
                    "title": "Brand New Feed Book",
                    "author": "Fresh Author",
                    "description": "A brand new book.",
                    "genres": ["Fiction"],
                    "source_url": "https://example.test/fresh",
                }
            ],
        )

    async def _passthrough_items(items, *_args, **_kwargs):
        return list(items)

    monkeypatch.setattr(ingestion_module, "_fetch_and_parse_source", _fake_fetch)
    monkeypatch.setattr(ingestion_module, "enrich_penguin_random_house_items", _passthrough_items)
    monkeypatch.setattr(ingestion_module, "enrich_book_metadata", _passthrough_items)
    with connect() as con:
        source_row = dict(con.execute("SELECT * FROM sources WHERE id=?", (source_id,)).fetchone())
    asyncio.run(ingestion_module.scan_source(source_row))

    with transaction() as con:
        con.execute("DELETE FROM reads WHERE id=?", (read_id_2,))

    with connect() as con:
        assert (
            con.execute(
                "SELECT COUNT(*) FROM embeddings WHERE entity_type='candidate' AND entity_id=?",
                (rec_id,),
            ).fetchone()[0]
            == 0
        )
        assert (
            con.execute(
                "SELECT COUNT(*) FROM embeddings WHERE entity_type='read' AND entity_id=?",
                (read_id_2,),
            ).fetchone()[0]
            == 0
        )

    monkeypatch.setattr(main_module, "get_embedder", lambda *_a, **_kw: _DeterministicEmbedder())
    with TestClient(app, headers=authenticated_headers()) as client:
        scores_resp = client.get("/api/reading-history/scores")
        assert scores_resp.status_code == 200
        assert len(scores_resp.json()) == 1

    with connect() as con:
        assert (
            con.execute(
                "SELECT COUNT(*) FROM embeddings WHERE entity_type='read_candidate' OR entity_id <= 0"
            ).fetchone()[0]
            == 0
        )

    # Guard 1: If settings switch to a target with ZERO active embeddings yet,
    # stale-model pruning MUST NOT wipe existing embeddings before rebuild finishes.
    with transaction() as con:
        con.execute(
            "INSERT INTO settings(key, value, secret) VALUES('embedding_backend', 'ollama', 0) "
            "ON CONFLICT(key) DO UPDATE SET value='ollama'"
        )
        con.execute(
            "INSERT INTO settings(key, value, secret) VALUES('embedding_model', 'nomic-embed-text', 0) "
            "ON CONFLICT(key) DO UPDATE SET value='nomic-embed-text'"
        )
    pre_rebuild = run_storage_maintenance()
    assert pre_rebuild["embeddings"]["removed_stale_model"] == 0

    # Guard 2: Backend=fastembed with leftover model='hashing-768' resolves to
    # ('fastembed', 'BAAI/bge-small-en-v1.5') and preserves fastembed vectors while
    # pruning old local vectors once fastembed vectors exist.
    with transaction() as con:
        con.execute("UPDATE settings SET value='fastembed' WHERE key='embedding_backend'")
        con.execute("UPDATE settings SET value='hashing-768' WHERE key='embedding_model'")
        con.execute(
            "INSERT INTO embeddings(entity_type, entity_id, backend, model, vector, dimensions, content_hash) "
            "VALUES('candidate', ?, 'fastembed', 'BAAI/bge-small-en-v1.5', ?, 4, 'fe-hash')",
            (saved_id, vec),
        )
        con.execute(
            "INSERT INTO embeddings(entity_type, entity_id, backend, model, vector, dimensions, content_hash) "
            "VALUES('read', ?, 'fastembed', 'BAAI/bge-small-en-v1.5', ?, 4, 'fe-read-hash')",
            (read_id_1, vec),
        )

    maint = run_storage_maintenance()
    assert maint["embeddings"]["removed_stale_model"] >= 1
    with connect() as con:
        remaining = con.execute(
            "SELECT entity_type, entity_id, backend, model FROM embeddings"
        ).fetchall()
        triples = {
            (r["entity_type"], int(r["entity_id"]), r["backend"], r["model"])
            for r in remaining
        }
        assert ("candidate", saved_id, "fastembed", "BAAI/bge-small-en-v1.5") in triples
        assert ("read", read_id_1, "fastembed", "BAAI/bge-small-en-v1.5") in triples
        assert all(r["backend"] == "fastembed" for r in remaining)
        assert all(int(r["entity_id"]) != rejected_id for r in remaining)


def test_operational_maintenance_honors_exact_retention_windows_and_protects_leases(
    database, monkeypatch
):
    monkeypatch.setattr(settings, "retention_enabled", True)
    assert TERMINAL_JOBS_RETENTION_DAYS == 30
    assert ASSOCIATION_RUNS_RETENTION_DAYS == 30
    assert ASSOCIATION_REQUESTS_RETENTION_DAYS == 30
    assert ASSOCIATION_CACHE_EXPIRED_GRACE_DAYS == 7
    assert DELIVERIES_RETENTION_DAYS == 180
    assert DELIVERIES_KEEP_PER_CHANNEL == 2

    now = datetime(2026, 11, 21, 15, 0, tzinfo=UTC)
    today_sql = now.strftime("%Y-%m-%d %H:%M:%S")
    within_30d_sql = (now - timedelta(days=20)).strftime("%Y-%m-%d %H:%M:%S")
    beyond_30d_sql = (now - timedelta(days=45)).strftime("%Y-%m-%d %H:%M:%S")
    within_30d_iso = (now - timedelta(days=14)).isoformat()
    beyond_30d_iso = (now - timedelta(days=45)).isoformat()
    within_180d_iso = (now - timedelta(days=90)).isoformat()
    beyond_180d_oldest = (now - timedelta(days=240)).isoformat()
    beyond_180d_mid = (now - timedelta(days=210)).isoformat()
    beyond_180d_newer = (now - timedelta(days=195)).isoformat()

    with transaction() as con:
        # Jobs: >30d terminal pruned; 20d terminal preserved; queued/running/today rss preserved.
        con.execute(
            "INSERT INTO jobs(id, kind, status, created_at) VALUES('job-queued', 'refresh', 'queued', ?)",
            (beyond_30d_sql,),
        )
        con.execute(
            "INSERT INTO jobs(id, kind, status, created_at, started_at, heartbeat_at, lease_token) "
            "VALUES('job-running', 'refresh', 'running', ?, ?, ?, 'lease-123')",
            (beyond_30d_sql, today_sql, today_sql),
        )
        con.execute(
            "INSERT INTO jobs(id, kind, status, created_at, finished_at) "
            "VALUES('job-rss-today', 'goodreads_rss', 'failed', ?, ?)",
            (today_sql, today_sql),
        )
        con.execute(
            "INSERT INTO jobs(id, kind, status, created_at, finished_at) "
            "VALUES('job-within-30d', 'refresh', 'complete', ?, ?)",
            (within_30d_sql, within_30d_sql),
        )
        con.execute(
            "INSERT INTO jobs(id, kind, status, created_at, finished_at) "
            "VALUES('job-beyond-30d', 'refresh', 'complete', ?, ?)",
            (beyond_30d_sql, beyond_30d_sql),
        )

        # Association runs (30d), requests (30d), and cache (>7d grace past expires_at)
        con.execute(
            "INSERT INTO association_runs(id, provider, status, started_at) "
            "VALUES('assoc-running', 'librarything', 'running', ?)",
            (beyond_30d_iso,),
        )
        con.execute(
            "INSERT INTO association_runs(id, provider, status, started_at, finished_at) "
            "VALUES('assoc-within-30d', 'librarything', 'complete', ?, ?), "
            "      ('assoc-beyond-30d', 'librarything', 'complete', ?, ?)",
            (within_30d_iso, within_30d_iso, beyond_30d_iso, beyond_30d_iso),
        )
        con.execute(
            "INSERT INTO association_requests(provider, request_key, status, requested_at) "
            "VALUES('librarything', 'today-key', 'ok', ?), "
            "      ('librarything', 'within-30d-key', 'ok', ?), "
            "      ('librarything', 'beyond-30d-key', 'ok', ?)",
            (now.isoformat(), within_30d_iso, beyond_30d_iso),
        )
        con.execute(
            "INSERT INTO association_cache(provider, cache_key, payload, fetched_at, expires_at) "
            "VALUES('librarything', 'expired-beyond-grace', '{}', ?, ?), "
            "      ('librarything', 'expired-within-grace', '{}', ?, ?), "
            "      ('librarything', 'valid', '{}', ?, ?)",
            (
                beyond_30d_iso,
                (now - timedelta(days=10)).isoformat(),
                within_30d_iso,
                (now - timedelta(days=2)).isoformat(),
                now.isoformat(),
                (now + timedelta(days=7)).isoformat(),
            ),
        )

        # Notification deliveries: >180d pruned ONLY beyond the 2 most recent terminal rows per channel
        con.execute(
            "INSERT INTO settings(key, value, secret) VALUES('digest_last_period', '2026-W01', 0) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value"
        )
        con.execute(
            """
            INSERT INTO notification_deliveries(id, period_key, channel, status, candidate_ids, created_at, updated_at, sent_at)
            VALUES
                ('deliv-pending', '2026-W02', 'email', 'pending', '[1]', ?, ?, NULL),
                ('deliv-protected-period', '2026-W01', 'discord', 'sent', '[1]', ?, ?, ?),
                ('deliv-within-180d', '2026-W34', 'discord', 'sent', '[1]', ?, ?, ?),
                ('deliv-email-keep-1', '2026-W18', 'email', 'sent', '[1]', ?, ?, ?),
                ('deliv-email-keep-2', '2026-W16', 'email', 'failed', '[1]', ?, ?, NULL),
                ('deliv-email-prune-oldest', '2026-W12', 'email', 'sent', '[1]', ?, ?, ?)
            """,
            (
                beyond_180d_oldest, beyond_180d_oldest,
                beyond_180d_oldest, beyond_180d_oldest, beyond_180d_oldest,
                within_180d_iso, within_180d_iso, within_180d_iso,
                beyond_180d_newer, beyond_180d_newer, beyond_180d_newer,
                beyond_180d_mid, beyond_180d_mid,
                beyond_180d_oldest, beyond_180d_oldest, beyond_180d_oldest,
            ),
        )

    result = run_storage_maintenance(now=now)
    op = result["operational"]
    assert op["pruned_jobs"] == 1
    assert op["pruned_association_runs"] == 1
    assert op["pruned_association_requests"] == 1
    assert op["pruned_association_cache"] == 1
    assert op["pruned_notification_deliveries"] == 1

    with connect() as con:
        jobs = {r["id"] for r in con.execute("SELECT id FROM jobs").fetchall()}
        assert jobs == {"job-queued", "job-running", "job-rss-today", "job-within-30d"}
        assoc_runs = {r["id"] for r in con.execute("SELECT id FROM association_runs").fetchall()}
        assert assoc_runs == {"assoc-running", "assoc-within-30d"}
        req_keys = {r["request_key"] for r in con.execute("SELECT request_key FROM association_requests").fetchall()}
        assert req_keys == {"today-key", "within-30d-key"}
        cache_keys = {r["cache_key"] for r in con.execute("SELECT cache_key FROM association_cache").fetchall()}
        assert cache_keys == {"expired-within-grace", "valid"}
        deliveries = {r["id"] for r in con.execute("SELECT id FROM notification_deliveries").fetchall()}
        assert deliveries == {
            "deliv-pending",
            "deliv-protected-period",
            "deliv-within-180d",
            "deliv-email-keep-1",
            "deliv-email-keep-2",
        }

    with TestClient(app, headers=authenticated_headers()) as client:
        review = client.get("/api/digest/review?period=2026-W12")
        assert review.status_code == 200
        assert review.json() == {"period": "2026-W12", "ids": [], "found": False}


def test_bounded_multi_transaction_maintenance_resumes_across_passes(
    database, monkeypatch
):
    monkeypatch.setattr(settings, "retention_enabled", True)
    now = datetime(2026, 11, 21, 18, 0, tzinfo=UTC)
    old_iso = (now - timedelta(days=120)).isoformat()
    old_sql = (now - timedelta(days=60)).strftime("%Y-%m-%d %H:%M:%S")

    with transaction() as con:
        _source_id, candidate_ids = _seed_source_and_candidates(con)
        c1 = candidate_ids[0]
        con.executemany(
            "INSERT INTO recommendation_runs(id, policy, policy_version, candidate_count, created_at) "
            "VALUES(?, 'p', 'v1', 1, ?)",
            [(f"bulk-run-{idx}", old_iso) for idx in range(130)],
        )
        con.executemany(
            "INSERT INTO recommendation_impressions(run_id, candidate_id, rank, score, propensity, presented_at) "
            "VALUES(?, ?, 1, 80.0, 1.0, ?)",
            [(f"bulk-run-{idx}", c1, old_iso) for idx in range(130)],
        )
        con.executemany(
            "INSERT INTO jobs(id, kind, status, created_at, finished_at) "
            "VALUES(?, 'refresh', 'complete', ?, ?)",
            [(f"bulk-job-{idx}", old_sql, old_sql) for idx in range(120)],
        )

    assert backups.maintenance_is_due(now) is True

    # Deterministic clock that hits the 2.0s budget after 3 committed batches
    # (2 batches of impressions + 1 batch of runs with batch_size=80).
    ticks = {"t": 100.0}
    call_counter = {"reads": 0}

    def _clock_advancing_mid_run() -> float:
        call_counter["reads"] += 1
        if call_counter["reads"] >= 5:
            ticks["t"] = 102.5
        return ticks["t"]

    first_pass = run_storage_maintenance(
        now=now,
        batch_size=80,
        max_duration_seconds=2.0,
        clock=_clock_advancing_mid_run,
    )
    assert first_pass["truncated"] is True
    assert first_pass["batches_committed"] >= 2
    assert 0 < first_pass["telemetry"]["pruned_runs"] < 130
    # Because the pass stopped at the wall-clock budget, maintenance remains due!
    assert backups.maintenance_is_due(now) is True

    with connect() as con:
        remaining_after_first = con.execute(
            "SELECT COUNT(*) FROM recommendation_runs"
        ).fetchone()[0]
        assert 0 < remaining_after_first < 130

    # Scheduled maintenance runs outside backups.database_lock and drains the remainder.
    monkeypatch.setattr(
        backups,
        "database_lock",
        lambda *_a, **_kw: (_ for _ in ()).throw(
            AssertionError("database_lock must not be acquired by run_scheduled_maintenance")
        ),
    )
    second_pass = backups.run_scheduled_maintenance(now=now)
    assert second_pass is not None
    assert second_pass["truncated"] is False
    assert second_pass["batches_committed"] >= 2
    assert backups.maintenance_is_due(now) is False

    with connect() as con:
        assert con.execute("SELECT COUNT(*) FROM recommendation_runs").fetchone()[0] == 0
        assert con.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 0


def test_migration_28_has_no_startup_deletes_and_maintenance_batches_orphan_cleanup(
    database, monkeypatch
):
    assert MIGRATIONS[-1][0] >= 28
    assert 28 in dict(MIGRATIONS)
    migration_28_sql = dict(MIGRATIONS)[28]
    sql_without_triggers = re.sub(
        r"CREATE\s+TRIGGER\b.*?END\s*;",
        "",
        migration_28_sql,
        flags=re.IGNORECASE | re.DOTALL,
    )
    assert "DELETE" not in sql_without_triggers.upper()

    with connect() as con:
        applied = {
            int(row[0])
            for row in con.execute("SELECT version FROM schema_migrations").fetchall()
        }
        assert {27, 28} <= applied

    vec = vector_blob(np.asarray([0.25, 0.25, 0.25, 0.25], dtype=np.float32))
    with transaction() as con:
        con.execute(
            "INSERT INTO embeddings(entity_type, entity_id, backend, model, vector, dimensions, content_hash) "
            "VALUES('read_candidate', -7, 'local', 'hashing-768', ?, 4, 'virt-h'), "
            "      ('candidate', 999999, 'local', 'hashing-768', ?, 4, 'orphan-c'), "
            "      ('read', 999999, 'local', 'hashing-768', ?, 4, 'orphan-r')",
            (vec, vec, vec),
        )

    monkeypatch.setattr(settings, "retention_enabled", True)
    maint = run_storage_maintenance(batch_size=2)
    assert maint["embeddings"]["removed_orphan_or_virtual"] == 3
    with connect() as con:
        assert con.execute("SELECT COUNT(*) FROM embeddings").fetchone()[0] == 0


def test_link_table_cleanup_preserves_attributed_runs_without_complete_capture(
    database, monkeypatch
):
    now = datetime(2026, 11, 21, 16, 0, tzinfo=UTC)
    old_ts = (now - timedelta(days=TELEMETRY_RETENTION_DAYS + 20)).isoformat()

    with transaction() as con:
        source_id, candidate_ids = _seed_source_and_candidates(con)
        c1, c2 = candidate_ids[0], candidate_ids[1]
        churn_cur = con.execute(
            "INSERT INTO candidates(source_id, normalized_key, title, author, status) "
            "VALUES(?, 'link-churn::a', 'Link Churn', 'Author', 'recommended')",
            (source_id,),
        )
        churn_cid = int(churn_cur.lastrowid)

        for batch_id in (
            "batch-attr-live",
            "batch-attr-churn",
            "batch-attr-event",
            "batch-unattr-1",
            "batch-unattr-2",
        ):
            con.execute(
                "INSERT INTO scoring_batches(id, schema_version, capture_status, reason, captured_at) "
                "VALUES(?, 1, 'incomplete', 'test_fixture', ?)",
                (batch_id, old_ts),
            )

        for run_id in (
            "inc-attr-live",
            "inc-attr-churn",
            "inc-attr-event",
            "inc-unattr-1",
            "inc-unattr-2",
        ):
            con.execute(
                "INSERT INTO recommendation_runs(id, policy, policy_version, candidate_count, created_at) "
                "VALUES(?, 'p', 'v1', 1, ?)",
                (run_id, old_ts),
            )
            if run_id != "inc-attr-event":
                con.execute(
                    "INSERT INTO recommendation_run_evidence("
                    "run_id, schema_version, capture_status, reason, captured_at"
                    ") VALUES(?, 1, 'incomplete', 'storage_quota_exceeded', ?)",
                    (run_id, old_ts),
                )

        # 1. Incomplete capture with recommendation_outcomes row
        imp_cur = con.execute(
            "INSERT INTO recommendation_impressions(run_id, candidate_id, rank, score, propensity, presented_at) "
            "VALUES('inc-attr-live', ?, 1, 88.0, 1.0, ?)",
            (c1, old_ts),
        )
        imp_id = int(imp_cur.lastrowid)
        evt_cur = con.execute(
            "INSERT INTO recommendation_events(event_key, run_id, candidate_id, event_type, value, source, occurred_at) "
            "VALUES('evt-inc-live', 'inc-attr-live', ?, 'read', 5.0, 'web', ?)",
            (c1, old_ts),
        )
        con.execute(
            "INSERT INTO recommendation_outcomes(impression_id, event_id, label, label_kind, confidence, attributed_at) "
            "VALUES(?, ?, 1.0, 'explicit_rating', 1.0, ?)",
            (imp_id, int(evt_cur.lastrowid), old_ts),
        )
        con.execute(
            "INSERT INTO recommendation_run_evidence_scoring_batches(run_id, score_batch_id) "
            "VALUES('inc-attr-live', 'batch-attr-live')"
        )

        # 2. Incomplete capture whose candidate was deleted, leaving only recommendation_evidence_outcomes
        con.execute(
            "INSERT INTO recommendation_evidence_outcomes("
            "run_id, event_key, event_revision, candidate_id, rank, score, propensity, presented_at, label, label_kind, confidence, attributed_at"
            ") VALUES('inc-attr-churn', 'evt-inc-churn', 1, ?, 1, 88.0, 1.0, ?, 1.0, 'save', 0.8, ?)",
            (churn_cid, old_ts, old_ts),
        )
        con.execute("DELETE FROM candidates WHERE id = ?", (churn_cid,))
        con.execute(
            "INSERT INTO recommendation_run_evidence_scoring_batches(run_id, score_batch_id) "
            "VALUES('inc-attr-churn', 'batch-attr-churn')"
        )

        # 3. Missing recommendation_run_evidence row with non-'visible' recommendation_evidence_events
        con.execute(
            "INSERT INTO recommendation_evidence_events("
            "event_key, revision, run_id, candidate_id, event_type, source, occurred_at"
            ") VALUES('evt-inc-action', 1, 'inc-attr-event', ?, 'save', 'web', ?)",
            (c2, old_ts),
        )
        con.execute(
            "INSERT INTO recommendation_run_evidence_scoring_batches(run_id, score_batch_id) "
            "VALUES('inc-attr-event', 'batch-attr-event')"
        )

        # 4. Unattributed incomplete capture -> eligible for link cleanup in rotation
        con.execute(
            "INSERT INTO recommendation_run_evidence_scoring_batches(run_id, score_batch_id) "
            "VALUES('inc-unattr-1', 'batch-unattr-1')"
        )

    monkeypatch.setattr(settings, "evidence_rotation_enabled", True)
    with transaction() as con:
        rotate_recommendation_evidence_if_needed(
            con, incoming_bytes=10_000_000, max_bytes=512
        )
        links_after_rotation = {
            (str(r["run_id"]), str(r["score_batch_id"]))
            for r in con.execute(
                "SELECT run_id, score_batch_id FROM recommendation_run_evidence_scoring_batches"
            ).fetchall()
        }
        assert links_after_rotation == {
            ("inc-attr-live", "batch-attr-live"),
            ("inc-attr-churn", "batch-attr-churn"),
            ("inc-attr-event", "batch-attr-event"),
        }
        batches_after_rotation = {
            str(r["id"])
            for r in con.execute("SELECT id FROM scoring_batches").fetchall()
        }
        assert {
            "batch-attr-live",
            "batch-attr-churn",
            "batch-attr-event",
        } <= batches_after_rotation
        assert "batch-unattr-1" not in batches_after_rotation

        # Add a second unattributed incomplete link and verify telemetry pruning also
        # deletes only the unattributed link while preserving all attributed links.
        con.execute(
            "INSERT INTO recommendation_run_evidence_scoring_batches(run_id, score_batch_id) "
            "VALUES('inc-unattr-2', 'batch-unattr-2')"
        )

    monkeypatch.setattr(settings, "retention_enabled", True)
    run_storage_maintenance(now=now)

    with connect() as con:
        links_after_maint = {
            (str(r["run_id"]), str(r["score_batch_id"]))
            for r in con.execute(
                "SELECT run_id, score_batch_id FROM recommendation_run_evidence_scoring_batches"
            ).fetchall()
        }
        assert links_after_maint == {
            ("inc-attr-live", "batch-attr-live"),
            ("inc-attr-churn", "batch-attr-churn"),
            ("inc-attr-event", "batch-attr-event"),
        }
        batches_after_maint = {
            str(r["id"])
            for r in con.execute("SELECT id FROM scoring_batches").fetchall()
        }
        assert batches_after_maint == {
            "batch-attr-live",
            "batch-attr-churn",
            "batch-attr-event",
        }


def test_is_storage_retention_enabled_and_rotation_fail_closed_and_log(
    database, monkeypatch, caplog
):
    monkeypatch.setattr(settings, "retention_enabled", True)
    monkeypatch.setattr(settings, "evidence_rotation_enabled", True)

    class _BrokenConnection:
        def execute(self, *_args, **_kwargs):
            raise sqlite3.OperationalError("simulated sqlite read failure")

    caplog.set_level(logging.WARNING)
    caplog.clear()
    assert is_storage_retention_enabled(_BrokenConnection()) is False
    assert any(
        "failing closed (storage retention disabled)" in rec.message
        for rec in caplog.records
    )

    caplog.clear()
    assert is_evidence_rotation_enabled(_BrokenConnection()) is False
    assert any(
        "failing closed (evidence rotation disabled)" in rec.message
        for rec in caplog.records
    )

    def _broken_connect():
        raise sqlite3.OperationalError("simulated connect failure")

    monkeypatch.setattr(decision_evidence_module, "connect", _broken_connect)
    monkeypatch.setattr(backups, "connect", _broken_connect)

    caplog.clear()
    assert is_storage_retention_enabled() is False
    assert any(
        "failing closed (storage retention disabled)" in rec.message
        for rec in caplog.records
    )

    caplog.clear()
    assert is_evidence_rotation_enabled() is False
    assert any(
        "failing closed (evidence rotation disabled)" in rec.message
        for rec in caplog.records
    )

    caplog.clear()
    assert backups.maintenance_is_due() is False
    assert any("failing closed" in rec.message for rec in caplog.records)


def test_conservative_defaults_and_decoupled_rotation_and_retention_controls(
    database, monkeypatch
):
    # Fresh Settings defaults are conservative (False) unless opted in.
    fresh_defaults = Settings(_env_file=None)
    assert fresh_defaults.retention_enabled is False
    assert fresh_defaults.evidence_rotation_enabled is False
    assert is_storage_retention_enabled() is False
    assert is_evidence_rotation_enabled() is False

    now = datetime(2026, 11, 21, 19, 0, tzinfo=UTC)
    old_sql = (now - timedelta(days=60)).strftime("%Y-%m-%d %H:%M:%S")
    with transaction() as con:
        _source_id, candidate_ids = _seed_source_and_candidates(con)
        rec_id = candidate_ids[0]
        con.execute(
            "INSERT INTO jobs(id, kind, status, created_at, finished_at) "
            "VALUES('optout-job', 'refresh', 'complete', ?, ?)",
            (old_sql, old_sql),
        )
    run_1 = _build_complete_run(rec_id, 1)

    # 1. Conservative default: neither scheduled retention nor evidence rotation deletes anything.
    assert backups.maintenance_is_due(now) is False
    default_maint = run_storage_maintenance(now=now)
    assert default_maint["skipped"] is True
    assert default_maint["reason"] == "retention_disabled"
    with transaction() as con:
        rot = rotate_recommendation_evidence_if_needed(
            con, incoming_bytes=10_000_000, max_bytes=1024
        )
        assert rot["rotated_runs"] == 0
        assert load_decision_evidence(con, run_1)["capture_status"] == "complete"
        assert con.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 1

    with TestClient(app, headers=authenticated_headers()) as client:
        initial_status = client.get("/api/backups").json()
        assert initial_status["retention_enabled"] is False
        assert initial_status["evidence_rotation_enabled"] is False

        # 2. Enabling evidence rotation does NOT enable scheduled table retention.
        rot_on = client.post("/api/backups/evidence-rotation", json={"enabled": True})
        assert rot_on.status_code == 200
        assert rot_on.json()["evidence_rotation_enabled"] is True
        assert rot_on.json()["status"]["retention_enabled"] is False
        assert backups.maintenance_is_due(now) is False
        assert run_storage_maintenance(now=now)["skipped"] is True
        with transaction() as con:
            rot_active = rotate_recommendation_evidence_if_needed(
                con, incoming_bytes=10_000_000, max_bytes=1024
            )
            assert rot_active["rotated_runs"] == 1
            assert con.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 1

        rot_off = client.post("/api/backups/evidence-rotation", json={"enabled": False})
        assert rot_off.status_code == 200
        assert rot_off.json()["evidence_rotation_enabled"] is False

        # 3. Enabling scheduled storage retention does NOT enable evidence rotation.
        ret_on = client.post("/api/backups/retention", json={"enabled": True})
        assert ret_on.status_code == 200
        assert ret_on.json()["retention_enabled"] is True
        assert ret_on.json()["status"]["evidence_rotation_enabled"] is False
        assert backups.maintenance_is_due(now) is True

        active_maint = run_storage_maintenance(now=now)
        assert active_maint["skipped"] is False
        assert active_maint["operational"]["pruned_jobs"] == 1
        with connect() as con:
            assert con.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 0

        ret_off = client.post("/api/backups/retention", json={"enabled": False})
        assert ret_off.status_code == 200
        assert ret_off.json()["retention_enabled"] is False
        assert backups.maintenance_is_due(now) is False


def test_side_effect_free_backups_and_compaction_only_recovery(
    database, monkeypatch
):
    monkeypatch.setattr(settings, "retention_enabled", True)
    db_path = Path(settings.db)
    with connect() as con:
        assert con.execute("PRAGMA auto_vacuum").fetchone()[0] == 2

    # Inflate DB with ~1.5 MiB of aged terminal job payloads and checkpoint into main DB.
    large_blob = "z" * 16_384
    with transaction() as con:
        for idx in range(90):
            con.execute(
                "INSERT INTO jobs(id, kind, status, result, created_at, finished_at) "
                "VALUES(?, 'refresh', 'complete', ?, '2025-01-01 00:00:00', '2025-01-01 00:01:00')",
                (f"bloat-job-{idx}", large_blob),
            )
    raw = sqlite3.connect(db_path, isolation_level=None)
    raw.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
    raw.close()
    bloated_size = db_path.stat().st_size
    assert bloated_size > 1_200_000

    # 1. create_backup() MUST be completely side-effect-free (deletes zero rows).
    backup = backups.create_backup()
    assert Path(settings.backup_dir, f"{backup['id']}.sqlite3").is_file()
    with connect() as con:
        assert con.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 90

    with TestClient(app, headers=authenticated_headers()) as client:
        # 2. Compact storage MUST NOT run retention or delete any rows!
        noop_compact = client.post("/api/backups/compact", json={})
        assert noop_compact.status_code == 200
        with connect() as con:
            assert con.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 90

        # 3. Once scheduled retention prunes the aged jobs, Compact storage reclaims
        #    the resulting freelist pages online via incremental_vacuum.
        maint = run_storage_maintenance()
        assert maint["operational"]["pruned_jobs"] == 90
        shrunk_compact = client.post("/api/backups/compact", json={})
        assert shrunk_compact.status_code == 200
        shrunk_payload = shrunk_compact.json()
        assert shrunk_payload["migrated_auto_vacuum"] is False
        assert shrunk_payload["reclaimed_bytes"] > 500_000
        assert shrunk_payload["after_bytes"] < bloated_size * 0.6

    # 4. Simulate a legacy database with auto_vacuum=NONE (0) and freelist pages
    #    created by prior deletes, then test guarded one-time VACUUM upgrade.
    raw = sqlite3.connect(db_path, isolation_level=None)
    raw.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
    raw.execute("PRAGMA auto_vacuum=NONE")
    raw.execute("VACUUM")
    assert raw.execute("PRAGMA auto_vacuum").fetchone()[0] == 0
    raw.close()

    with transaction() as con:
        for idx in range(60):
            con.execute(
                "INSERT INTO jobs(id, kind, status, result, created_at, finished_at) "
                "VALUES(?, 'refresh', 'complete', ?, '2025-01-01 00:00:00', '2025-01-01 00:01:00')",
                (f"legacy-bloat-{idx}", large_blob),
            )
    raw = sqlite3.connect(db_path, isolation_level=None)
    raw.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
    raw.close()
    legacy_bloated_size = db_path.stat().st_size

    # Delete the rows first so freelist pages exist; compact_database itself deletes zero rows.
    with transaction() as con:
        con.execute("DELETE FROM jobs")
    raw = sqlite3.connect(db_path, isolation_level=None)
    raw.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
    raw.close()

    DiskUsage = namedtuple("DiskUsage", ["total", "used", "free"])
    real_disk_usage = shutil.disk_usage
    with TestClient(app, headers=authenticated_headers()) as client:
        monkeypatch.setattr(
            shutil,
            "disk_usage",
            lambda _p: DiskUsage(total=100_000_000, used=99_000_000, free=1_000_000),
        )
        blocked = client.post("/api/backups/compact", json={})
        assert blocked.status_code == 400
        assert "free disk space" in blocked.json()["detail"]

        monkeypatch.setattr(shutil, "disk_usage", real_disk_usage)
        compacted = client.post("/api/backups/compact", json={})
        assert compacted.status_code == 200
        payload = compacted.json()
        assert payload["migrated_auto_vacuum"] is True
        assert payload["auto_vacuum_mode"] == "incremental"
        assert payload["reclaimed_bytes"] > 500_000
        assert payload["after_bytes"] < legacy_bloated_size * 0.6

        status = client.get("/api/backups").json()
        assert status["retention_enabled"] is True
        assert status["auto_vacuum_mode"] == "incremental"
        assert status["live_size_bytes"] == payload["after_bytes"]
        assert status["evidence_quota_bytes"] == 2 * 1024 * 1024 * 1024
        assert status["evidence_status"] == "healthy"


def test_migration_43_upgrades_pre_43_database_idempotently(tmp_path: Path, monkeypatch):
    assert OUTCOME_EVIDENCE_INDEX_MIGRATION_VERSION == 43
    assert OUTCOME_EVIDENCE_INDEX_MIGRATION_VERSION in dict(MIGRATIONS)
    assert MIGRATIONS[-1][0] >= OUTCOME_EVIDENCE_INDEX_MIGRATION_VERSION

    db_path = tmp_path / "upgrade-m43.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    monkeypatch.setattr(settings, "backup_dir", "")

    pre_43 = [item for item in MIGRATIONS if item[0] < OUTCOME_EVIDENCE_INDEX_MIGRATION_VERSION]
    expected_indexes = {
        "recommendation_outcomes": {"idx_recommendation_outcomes_event"},
        "recommendation_evidence_outcomes": {
            "idx_recommendation_evidence_outcomes_event_key",
            "idx_recommendation_evidence_outcomes_candidate",
        },
        "recommendation_evidence_exposures": {
            "idx_recommendation_evidence_exposures_candidate",
        },
    }

    with monkeypatch.context() as mp:
        mp.setattr("afterword_engine.database.MIGRATIONS", pre_43)
        initialize(seed_demo=False)

        with connect() as con:
            for table_name, names in expected_indexes.items():
                existing = {
                    str(item["name"])
                    for item in con.execute(f"PRAGMA index_list('{table_name}')").fetchall()
                }
                assert existing.isdisjoint(names)

            con.execute(
                "INSERT INTO sources(id, name, url, kind, enabled) "
                "VALUES(941, 'Outcome Feed', 'https://example.com/outcomes.xml', 'rss', 1)"
            )
            con.execute(
                "INSERT INTO candidates(id, source_id, title, author, status, normalized_key) "
                "VALUES(601, 941, 'Outcome Book One', 'Author One', 'recommended', 'outcome book one|author one'),"
                "(602, 941, 'Outcome Book Two', 'Author Two', 'recommended', 'outcome book two|author two')"
            )
            con.execute(
                "INSERT INTO recommendation_runs(id, policy, policy_version, candidate_count) "
                "VALUES('m43-run-1', 'test', 'v1', 2)"
            )
            imp_one = int(
                con.execute(
                    "INSERT INTO recommendation_impressions("
                    "run_id, candidate_id, rank, score, propensity, presented_at"
                    ") VALUES('m43-run-1', 601, 1, 91.0, 1.0, '2026-11-20T10:00:00Z') RETURNING id"
                ).fetchone()[0]
            )
            imp_two = int(
                con.execute(
                    "INSERT INTO recommendation_impressions("
                    "run_id, candidate_id, rank, score, propensity, presented_at"
                    ") VALUES('m43-run-1', 602, 2, 87.0, 0.8, '2026-11-20T10:00:00Z') RETURNING id"
                ).fetchone()[0]
            )
            ev_one = int(
                con.execute(
                    "INSERT INTO recommendation_events("
                    "event_key, run_id, candidate_id, event_type, source, occurred_at"
                    ") VALUES('feedback:701', 'm43-run-1', 601, 'save', 'ui', '2026-11-20T10:05:00Z') RETURNING id"
                ).fetchone()[0]
            )
            ev_two = int(
                con.execute(
                    "INSERT INTO recommendation_events("
                    "event_key, run_id, candidate_id, event_type, source, occurred_at"
                    ") VALUES('feedback:702', 'm43-run-1', 602, 'reject', 'ui', '2026-11-20T10:06:00Z') RETURNING id"
                ).fetchone()[0]
            )
            con.execute(
                "INSERT INTO recommendation_outcomes("
                "impression_id, event_id, label, label_kind, confidence, attributed_at"
                ") VALUES(?, ?, 1.0, 'explicit_feedback', 0.8, '2026-11-20T10:05:00Z'),"
                "(?, ?, 0.0, 'explicit_feedback', 0.8, '2026-11-20T10:06:00Z')",
                (imp_one, ev_one, imp_two, ev_two),
            )
            con.execute(
                "INSERT INTO recommendation_evidence_exposures("
                "run_id, candidate_id, identity_hash, rank, score, propensity, presented_at, candidate_snapshot_json"
                ") VALUES('m43-run-1', 601, 'hash-601', 1, 91.0, 1.0, '2026-11-20T10:00:00Z', '{\"id\":601}'),"
                "('m43-run-1', 602, 'hash-602', 2, 87.0, 0.8, '2026-11-20T10:00:00Z', '{\"id\":602}')"
            )
            con.execute(
                "INSERT INTO recommendation_evidence_events("
                "event_key, revision, run_id, candidate_id, event_type, source, occurred_at"
                ") VALUES('feedback:701', 1, 'm43-run-1', 601, 'save', 'ui', '2026-11-20T10:05:00Z')"
            )
            con.execute(
                "INSERT INTO recommendation_evidence_outcomes("
                "run_id, event_key, event_revision, candidate_id, rank, score, propensity, "
                "presented_at, label, label_kind, confidence, attributed_at"
                ") VALUES('m43-run-1', 'feedback:701', 1, 601, 1, 91.0, 1.0, "
                "'2026-11-20T10:00:00Z', 1.0, 'explicit_feedback', 0.8, '2026-11-20T10:05:00Z')"
            )
            con.commit()
            before_used_bytes = int(
                con.execute(
                    "SELECT used_bytes FROM recommendation_evidence_budget WHERE id=1"
                ).fetchone()["used_bytes"]
            )
            assert before_used_bytes > 0

    initialize(seed_demo=False)
    initialize(seed_demo=False)

    with connect() as con:
        versions = [
            int(item[0])
            for item in con.execute("SELECT version FROM schema_migrations ORDER BY version").fetchall()
        ]
        assert versions == [version for version, _ in MIGRATIONS]

        for table_name, names in expected_indexes.items():
            existing = {
                str(item["name"])
                for item in con.execute(f"PRAGMA index_list('{table_name}')").fetchall()
            }
            assert names.issubset(existing)

        key_cols = [
            (str(item["name"]), int(item["desc"]))
            for item in con.execute(
                "PRAGMA index_xinfo('idx_recommendation_evidence_outcomes_event_key')"
            ).fetchall()
            if int(item["key"]) == 1
        ]
        assert key_cols == [("event_key", 0), ("event_revision", 1), ("id", 1)]

        after_used_bytes = int(
            con.execute(
                "SELECT used_bytes FROM recommendation_evidence_budget WHERE id=1"
            ).fetchone()["used_bytes"]
        )
        assert after_used_bytes == before_used_bytes

        with pytest.raises(
            sqlite3.IntegrityError, match="recommendation evidence outcomes are immutable"
        ):
            con.execute("UPDATE recommendation_evidence_outcomes SET label=0.0")
        with pytest.raises(
            sqlite3.IntegrityError, match="recommendation evidence exposures are immutable"
        ):
            con.execute("UPDATE recommendation_evidence_exposures SET score=0.0")

        assert int(con.execute("PRAGMA foreign_keys").fetchone()[0]) == 1
        idx_rootpage = int(
            con.execute(
                "SELECT rootpage FROM sqlite_master "
                "WHERE type='index' AND name='idx_recommendation_outcomes_event'"
            ).fetchone()[0]
        )
        fk_opcodes = con.execute(
            "EXPLAIN DELETE FROM recommendation_events WHERE id=?",
            (ev_one,),
        ).fetchall()
        assert any(
            str(op["opcode"]) == "OpenRead" and int(op["p2"]) == idx_rootpage
            for op in fk_opcodes
        )

        con.execute("DELETE FROM recommendation_events WHERE id=?", (ev_one,))
        con.commit()
        remaining_event_ids = [
            int(item["event_id"])
            for item in con.execute(
                "SELECT event_id FROM recommendation_outcomes ORDER BY event_id"
            ).fetchall()
        ]
        assert remaining_event_ids == [ev_two]
        assert con.execute("PRAGMA foreign_key_check").fetchall() == []


def test_outcome_and_exposure_queries_use_migration_43_indexes(database):
    with transaction() as con:
        _source_id, candidate_ids = _seed_source_and_candidates(con)
        cand_a, cand_b = candidate_ids[0], candidate_ids[1]
        con.execute(
            "INSERT INTO recommendation_runs(id, policy, policy_version, candidate_count) "
            "VALUES('plan-run-1', 'test', 'v1', 2)"
        )
        imp_a = int(
            con.execute(
                "INSERT INTO recommendation_impressions("
                "run_id, candidate_id, rank, score, propensity, presented_at"
                ") VALUES('plan-run-1', ?, 1, 92.0, 1.0, '2026-11-21T12:00:00Z') RETURNING id",
                (cand_a,),
            ).fetchone()[0]
        )
        ev_a = int(
            con.execute(
                "INSERT INTO recommendation_events("
                "event_key, run_id, candidate_id, event_type, source, occurred_at"
                ") VALUES('feedback:901', 'plan-run-1', ?, 'save', 'ui', '2026-11-21T12:05:00Z') RETURNING id",
                (cand_a,),
            ).fetchone()[0]
        )
        con.execute(
            "INSERT INTO recommendation_outcomes("
            "impression_id, event_id, label, label_kind, confidence, attributed_at"
            ") VALUES(?, ?, 1.0, 'explicit_feedback', 0.8, '2026-11-21T12:05:00Z')",
            (imp_a, ev_a),
        )
        con.execute(
            "INSERT INTO recommendation_evidence_exposures("
            "run_id, candidate_id, identity_hash, rank, score, propensity, presented_at, candidate_snapshot_json"
            ") VALUES('plan-run-1', ?, 'hash-plan-a', 1, 92.0, 1.0, '2026-11-21T12:00:00Z', '{}')",
            (cand_a,),
        )
        con.execute(
            "INSERT INTO recommendation_evidence_events("
            "event_key, revision, run_id, candidate_id, event_type, source, occurred_at"
            ") VALUES('feedback:901', 1, 'plan-run-1', ?, 'save', 'ui', '2026-11-21T12:05:00Z')",
            (cand_a,),
        )
        con.execute(
            "INSERT INTO recommendation_evidence_outcomes("
            "run_id, event_key, event_revision, candidate_id, rank, score, propensity, "
            "presented_at, label, label_kind, confidence, attributed_at"
            ") VALUES('plan-run-1', 'feedback:901', 1, ?, 1, 92.0, 1.0, "
            "'2026-11-21T12:00:00Z', 1.0, 'explicit_feedback', 0.8, '2026-11-21T12:05:00Z')",
            (cand_a,),
        )

    def _plan_detail(con: sqlite3.Connection, sql: str, params: tuple[object, ...] = ()) -> str:
        plan_rows = con.execute(f"EXPLAIN QUERY PLAN {sql}", params).fetchall()
        return " | ".join(str(item["detail"]) for item in plan_rows)

    with connect() as con:
        # 1. Live outcome existence & superseded read-outcome deletes by event_id (learning.py)
        live_exists_plan = _plan_detail(
            con,
            "SELECT 1 FROM recommendation_outcomes WHERE event_id=? LIMIT 1",
            (ev_a,),
        )
        assert "idx_recommendation_outcomes_event (event_id=?)" in live_exists_plan
        assert "SCAN recommendation_outcomes" not in live_exists_plan

        live_read_delete_plan = _plan_detail(
            con,
            "DELETE FROM recommendation_outcomes "
            "WHERE event_id=? AND label_kind IN ('read','rating_positive','rating_negative')",
            (ev_a,),
        )
        assert "idx_recommendation_outcomes_event (event_id=?)" in live_read_delete_plan
        assert "SCAN recommendation_outcomes" not in live_read_delete_plan

        # 2. Triage/undo live outcome deletes by event_key and by candidate_id (main.py)
        clear_by_key_plan = _plan_detail(
            con,
            "DELETE FROM recommendation_outcomes "
            "WHERE label_kind IN ('explicit_feedback') AND event_id=("
            "SELECT id FROM recommendation_events WHERE event_key=?)",
            ("feedback:901",),
        )
        assert "idx_recommendation_outcomes_event (event_id=?)" in clear_by_key_plan
        assert "SCAN recommendation_outcomes" not in clear_by_key_plan

        clear_by_candidate_plan = _plan_detail(
            con,
            "DELETE FROM recommendation_outcomes "
            "WHERE label_kind IN ('explicit_feedback') AND ("
            "event_id IN (SELECT id FROM recommendation_events WHERE candidate_id=?) "
            "OR impression_id IN (SELECT id FROM recommendation_impressions WHERE candidate_id=?))",
            (cand_a, cand_a),
        )
        assert "idx_recommendation_outcomes_event (event_id=?)" in clear_by_candidate_plan
        assert "SCAN recommendation_outcomes" not in clear_by_candidate_plan

        # 3. Evidence archival & undo prior-outcome lookups (decision_evidence.py & main.py)
        evidence_key_exists_plan = _plan_detail(
            con,
            "SELECT 1 FROM recommendation_evidence_outcomes WHERE event_key=? LIMIT 1",
            ("feedback:901",),
        )
        assert (
            "idx_recommendation_evidence_outcomes_event_key (event_key=?)"
            in evidence_key_exists_plan
        )
        assert "SCAN recommendation_evidence_outcomes" not in evidence_key_exists_plan

        max_revision_plan = _plan_detail(
            con,
            "SELECT MAX("
            "COALESCE((SELECT MAX(revision) FROM recommendation_evidence_events WHERE event_key=?),0),"
            "COALESCE((SELECT MAX(event_revision) FROM recommendation_evidence_outcomes WHERE event_key=?),0)"
            ")+1 AS revision",
            ("feedback:901", "feedback:901"),
        )
        assert (
            "idx_recommendation_evidence_outcomes_event_key (event_key=?)"
            in max_revision_plan
        )
        assert "SCAN recommendation_evidence_outcomes" not in max_revision_plan

        undo_prior_outcome_or_plan = _plan_detail(
            con,
            "SELECT 1 FROM recommendation_evidence_outcomes "
            "WHERE event_key=? OR candidate_id=? LIMIT 1",
            ("feedback:901", cand_b),
        )
        assert "idx_recommendation_evidence_outcomes_event_key" in undo_prior_outcome_or_plan
        assert "idx_recommendation_evidence_outcomes_candidate" in undo_prior_outcome_or_plan
        assert "SCAN recommendation_evidence_outcomes" not in undo_prior_outcome_or_plan

        exposure_candidate_plan = _plan_detail(
            con,
            "SELECT 1 FROM recommendation_evidence_exposures WHERE candidate_id=? LIMIT 1",
            (cand_a,),
        )
        assert (
            "idx_recommendation_evidence_exposures_candidate (candidate_id=?)"
            in exposure_candidate_plan
        )
        assert "SCAN recommendation_evidence_exposures" not in exposure_candidate_plan

        undo_ordered_outcome_plan = _plan_detail(
            con,
            "SELECT run_id,confidence "
            "FROM recommendation_evidence_outcomes "
            "WHERE event_key=? AND label_kind='explicit_feedback' "
            "ORDER BY event_revision DESC, id DESC LIMIT 1",
            ("feedback:901",),
        )
        assert (
            "idx_recommendation_evidence_outcomes_event_key (event_key=?)"
            in undo_ordered_outcome_plan
        )
        assert "USE TEMP B-TREE FOR ORDER BY" not in undo_ordered_outcome_plan
        assert "SCAN recommendation_evidence_outcomes" not in undo_ordered_outcome_plan

        # 4. Outcome evidence retraction by event_key and by candidate_id (decision_evidence.py)
        retract_by_key_plan = _plan_detail(
            con,
            "SELECT DISTINCT o.event_key FROM recommendation_evidence_outcomes o "
            "WHERE o.event_key=? AND o.label_kind IN ('explicit_feedback') AND o.event_revision=MAX("
            "COALESCE((SELECT MAX(o2.event_revision) FROM recommendation_evidence_outcomes o2 "
            "WHERE o2.event_key=o.event_key),0),"
            "COALESCE((SELECT MAX(e.revision) FROM recommendation_evidence_events e "
            "WHERE e.event_key=o.event_key),0)"
            ") ORDER BY o.id",
            ("feedback:901",),
        )
        assert "idx_recommendation_evidence_outcomes_event_key" in retract_by_key_plan
        assert "SCAN o" not in retract_by_key_plan
        assert "SCAN o2" not in retract_by_key_plan

        retract_by_candidate_plan = _plan_detail(
            con,
            "SELECT DISTINCT o.event_key FROM recommendation_evidence_outcomes o "
            "WHERE o.candidate_id=? AND o.label_kind IN ('explicit_feedback') AND o.event_revision=MAX("
            "COALESCE((SELECT MAX(o2.event_revision) FROM recommendation_evidence_outcomes o2 "
            "WHERE o2.event_key=o.event_key),0),"
            "COALESCE((SELECT MAX(e.revision) FROM recommendation_evidence_events e "
            "WHERE e.event_key=o.event_key),0)"
            ") ORDER BY o.id",
            (cand_a,),
        )
        assert "idx_recommendation_evidence_outcomes_candidate (candidate_id=?)" in retract_by_candidate_plan
        assert "idx_recommendation_evidence_outcomes_event_key (event_key=?)" in retract_by_candidate_plan
        assert "SCAN o" not in retract_by_candidate_plan
        assert "SCAN o2" not in retract_by_candidate_plan

        # 5. Reading-history deletion outcome cleanup (main.py)
        history_live_delete_plan = _plan_detail(
            con,
            "DELETE FROM recommendation_outcomes WHERE event_id IN (?, ?)",
            (ev_a, ev_a + 1),
        )
        assert "idx_recommendation_outcomes_event (event_id=?)" in history_live_delete_plan
        assert "SCAN recommendation_outcomes" not in history_live_delete_plan

        history_evidence_delete_plan = _plan_detail(
            con,
            "DELETE FROM recommendation_evidence_outcomes WHERE event_key IN (?, ?)",
            ("feedback:901", "feedback:902"),
        )
        assert (
            "idx_recommendation_evidence_outcomes_event_key (event_key=?)"
            in history_evidence_delete_plan
        )
        assert "SCAN recommendation_evidence_outcomes" not in history_evidence_delete_plan


def test_compact_database_fails_fast_when_profile_backup_lock_held(
    tmp_path: Path, monkeypatch
):
    db_path = tmp_path / "compact-lock-busy.db"
    backup_dir = tmp_path / "backups"
    monkeypatch.setattr(settings, "db", str(db_path))
    monkeypatch.setattr(settings, "backup_dir", str(backup_dir))
    initialize(seed_demo=False)

    entered = threading.Event()
    release = threading.Event()

    def hold_backup_lock() -> None:
        with backups._profile_backup_lock(db_path):
            entered.set()
            release.wait(timeout=5.0)

    holder = threading.Thread(target=hold_backup_lock, daemon=True)
    holder.start()
    assert entered.wait(timeout=2.0)

    sqlite_touched = False
    orig_backups_connect = backups.connect
    orig_sqlite_connect = backups.sqlite3.connect

    def guard_connect(*args, **kwargs):
        nonlocal sqlite_touched
        sqlite_touched = True
        return orig_backups_connect(*args, **kwargs)

    def guard_sqlite_connect(*args, **kwargs):
        nonlocal sqlite_touched
        sqlite_touched = True
        return orig_sqlite_connect(*args, **kwargs)

    try:
        monkeypatch.setattr(backups, "connect", guard_connect)
        monkeypatch.setattr(backups.sqlite3, "connect", guard_sqlite_connect)
        with pytest.raises(
            backups.BackupError, match="backup, restore, or compaction operation"
        ):
            backups.compact_database()
        assert sqlite_touched is False

        monkeypatch.setattr(backups, "connect", orig_backups_connect)
        monkeypatch.setattr(backups.sqlite3, "connect", orig_sqlite_connect)
        with TestClient(app, headers=authenticated_headers()) as client:
            resp = client.post("/api/backups/compact", json={})
            assert resp.status_code == 400
            assert "backup, restore, or compaction operation" in resp.json()["detail"]
    finally:
        release.set()
        holder.join(timeout=2.0)


def test_compact_database_incremental_loop_respects_step_cap(
    tmp_path: Path, monkeypatch
):
    db_path = tmp_path / "compact-step-cap.db"
    backup_dir = tmp_path / "backups"
    monkeypatch.setattr(settings, "db", str(db_path))
    monkeypatch.setattr(settings, "backup_dir", str(backup_dir))
    initialize(seed_demo=False)

    monkeypatch.setattr(backups, "INCREMENTAL_VACUUM_MAX_STEPS", 4)
    step_calls = 0

    def fake_reclaim_step(live_path: Path, *, max_pages: int = backups.INCREMENTAL_VACUUM_STEP_PAGES) -> int:
        nonlocal step_calls
        step_calls += 1
        assert live_path == db_path
        return max_pages

    monkeypatch.setattr(backups, "_reclaim_incremental_pages_step", fake_reclaim_step)

    result = backups.compact_database()
    assert step_calls == 4
    assert result["migrated_auto_vacuum"] is False
    assert result["auto_vacuum_mode"] == "incremental"
    assert isinstance(result["status"], dict)
    assert result["after_bytes"] == result["status"]["live_size_bytes"]


def test_compact_database_stops_between_steps_on_stop_lock_restore_and_delete(
    tmp_path: Path, monkeypatch
):
    db_path = tmp_path / "compact-interrupts.db"
    backup_dir = tmp_path / "backups"
    monkeypatch.setattr(settings, "db", str(db_path))
    monkeypatch.setattr(settings, "backup_dir", str(backup_dir))
    initialize(seed_demo=False)

    monkeypatch.setattr(backups, "INCREMENTAL_VACUUM_MAX_STEPS", 10)
    lock = database_lock(db_path)

    # 1. Stop requested mid-loop
    stop_flag = False
    step_calls = 0
    exclusive_entered = False
    orig_enter = type(lock).__enter__

    def track_enter(self):
        nonlocal exclusive_entered
        if self is lock:
            exclusive_entered = True
        return orig_enter(self)

    def reclaim_then_stop(live_path: Path, *, max_pages: int = backups.INCREMENTAL_VACUUM_STEP_PAGES) -> int:
        nonlocal step_calls, stop_flag
        step_calls += 1
        stop_flag = True
        return max_pages

    monkeypatch.setattr(type(lock), "__enter__", track_enter)
    monkeypatch.setattr(backups, "_reclaim_incremental_pages_step", reclaim_then_stop)
    monkeypatch.setattr(backups, "_backup_stop_requested", lambda _stop=None: stop_flag)

    res = backups.compact_database()
    assert step_calls == 1
    assert exclusive_entered is False
    assert isinstance(res["status"], dict)

    # 2. database_lock.is_locked() becomes True mid-loop
    monkeypatch.setattr(backups, "_backup_stop_requested", lambda _stop=None: False)
    locked_flag = False
    step_calls = 0
    exclusive_entered = False

    def reclaim_then_lock(live_path: Path, *, max_pages: int = backups.INCREMENTAL_VACUUM_STEP_PAGES) -> int:
        nonlocal step_calls, locked_flag
        step_calls += 1
        locked_flag = True
        return max_pages

    monkeypatch.setattr(backups, "_reclaim_incremental_pages_step", reclaim_then_lock)
    monkeypatch.setattr(lock, "is_locked", lambda: locked_flag)

    res = backups.compact_database()
    assert step_calls == 1
    assert exclusive_entered is False
    assert isinstance(res["status"], dict)

    # 3. Restore journal appears mid-loop
    monkeypatch.setattr(lock, "is_locked", lambda: False)
    journal_flag = False
    step_calls = 0
    exclusive_entered = False

    def reclaim_then_journal(live_path: Path, *, max_pages: int = backups.INCREMENTAL_VACUUM_STEP_PAGES) -> int:
        nonlocal step_calls, journal_flag
        step_calls += 1
        journal_flag = True
        return max_pages

    monkeypatch.setattr(backups, "_reclaim_incremental_pages_step", reclaim_then_journal)
    monkeypatch.setattr(backups, "_has_restore_journal", lambda *_a, **_kw: journal_flag)

    res = backups.compact_database()
    assert step_calls == 1
    assert exclusive_entered is False
    assert isinstance(res["status"], dict)

    # 4. Profile deleted mid-loop
    monkeypatch.setattr(backups, "_has_restore_journal", lambda *_a, **_kw: False)
    deleted_flag = False
    step_calls = 0
    exclusive_entered = False

    def reclaim_then_delete(live_path: Path, *, max_pages: int = backups.INCREMENTAL_VACUUM_STEP_PAGES) -> int:
        nonlocal step_calls, deleted_flag
        step_calls += 1
        deleted_flag = True
        return max_pages

    monkeypatch.setattr(backups, "_reclaim_incremental_pages_step", reclaim_then_delete)
    monkeypatch.setattr(backups, "is_database_deleted", lambda _p=None: deleted_flag)

    with pytest.raises(ProfileDeletedError):
        backups.compact_database()
    assert step_calls == 1
    assert exclusive_entered is False


def test_compact_endpoint_computes_backup_status_once(tmp_path: Path, monkeypatch):
    db_path = tmp_path / "compact-status-once.db"
    backup_dir = tmp_path / "backups"
    monkeypatch.setattr(settings, "db", str(db_path))
    monkeypatch.setattr(settings, "backup_dir", str(backup_dir))
    initialize(seed_demo=False)

    orig_backup_status = backups.backup_status
    status_calls = 0

    def counted_backup_status() -> dict:
        nonlocal status_calls
        status_calls += 1
        return orig_backup_status()

    monkeypatch.setattr(backups, "backup_status", counted_backup_status)
    monkeypatch.setattr(main_module, "backup_status", counted_backup_status)

    with TestClient(app, headers=authenticated_headers()) as client:
        resp = client.post("/api/backups/compact", json={})
        assert resp.status_code == 200, resp.text
        payload = resp.json()

    assert status_calls == 1
    assert set(payload.keys()) >= {
        "before_bytes",
        "after_bytes",
        "reclaimed_bytes",
        "migrated_auto_vacuum",
        "auto_vacuum_mode",
        "status",
    }
    assert payload["after_bytes"] == payload["status"]["live_size_bytes"]

