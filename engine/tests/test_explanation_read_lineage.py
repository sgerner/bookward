"""Tests for normalized explanation-read lineage indexing and legacy fallback."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from afterword_engine import database as db_module
from afterword_engine import decision_evidence as de_module
from afterword_engine.config import settings
from afterword_engine.database import (
    EXPLANATION_READ_LINEAGE_INDEX_MIGRATION_VERSION,
    MIGRATIONS,
    connect,
    initialize,
    transaction,
)
from afterword_engine.decision_evidence import (
    build_decision_evidence,
    load_decision_evidence,
    purge_recommendation_evidence,
)
from afterword_engine.embeddings import vector_blob
from afterword_engine.evidence_archive import pack_zlib_payload
from afterword_engine.learning import create_recommendation_run
from afterword_engine.main import _scrub_deleted_read_explanations_in_connection, app
from afterword_engine.ranking import (
    ParsedReadExplanation,
    format_negative_rating_label,
    format_negative_read_explanation,
    format_positive_read_explanation,
    is_read_explanation_backed,
    normalize_explanation_title,
    parse_read_explanation,
)
from afterword_engine.read_profile import (
    NEGATIVE_RATING_MAX,
    POSITIVE_RATING_MIN,
    is_negative_rating,
    is_non_negative_rating,
    is_positive_rating,
    parse_valid_read_rating,
)


def _seed_source_and_candidate(
    con,
    *,
    title: str,
    author: str,
    explanation: list[str],
    normalized_key: str,
    score: float = 82.0,
) -> dict:
    source = con.execute("SELECT id FROM sources LIMIT 1").fetchone()
    if source is None:
        con.execute(
            "INSERT INTO sources(name, url, kind, enabled) VALUES(?, ?, 'web', 1)",
            ("Test Feed", "https://example.test/feed"),
        )
        source_id = int(con.execute("SELECT last_insert_rowid()").fetchone()[0])
    else:
        source_id = int(source["id"])
    con.execute(
        "INSERT INTO candidates("
        "title, author, description, source_id, score, explanation, status, normalized_key"
        ") VALUES(?, ?, ?, ?, ?, ?, 'recommended', ?)",
        (
            title,
            author,
            f"Description for {title}",
            source_id,
            score,
            json.dumps(explanation),
            normalized_key,
        ),
    )
    cid = int(con.execute("SELECT last_insert_rowid()").fetchone()[0])
    con.execute(
        "INSERT OR REPLACE INTO candidate_quality(candidate_id, quality_status, quality_score, flags_json) "
        "VALUES(?, 'accepted', 0.9, '[]')",
        (cid,),
    )
    con.execute(
        "INSERT OR REPLACE INTO embeddings("
        "entity_type, entity_id, backend, model, vector, dimensions, content_hash"
        ") VALUES('candidate', ?, 'local', 'hashing-768', ?, 4, ?)",
        (cid, vector_blob([1.0, 0.0, 0.0, 0.0]), f"hash-{cid}"),
    )
    return {
        "id": cid,
        "title": title,
        "author": author,
        "description": f"Description for {title}",
        "genres": [],
        "score": score,
        "explanation": explanation,
        "status": "recommended",
        "source_id": source_id,
        "source_name": "Test Feed",
        "source_weight": 1.0,
        "propensity": 1.0,
    }


def _seed_read(con, *, title: str, author: str, rating: float | None) -> int:
    con.execute(
        "INSERT INTO reads(title, author, rating, source) VALUES(?, ?, ?, 'manual')",
        (title, author, rating),
    )
    return int(con.execute("SELECT last_insert_rowid()").fetchone()[0])


def _build_evidence(con, items: list[dict]) -> dict:
    vectors = {int(item["id"]): [1.0, 0.0, 0.0, 0.0] for item in items}
    return build_decision_evidence(
        con,
        base_pool=items,
        personalized_pool=items,
        final_pool=items,
        interaction_events=[],
        cached_vectors=vectors,
        embedding_backend="local",
        embedding_model="hashing-768",
        ranking_metadata={"mode": "baseline", "applied": False},
        discovery_slate_metadata={"applied": False},
        request_context={
            "status": "recommended",
            "limit": 10,
            "offset": 0,
            "surface": "discover",
        },
    )


def _insert_legacy_unindexed_run_and_exposure(
    con,
    *,
    run_id: str,
    items: list[dict],
    include_exposures: bool = True,
) -> None:
    now = datetime.now(UTC).isoformat()
    con.execute(
        "INSERT INTO recommendation_runs(id, policy, policy_version, session_id, candidate_count, metadata, created_at) "
        "VALUES(?, 'rating-neighborhood', 'v4', 'legacy-session', ?, '{}', ?)",
        (run_id, len(items), now),
    )
    payload_obj = {
        "schema_version": 2,
        "capture_status": "complete",
        "captured_at": now,
        "request_context": {"status": "recommended", "limit": 10, "offset": 0},
        "policy": {"name": "rating-neighborhood", "version": "v4"},
        "stage_inputs": {"impression_fatigue": {}, "llm_rerank": {}},
        "base_score_provenance": {"candidates": []},
        "pools": {"base": items, "personalized": items, "final": items},
        "interaction_profile": [],
        "vectors": [],
    }
    raw_json = json.dumps(payload_obj, separators=(",", ":")).encode("utf-8")
    packed, sha = pack_zlib_payload(raw_json)
    con.execute(
        "INSERT INTO recommendation_run_evidence("
        "run_id, schema_version, capture_status, reason, captured_at, payload_encoding, "
        "payload, payload_sha256, payload_bytes, vector_count, shelf_evidence_indexed, "
        "explanation_evidence_indexed"
        ") VALUES(?, 2, 'complete', '', ?, 'zlib-json', ?, ?, ?, 0, 1, 0)",
        (run_id, now, packed, sha, len(raw_json)),
    )
    if include_exposures:
        for rank, item in enumerate(items, start=1):
            con.execute(
                "INSERT INTO recommendation_evidence_exposures("
                "run_id, candidate_id, identity_hash, rank, score, propensity, presented_at, "
                "candidate_snapshot_json, snapshot_status, shelf_evidence_indexed, "
                "explanation_evidence_indexed"
                ") VALUES(?, ?, ?, ?, ?, 1.0, ?, ?, 'complete', 1, 0)",
                (
                    run_id,
                    int(item["id"]),
                    f"{int(item['id']):064x}",
                    rank,
                    float(item.get("score") or 80.0),
                    now,
                    json.dumps(item),
                ),
            )


def test_rating_tier_and_explanation_helpers_contract():
    assert POSITIVE_RATING_MIN == 3.5
    assert NEGATIVE_RATING_MAX == 2.5

    assert parse_valid_read_rating(0.25) == 0.25
    assert parse_valid_read_rating(3.5) == 3.5
    assert parse_valid_read_rating(5.0) == 5.0
    assert parse_valid_read_rating(0.0) is None
    assert parse_valid_read_rating(-1.0) is None
    assert parse_valid_read_rating(5.5) is None
    assert parse_valid_read_rating(None) is None
    assert parse_valid_read_rating(True) is None
    assert parse_valid_read_rating(float("nan")) is None
    assert parse_valid_read_rating(float("inf")) is None

    assert is_positive_rating(3.5) is True
    assert is_positive_rating(5.0) is True
    assert is_positive_rating(3.0) is False
    assert is_negative_rating(0.5) is True
    assert is_negative_rating(1.0) is True
    assert is_negative_rating(2.5) is True
    assert is_negative_rating(3.0) is False
    assert is_non_negative_rating(2.5) is False
    assert is_non_negative_rating(3.0) is True
    assert is_non_negative_rating(3.5) is True

    assert format_negative_rating_label(1.0) == "1–2★"
    assert format_negative_rating_label(2.0) == "1–2★"
    assert format_negative_rating_label(0.5) == "0.5★"
    assert format_negative_rating_label(1.5) == "1.5★"
    assert format_negative_rating_label(2.5) == "2.5★"

    quoted_title = 'The "Quoted" \\ Book'
    pos_line = format_positive_read_explanation(quoted_title)
    assert pos_line == f"Closest highly rated title: {quoted_title}"
    parsed_pos = parse_read_explanation(pos_line)
    assert parsed_pos == ParsedReadExplanation(
        polarity="positive",
        title=quoted_title,
        normalized_title=normalize_explanation_title(quoted_title),
        negative_rating_label="",
    )

    for rating, expected_label in [(1.0, "1–2★"), (0.5, "0.5★"), (2.5, "2.5★")]:
        neg_line = format_negative_read_explanation(rating, quoted_title)
        assert neg_line == f"Reduced: similar to a {expected_label} book — {quoted_title}"
        parsed_neg = parse_read_explanation(neg_line)
        assert parsed_neg == ParsedReadExplanation(
            polarity="negative",
            title=quoted_title,
            normalized_title=normalize_explanation_title(quoted_title),
            negative_rating_label=expected_label,
        )

    assert parse_read_explanation("From Test Feed") is None
    assert parse_read_explanation("On your Goodreads to-read shelf") is None
    assert parse_read_explanation("") is None
    assert parse_read_explanation(None) is None

    assert is_read_explanation_backed(
        parsed_pos,
        remaining_positive_titles={normalize_explanation_title(quoted_title)},
        remaining_negative_title_labels=set(),
    ) is True
    parsed_half = parse_read_explanation(format_negative_read_explanation(0.5, "Bitter"))
    assert parsed_half is not None
    assert is_read_explanation_backed(
        parsed_half,
        remaining_positive_titles=set(),
        remaining_negative_title_labels={(normalize_explanation_title("Bitter"), "1–2★")},
    ) is False
    assert is_read_explanation_backed(
        parsed_half,
        remaining_positive_titles=set(),
        remaining_negative_title_labels={(normalize_explanation_title("Bitter"), "0.5★")},
    ) is True


def test_capture_populates_lineage_tables_budget_immutability_and_indexes(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "lineage_capture.db"))
    initialize(seed_demo=False)

    with transaction() as con:
        pos_read_id = _seed_read(con, title="Solaris", author="Stanislaw Lem", rating=4.5)
        neg_read_id = _seed_read(con, title="Bitter Drift", author="A. Author", rating=0.5)
        cand_a = _seed_source_and_candidate(
            con,
            title="Orbit Nine",
            author="Author One",
            explanation=[
                format_positive_read_explanation("Solaris"),
                format_negative_read_explanation(0.5, "Bitter Drift"),
            ],
            normalized_key="orbit-nine|author-one",
        )
        cand_b = _seed_source_and_candidate(
            con,
            title="Meta Tagged",
            author="Author Two",
            explanation=["Closest highly rated title: Custom Meta Title"],
            normalized_key="meta-tagged|author-two",
        )
        cand_b["explanation_reads"] = [
            {
                "read_id": 777,
                "title": "Custom Meta Title",
                "polarity": "positive",
            }
        ]
        ev = _build_evidence(con, [cand_a, cand_b])

    run_id = create_recommendation_run([cand_a, cand_b], decision_evidence=ev)

    with connect() as con:
        run_row = con.execute(
            "SELECT explanation_evidence_indexed FROM recommendation_run_evidence WHERE run_id=?",
            (run_id,),
        ).fetchone()
        assert int(run_row["explanation_evidence_indexed"]) == 1

        exp_indexed = [
            int(r["explanation_evidence_indexed"])
            for r in con.execute(
                "SELECT explanation_evidence_indexed FROM recommendation_evidence_exposures WHERE run_id=?",
                (run_id,),
            ).fetchall()
        ]
        assert exp_indexed == [1, 1]

        run_lineage = {
            (r["read_id"], r["normalized_title"], r["polarity"], r["negative_rating_label"])
            for r in con.execute(
                "SELECT read_id, normalized_title, polarity, negative_rating_label "
                "FROM recommendation_run_explanation_reads WHERE run_id=?",
                (run_id,),
            ).fetchall()
        }
        assert (pos_read_id, "solaris", "positive", "") in run_lineage
        assert (neg_read_id, "bitter drift", "negative", "0.5★") in run_lineage
        assert (None, "custom meta title", "positive", "") in run_lineage

        exp_lineage = {
            (
                int(r["candidate_id"]),
                r["read_id"],
                r["normalized_title"],
                r["polarity"],
                r["negative_rating_label"],
            )
            for r in con.execute(
                "SELECT candidate_id, read_id, normalized_title, polarity, negative_rating_label "
                "FROM recommendation_exposure_explanation_reads WHERE run_id=?",
                (run_id,),
            ).fetchall()
        }
        assert (cand_a["id"], pos_read_id, "solaris", "positive", "") in exp_lineage
        assert (cand_a["id"], neg_read_id, "bitter drift", "negative", "0.5★") in exp_lineage
        assert (cand_b["id"], 777, "custom meta title", "positive", "") in exp_lineage

        # Immutability triggers reject updates on both lineage tables.
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            con.execute(
                "UPDATE recommendation_run_explanation_reads SET normalized_title='tampered' WHERE run_id=?",
                (run_id,),
            )
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            con.execute(
                "UPDATE recommendation_exposure_explanation_reads SET normalized_title='tampered' WHERE run_id=?",
                (run_id,),
            )

        # Verify SQLite uses dedicated indexes for lineage queries and unindexed fallback.
        for sql, params, expected_idx in (
            (
                "SELECT run_id FROM recommendation_run_explanation_reads WHERE read_id = ?",
                (pos_read_id,),
                "idx_recommendation_run_explanation_reads_read_id",
            ),
            (
                "SELECT run_id FROM recommendation_run_explanation_reads WHERE normalized_title = ?",
                ("solaris",),
                "idx_recommendation_run_explanation_reads_title",
            ),
            (
                "SELECT run_id, candidate_id FROM recommendation_exposure_explanation_reads WHERE read_id = ?",
                (pos_read_id,),
                "idx_recommendation_exposure_explanation_reads_read_id",
            ),
            (
                "SELECT run_id, candidate_id FROM recommendation_exposure_explanation_reads WHERE normalized_title = ?",
                ("solaris",),
                "idx_recommendation_exposure_explanation_reads_title",
            ),
            (
                "SELECT run_id FROM recommendation_run_evidence WHERE explanation_evidence_indexed=0 AND capture_status='complete'",
                (),
                "idx_recommendation_run_evidence_explanation_unindexed",
            ),
            (
                "SELECT run_id, candidate_id FROM recommendation_evidence_exposures WHERE explanation_evidence_indexed=0",
                (),
                "idx_recommendation_evidence_exposures_explanation_unindexed",
            ),
        ):
            plan = " ".join(
                str(r[3])
                for r in con.execute(f"EXPLAIN QUERY PLAN {sql}", params).fetchall()
            )
            assert expected_idx in plan, f"Expected {expected_idx} in plan: {plan}"

        # Verify budget accounting includes lineage rows and returns to 0 after full purge.
        used_before = int(
            con.execute(
                "SELECT used_bytes FROM recommendation_evidence_budget WHERE id=1"
            ).fetchone()[0]
        )
        assert used_before > 0

    with transaction() as con:
        purge_recommendation_evidence(con, clear_all_evidence=True)
        used_after = int(
            con.execute(
                "SELECT used_bytes FROM recommendation_evidence_budget WHERE id=1"
            ).fetchone()[0]
        )
        assert used_after == 0


def test_delete_fractional_and_quoted_reads_purges_indexed_and_legacy_without_decompressing_indexed(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "dual_path_purge.db"))
    initialize(seed_demo=False)

    quoted_title = 'The "Quoted" \\ Book'
    with transaction() as con:
        frac_read_id = _seed_read(con, title="Half Star Dislike", author="Author F", rating=0.5)
        two_half_read_id = _seed_read(con, title="Two Half Dislike", author="Author T", rating=2.5)
        quoted_read_id = _seed_read(con, title=quoted_title, author="Author Q", rating=4.5)
        keep_read_id = _seed_read(con, title="Unrelated Anchor", author="Author U", rating=5.0)

        cand_frac = _seed_source_and_candidate(
            con,
            title="Cand Frac",
            author="C1",
            explanation=[format_negative_read_explanation(0.5, "Half Star Dislike")],
            normalized_key="cand-frac|c1",
        )
        cand_two_half = _seed_source_and_candidate(
            con,
            title="Cand Two Half",
            author="C2",
            explanation=[format_negative_read_explanation(2.5, "Two Half Dislike")],
            normalized_key="cand-two-half|c2",
        )
        cand_quoted = _seed_source_and_candidate(
            con,
            title="Cand Quoted",
            author="C3",
            explanation=[format_positive_read_explanation(quoted_title)],
            normalized_key="cand-quoted|c3",
        )
        cand_unrelated = _seed_source_and_candidate(
            con,
            title="Cand Unrelated",
            author="C4",
            explanation=[format_positive_read_explanation("Unrelated Anchor")],
            normalized_key="cand-unrelated|c4",
        )

        # Indexed runs: each includes a tainted candidate AND cand_unrelated in the same run.
        ev_frac = _build_evidence(con, [cand_frac, cand_unrelated])
        ev_two_half = _build_evidence(con, [cand_two_half, cand_unrelated])
        ev_quoted = _build_evidence(con, [cand_quoted, cand_unrelated])
        ev_clean = _build_evidence(con, [cand_unrelated])

    indexed_frac_run = create_recommendation_run([cand_frac, cand_unrelated], decision_evidence=ev_frac)
    indexed_two_half_run = create_recommendation_run(
        [cand_two_half, cand_unrelated], decision_evidence=ev_two_half
    )
    indexed_quoted_run = create_recommendation_run(
        [cand_quoted, cand_unrelated], decision_evidence=ev_quoted
    )
    indexed_clean_run = create_recommendation_run([cand_unrelated], decision_evidence=ev_clean)

    # First verify indexed-only purge does NOT decompress ANY recommendation_run_evidence payload.
    decompress_calls: list[int] = []
    original_read_zlib = de_module.read_zlib_json_mapping

    def _spy_read_zlib(encoding, payload):
        decompress_calls.append(len(payload or b""))
        return original_read_zlib(encoding, payload)

    monkeypatch.setattr(de_module, "read_zlib_json_mapping", _spy_read_zlib)

    with transaction() as con:
        purge_recommendation_evidence(con, read_ids=[frac_read_id], preserve_runs=True)
        con.execute("DELETE FROM reads WHERE id=?", (frac_read_id,))

    assert decompress_calls == [], "Purging indexed archive must not decompress indexed run payloads"

    with connect() as con:
        # Run row preserved, run evidence purged, tainted exposure deleted, unrelated exposure kept!
        assert (
            con.execute(
                "SELECT 1 FROM recommendation_runs WHERE id=?", (indexed_frac_run,)
            ).fetchone()
            is not None
        )
        assert load_decision_evidence(con, indexed_frac_run) is None
        assert (
            con.execute(
                "SELECT 1 FROM recommendation_evidence_exposures WHERE run_id=? AND candidate_id=?",
                (indexed_frac_run, cand_frac["id"]),
            ).fetchone()
            is None
        )
        assert (
            con.execute(
                "SELECT 1 FROM recommendation_evidence_exposures WHERE run_id=? AND candidate_id=?",
                (indexed_frac_run, cand_unrelated["id"]),
            ).fetchone()
            is not None
        )
        assert load_decision_evidence(con, indexed_clean_run) is not None

    # Now add legacy unindexed runs & exposures (explanation_evidence_indexed=0) and purge 2.5★ and quoted reads.
    legacy_two_half_run = "legacy-two-half-run"
    legacy_quoted_run = "legacy-quoted-run"
    legacy_payload_only_run = "legacy-payload-only-run"
    with transaction() as con:
        _insert_legacy_unindexed_run_and_exposure(
            con, run_id=legacy_two_half_run, items=[cand_two_half, cand_unrelated]
        )
        _insert_legacy_unindexed_run_and_exposure(
            con, run_id=legacy_quoted_run, items=[cand_quoted, cand_unrelated]
        )
        _insert_legacy_unindexed_run_and_exposure(
            con,
            run_id=legacy_payload_only_run,
            items=[cand_quoted, cand_unrelated],
            include_exposures=False,
        )

    decompress_calls.clear()
    with transaction() as con:
        purge_recommendation_evidence(
            con, read_ids=[two_half_read_id, quoted_read_id], preserve_runs=True
        )
        _scrub_deleted_read_explanations_in_connection(
            con,
            {"title": "Two Half Dislike", "author": "Author T"},
            [{"title": "Unrelated Anchor", "author": "Author U", "rating": 5.0}],
        )
        _scrub_deleted_read_explanations_in_connection(
            con,
            {"title": quoted_title, "author": "Author Q"},
            [{"title": "Unrelated Anchor", "author": "Author U", "rating": 5.0}],
        )
        con.execute(
            "DELETE FROM reads WHERE id IN (?, ?)", (two_half_read_id, quoted_read_id)
        )

    # Indexed runs were never decompressed; only the single unindexed payload-only run needed decompression.
    assert len(decompress_calls) == 1

    with connect() as con:
        assert load_decision_evidence(con, legacy_payload_only_run) is None
        for purged_run, tainted_cid in (
            (indexed_two_half_run, cand_two_half["id"]),
            (legacy_two_half_run, cand_two_half["id"]),
            (indexed_quoted_run, cand_quoted["id"]),
            (legacy_quoted_run, cand_quoted["id"]),
        ):
            assert (
                con.execute(
                    "SELECT 1 FROM recommendation_runs WHERE id=?", (purged_run,)
                ).fetchone()
                is not None
            )
            assert load_decision_evidence(con, purged_run) is None
            assert (
                con.execute(
                    "SELECT 1 FROM recommendation_evidence_exposures WHERE run_id=? AND candidate_id=?",
                    (purged_run, tainted_cid),
                ).fetchone()
                is None
            )
            assert (
                con.execute(
                    "SELECT 1 FROM recommendation_evidence_exposures WHERE run_id=? AND candidate_id=?",
                    (purged_run, cand_unrelated["id"]),
                ).fetchone()
                is not None
            )
        assert load_decision_evidence(con, indexed_clean_run) is not None
        assert (
            json.loads(
                con.execute(
                    "SELECT explanation FROM candidates WHERE id=?", (cand_two_half["id"],)
                ).fetchone()[0]
            )
            == []
        )
        assert (
            json.loads(
                con.execute(
                    "SELECT explanation FROM candidates WHERE id=?", (cand_quoted["id"],)
                ).fetchone()[0]
            )
            == []
        )
        assert json.loads(
            con.execute(
                "SELECT explanation FROM candidates WHERE id=?", (cand_unrelated["id"],)
            ).fetchone()[0]
        ) == [format_positive_read_explanation("Unrelated Anchor")]
        assert (
            con.execute("SELECT 1 FROM reads WHERE id=?", (keep_read_id,)).fetchone()
            is not None
        )


def test_remaining_three_half_star_and_negative_label_backing_semantics(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "backing_semantics.db"))
    initialize(seed_demo=False)

    with transaction() as con:
        pos_5_id = _seed_read(con, title="Dune", author="Frank Herbert", rating=5.0)
        pos_35_id = _seed_read(con, title="Dune", author="Frank Herbert (Deluxe)", rating=3.5)

        neg_05_id = _seed_read(con, title="Bitter Moon", author="Author A", rating=0.5)
        neg_20_id = _seed_read(con, title="Bitter Moon", author="Author B", rating=2.0)

        neg_25_a = _seed_read(con, title="Gray Sky", author="Author C", rating=2.5)
        neg_25_b = _seed_read(con, title="Gray Sky", author="Author D", rating=2.5)

        cand_pos = _seed_source_and_candidate(
            con,
            title="Desert Heir",
            author="Author 1",
            explanation=[format_positive_read_explanation("Dune")],
            normalized_key="desert-heir|author-1",
        )
        cand_neg_05 = _seed_source_and_candidate(
            con,
            title="Dark Orbit",
            author="Author 2",
            explanation=[format_negative_read_explanation(0.5, "Bitter Moon")],
            normalized_key="dark-orbit|author-2",
        )
        cand_neg_12 = _seed_source_and_candidate(
            con,
            title="Dim Orbit",
            author="Author 3",
            explanation=[format_negative_read_explanation(2.0, "Bitter Moon")],
            normalized_key="dim-orbit|author-3",
        )
        cand_neg_25 = _seed_source_and_candidate(
            con,
            title="Cloud Drift",
            author="Author 4",
            explanation=[format_negative_read_explanation(2.5, "Gray Sky")],
            normalized_key="cloud-drift|author-4",
        )

        ev_pos = _build_evidence(con, [cand_pos])
        ev_neg_05 = _build_evidence(con, [cand_neg_05])
        ev_neg_12 = _build_evidence(con, [cand_neg_12])
        ev_neg_25 = _build_evidence(con, [cand_neg_25])

    run_pos = create_recommendation_run([cand_pos], decision_evidence=ev_pos)
    run_neg_05 = create_recommendation_run([cand_neg_05], decision_evidence=ev_neg_05)
    run_neg_12 = create_recommendation_run([cand_neg_12], decision_evidence=ev_neg_12)
    run_neg_25 = create_recommendation_run([cand_neg_25], decision_evidence=ev_neg_25)

    # 1. Deleting 5.0★ "Dune" while 3.5★ "Dune" remains preserves run, exposure, and live candidate explanation.
    with transaction() as con:
        purge_recommendation_evidence(con, read_ids=[pos_5_id], preserve_runs=True)
        _scrub_deleted_read_explanations_in_connection(
            con,
            {"title": "Dune", "author": "Frank Herbert"},
            [{"title": "Dune", "author": "Frank Herbert (Deluxe)", "rating": 3.5}],
        )
        con.execute("DELETE FROM reads WHERE id=?", (pos_5_id,))

    with connect() as con:
        assert load_decision_evidence(con, run_pos) is not None
        assert (
            con.execute(
                "SELECT 1 FROM recommendation_evidence_exposures WHERE run_id=? AND candidate_id=?",
                (run_pos, cand_pos["id"]),
            ).fetchone()
            is not None
        )
        assert json.loads(
            con.execute(
                "SELECT explanation FROM candidates WHERE id=?", (cand_pos["id"],)
            ).fetchone()[0]
        ) == [format_positive_read_explanation("Dune")]
        assert con.execute("SELECT 1 FROM reads WHERE id=?", (pos_35_id,)).fetchone() is not None

    # 2. Deleting 0.5★ "Bitter Moon" when only 2.0★ "Bitter Moon" remains purges 0.5★ citation
    #    but preserves 1–2★ citation!
    with transaction() as con:
        purge_recommendation_evidence(con, read_ids=[neg_05_id], preserve_runs=True)
        _scrub_deleted_read_explanations_in_connection(
            con,
            {"title": "Bitter Moon", "author": "Author A"},
            [{"title": "Bitter Moon", "author": "Author B", "rating": 2.0}],
        )
        con.execute("DELETE FROM reads WHERE id=?", (neg_05_id,))

    with connect() as con:
        assert load_decision_evidence(con, run_neg_05) is None
        assert (
            con.execute(
                "SELECT 1 FROM recommendation_evidence_exposures WHERE run_id=? AND candidate_id=?",
                (run_neg_05, cand_neg_05["id"]),
            ).fetchone()
            is None
        )
        assert (
            json.loads(
                con.execute(
                    "SELECT explanation FROM candidates WHERE id=?", (cand_neg_05["id"],)
                ).fetchone()[0]
            )
            == []
        )
        assert load_decision_evidence(con, run_neg_12) is not None
        assert json.loads(
            con.execute(
                "SELECT explanation FROM candidates WHERE id=?", (cand_neg_12["id"],)
            ).fetchone()[0]
        ) == [format_negative_read_explanation(2.0, "Bitter Moon")]
        assert con.execute("SELECT 1 FROM reads WHERE id=?", (neg_20_id,)).fetchone() is not None

    # 3. Deleting first 2.5★ "Gray Sky" keeps 2.5★ citation; deleting second purges it.
    with transaction() as con:
        purge_recommendation_evidence(con, read_ids=[neg_25_a], preserve_runs=True)
        con.execute("DELETE FROM reads WHERE id=?", (neg_25_a,))

    with connect() as con:
        assert load_decision_evidence(con, run_neg_25) is not None
        assert (
            con.execute(
                "SELECT 1 FROM recommendation_evidence_exposures WHERE run_id=? AND candidate_id=?",
                (run_neg_25, cand_neg_25["id"]),
            ).fetchone()
            is not None
        )

    with transaction() as con:
        purge_recommendation_evidence(con, read_ids=[neg_25_b], preserve_runs=True)
        con.execute("DELETE FROM reads WHERE id=?", (neg_25_b,))

    with connect() as con:
        assert load_decision_evidence(con, run_neg_25) is None
        assert (
            con.execute(
                "SELECT 1 FROM recommendation_evidence_exposures WHERE run_id=? AND candidate_id=?",
                (run_neg_25, cand_neg_25["id"]),
            ).fetchone()
            is None
        )


def test_upgrade_from_pre_migration_45_and_backward_compatibility(tmp_path, monkeypatch):
    db_path = tmp_path / "upgrade_migration_45.db"
    monkeypatch.setattr(settings, "db", str(db_path))

    full_migrations = list(MIGRATIONS)
    pre_migrations = [
        item for item in full_migrations if item[0] < EXPLANATION_READ_LINEAGE_INDEX_MIGRATION_VERSION
    ]
    monkeypatch.setattr(db_module, "MIGRATIONS", pre_migrations)
    initialize(seed_demo=False)

    with transaction() as con:
        read_id = _seed_read(con, title='Pre "Upgrade" Read', author="Author Old", rating=2.5)
        cand = _seed_source_and_candidate(
            con,
            title="Legacy Cand",
            author="Author L",
            explanation=[format_negative_read_explanation(2.5, 'Pre "Upgrade" Read')],
            normalized_key="legacy-cand|author-l",
        )
        ev_pre = _build_evidence(con, [cand])

    pre_run_id = create_recommendation_run([cand], decision_evidence=ev_pre)

    # Confirm pre-migration schema lacks the new tables/columns yet capture succeeded cleanly.
    with connect() as con:
        tables = {
            r[0]
            for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        assert "recommendation_run_explanation_reads" not in tables
        assert "recommendation_exposure_explanation_reads" not in tables
        assert load_decision_evidence(con, pre_run_id) is not None

    # Upgrade to migration 45.
    monkeypatch.setattr(db_module, "MIGRATIONS", full_migrations)
    initialize(seed_demo=False)

    with connect() as con:
        # Pre-existing rows remain unindexed (0) with no offline backfill.
        assert (
            int(
                con.execute(
                    "SELECT explanation_evidence_indexed FROM recommendation_run_evidence WHERE run_id=?",
                    (pre_run_id,),
                ).fetchone()[0]
            )
            == 0
        )
        assert (
            int(
                con.execute(
                    "SELECT explanation_evidence_indexed FROM recommendation_evidence_exposures WHERE run_id=? AND candidate_id=?",
                    (pre_run_id, cand["id"]),
                ).fetchone()[0]
            )
            == 0
        )

    # Re-applying migration 45 on an already-migrated DB is idempotent.
    with transaction() as con:
        con.execute(
            "DELETE FROM schema_migrations WHERE version=?",
            (EXPLANATION_READ_LINEAGE_INDEX_MIGRATION_VERSION,),
        )
    initialize(seed_demo=False)

    # Capture a new post-migration run referencing the same read.
    with connect() as con:
        ev_post = _build_evidence(con, [cand])
    post_run_id = create_recommendation_run([cand], decision_evidence=ev_post)

    with connect() as con:
        assert (
            int(
                con.execute(
                    "SELECT explanation_evidence_indexed FROM recommendation_run_evidence WHERE run_id=?",
                    (post_run_id,),
                ).fetchone()[0]
            )
            == 1
        )
        assert (
            int(
                con.execute(
                    "SELECT explanation_evidence_indexed FROM recommendation_evidence_exposures WHERE run_id=? AND candidate_id=?",
                    (post_run_id, cand["id"]),
                ).fetchone()[0]
            )
            == 1
        )

    # Deleting the read purges BOTH the pre-migration legacy run/exposure and the post-migration indexed run/exposure.
    with transaction() as con:
        purge_recommendation_evidence(con, read_ids=[read_id], preserve_runs=True)
        con.execute("DELETE FROM reads WHERE id=?", (read_id,))

    with connect() as con:
        assert load_decision_evidence(con, pre_run_id) is None
        assert load_decision_evidence(con, post_run_id) is None
        assert (
            con.execute(
                "SELECT COUNT(*) FROM recommendation_evidence_exposures WHERE run_id IN (?, ?)",
                (pre_run_id, post_run_id),
            ).fetchone()[0]
            == 0
        )


def test_delete_reading_history_endpoint_end_to_end(tmp_path, monkeypatch):
    from auth_helpers import authenticated_headers

    monkeypatch.setattr(settings, "db", str(tmp_path / "e2e_delete.db"))
    initialize(seed_demo=False)
    headers = authenticated_headers()

    quoted_title = 'Say "Yes" \\ Now'
    with transaction() as con:
        quoted_id = _seed_read(con, title=quoted_title, author="Author E", rating=2.5)
        backed_5_id = _seed_read(con, title="Backed Classic", author="Author B1", rating=5.0)
        _seed_read(con, title="Backed Classic", author="Author B2", rating=3.5)

        cand_quoted = _seed_source_and_candidate(
            con,
            title="Quoted Target",
            author="Author T1",
            explanation=[format_negative_read_explanation(2.5, quoted_title)],
            normalized_key="quoted-target|author-t1",
        )
        cand_backed = _seed_source_and_candidate(
            con,
            title="Backed Target",
            author="Author T2",
            explanation=[format_positive_read_explanation("Backed Classic")],
            normalized_key="backed-target|author-t2",
        )
        ev_mixed = _build_evidence(con, [cand_quoted, cand_backed])

    run_mixed = create_recommendation_run([cand_quoted, cand_backed], decision_evidence=ev_mixed)

    with TestClient(app, headers=headers) as client:
        # Deleting the 5.0★ read backed by a 3.5★ read preserves run, exposure, and live candidate explanation.
        resp_backed = client.delete(f"/api/reading-history/{backed_5_id}")
        assert resp_backed.status_code == 200
        with connect() as con:
            assert load_decision_evidence(con, run_mixed) is not None
            assert (
                con.execute(
                    "SELECT 1 FROM recommendation_evidence_exposures WHERE run_id=? AND candidate_id=?",
                    (run_mixed, cand_backed["id"]),
                ).fetchone()
                is not None
            )
            assert json.loads(
                con.execute(
                    "SELECT explanation FROM candidates WHERE id=?", (cand_backed["id"],)
                ).fetchone()[0]
            ) == [format_positive_read_explanation("Backed Classic")]

        # Deleting the 2.5★ quoted-title read purges the run snapshot, tainted exposure, and live explanation,
        # while keeping recommendation_runs and cand_backed's exposure intact.
        resp_quoted = client.delete(f"/api/reading-history/{quoted_id}")
        assert resp_quoted.status_code == 200
        with connect() as con:
            assert (
                con.execute(
                    "SELECT 1 FROM recommendation_runs WHERE id=?", (run_mixed,)
                ).fetchone()
                is not None
            )
            assert load_decision_evidence(con, run_mixed) is None
            assert (
                con.execute(
                    "SELECT 1 FROM recommendation_evidence_exposures WHERE run_id=? AND candidate_id=?",
                    (run_mixed, cand_quoted["id"]),
                ).fetchone()
                is None
            )
            assert (
                con.execute(
                    "SELECT 1 FROM recommendation_evidence_exposures WHERE run_id=? AND candidate_id=?",
                    (run_mixed, cand_backed["id"]),
                ).fetchone()
                is not None
            )
            assert (
                json.loads(
                    con.execute(
                        "SELECT explanation FROM candidates WHERE id=?", (cand_quoted["id"],)
                    ).fetchone()[0]
                )
                == []
            )


def _seed_read_with_exclusion(
    con,
    *,
    title: str,
    author: str,
    rating: float | None,
    excluded: bool = False,
) -> int:
    con.execute(
        "INSERT INTO reads(title, author, rating, source, exclude_from_recommendations) "
        "VALUES(?, ?, ?, 'manual', ?)",
        (title, author, rating, int(excluded)),
    )
    return int(con.execute("SELECT last_insert_rowid()").fetchone()[0])


def _recommendation_explanations_by_id(client: TestClient) -> dict[int, list[str]]:
    resp = client.get("/api/recommendations?status=recommended&limit=100")
    assert resp.status_code == 200
    payload = resp.json()
    items = payload["items"] if isinstance(payload, dict) else payload
    return {int(item["id"]): list(item.get("explanation") or []) for item in items}


def test_scrub_helper_ignores_excluded_reads_and_validates_author_reasons(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "scrub_helper_author.db"))
    initialize(seed_demo=False)

    with transaction() as con:
        cand_excluded_sibling = _seed_source_and_candidate(
            con,
            title="Orbit One",
            author="Author Excl",
            explanation=[
                format_positive_read_explanation("Excl Title"),
                "You rated a book by this author highly",
                "From Test Feed",
            ],
            normalized_key="orbit-one|author-excl",
        )
        cand_mixed_to_pos = _seed_source_and_candidate(
            con,
            title="Orbit Two",
            author="Author MixedToPos",
            explanation=[
                "This author has mixed ratings in your reading history",
                "You rated a book by this author highly",
                "From Test Feed",
            ],
            normalized_key="orbit-two|author-mixedtopos",
        )
        cand_pos_to_mixed = _seed_source_and_candidate(
            con,
            title="Orbit Three",
            author="Author PosToMixed",
            explanation=[
                "You rated a book by this author highly",
                "This author has mixed ratings in your reading history",
                "From Test Feed",
            ],
            normalized_key="orbit-three|author-postomixed",
        )
        cand_plural_to_singular = _seed_source_and_candidate(
            con,
            title="Orbit Four",
            author="Author Neg",
            explanation=[
                "Reduced: you rated books by this author poorly",
                "Reduced: you rated a book by this author poorly",
                "From Test Feed",
            ],
            normalized_key="orbit-four|author-neg",
        )
        cand_neg_zero_delta = _seed_source_and_candidate(
            con,
            title="Orbit Five",
            author="Author ZeroDelta",
            explanation=[
                "Reduced: you rated a book by this author poorly",
                "From Test Feed",
            ],
            normalized_key="orbit-five|author-zerodelta",
        )
        cand_neutral = _seed_source_and_candidate(
            con,
            title="Orbit Six",
            author="Author Neutral",
            explanation=[
                "You rated a book by this author highly",
                "Reduced: you rated a book by this author poorly",
                "From Test Feed",
            ],
            normalized_key="orbit-six|author-neutral",
        )

        # 1. Excluded sibling read does not keep title or author reasons backed.
        _scrub_deleted_read_explanations_in_connection(
            con,
            {"title": "Excl Title", "author": "Author Excl"},
            [
                {
                    "title": "Excl Title",
                    "author": "Author Excl",
                    "rating": 5.0,
                    "exclude_from_recommendations": 1,
                }
            ],
        )

        # 2. Only a positive active read remains: mixed is scrubbed, positive is kept.
        _scrub_deleted_read_explanations_in_connection(
            con,
            {"title": "Low Book", "author": "Author MixedToPos"},
            [{"title": "High Book", "author": "Author MixedToPos", "rating": 5.0}],
        )

        # 3. Both positive and negative active reads remain: positive is scrubbed, mixed is kept.
        _scrub_deleted_read_explanations_in_connection(
            con,
            {"title": "Other Book", "author": "Author PosToMixed"},
            [
                {"title": "High Book", "author": "Author PosToMixed", "rating": 5.0},
                {"title": "Low Book", "author": "Author PosToMixed", "rating": 1.0},
            ],
        )

        # 4. Single negative active read remains with higher global mean: plural is scrubbed, singular is kept.
        _scrub_deleted_read_explanations_in_connection(
            con,
            {"title": "Bad Book 2", "author": "Author Neg"},
            [
                {"title": "Bad Book 1", "author": "Author Neg", "rating": 1.0},
                {"title": "Anchor Great", "author": "Author Anchor", "rating": 5.0},
            ],
        )

        # 5. Single negative active read is the only rated read (author_delta == 0): singular is scrubbed.
        _scrub_deleted_read_explanations_in_connection(
            con,
            {"title": "Solo Bad 2", "author": "Author ZeroDelta"},
            [{"title": "Solo Bad 1", "author": "Author ZeroDelta", "rating": 1.0}],
        )

        # 6. Only a neutral 3★ active read remains: all author reasons are scrubbed.
        _scrub_deleted_read_explanations_in_connection(
            con,
            {"title": "Old Fav", "author": "Author Neutral"},
            [{"title": "Mid Book", "author": "Author Neutral", "rating": 3.0}],
        )

    with connect() as con:
        def _expl(cid: int) -> list[str]:
            return json.loads(
                con.execute(
                    "SELECT explanation FROM candidates WHERE id=?", (cid,)
                ).fetchone()[0]
            )

        assert _expl(cand_excluded_sibling["id"]) == ["From Test Feed"]
        assert _expl(cand_mixed_to_pos["id"]) == [
            "You rated a book by this author highly",
            "From Test Feed",
        ]
        assert _expl(cand_pos_to_mixed["id"]) == [
            "This author has mixed ratings in your reading history",
            "From Test Feed",
        ]
        assert _expl(cand_plural_to_singular["id"]) == [
            "Reduced: you rated a book by this author poorly",
            "From Test Feed",
        ]
        assert _expl(cand_neg_zero_delta["id"]) == ["From Test Feed"]
        assert _expl(cand_neutral["id"]) == ["From Test Feed"]


def test_single_exclusion_and_v1_update_scrub_stale_explanations(tmp_path, monkeypatch):
    from afterword_engine import profiles
    from auth_helpers import authenticated_headers

    monkeypatch.setattr(settings, "db", str(tmp_path / "single_excl_scrub.db"))
    initialize(seed_demo=False)
    headers = authenticated_headers()
    v1_token = profiles.create_profile_api_token(
        "legacy", "scrub-v1-test", scope="read_write"
    )["token"]

    with transaction() as con:
        solo_id = _seed_read_with_exclusion(
            con, title="Solo Gem", author="Solo Author", rating=5.0
        )
        shared_id = _seed_read_with_exclusion(
            con, title="Shared Epic", author="Shared Author", rating=5.0
        )
        _seed_read_with_exclusion(
            con, title="Shared Epic", author="Shared Author (Edition)", rating=4.0
        )
        _seed_read_with_exclusion(
            con, title="Shared Followup", author="Shared Author", rating=4.5
        )
        v1_id = _seed_read_with_exclusion(
            con, title="V1 Favorite", author="V1 Author", rating=5.0
        )

        cand_solo = _seed_source_and_candidate(
            con,
            title="Solo Rec",
            author="Solo Author",
            explanation=[
                format_positive_read_explanation("Solo Gem"),
                "You rated a book by this author highly",
                "From Test Feed",
            ],
            normalized_key="solo-rec|solo-author",
        )
        cand_shared = _seed_source_and_candidate(
            con,
            title="Shared Rec",
            author="Shared Author",
            explanation=[
                format_positive_read_explanation("Shared Epic"),
                "You rated a book by this author highly",
                "From Test Feed",
            ],
            normalized_key="shared-rec|shared-author",
        )
        cand_v1 = _seed_source_and_candidate(
            con,
            title="V1 Rec",
            author="V1 Author",
            explanation=[
                format_positive_read_explanation("V1 Favorite"),
                "You rated a book by this author highly",
                "From Test Feed",
            ],
            normalized_key="v1-rec|v1-author",
        )

    with TestClient(app, headers=headers) as client:
        resp_solo = client.put(
            f"/api/reading-history/{solo_id}",
            json={"exclude_from_recommendations": True},
        )
        assert resp_solo.status_code == 200
        assert resp_solo.json()["job_id"] is not None

        resp_shared = client.put(
            f"/api/reading-history/{shared_id}",
            json={"exclude_from_recommendations": True},
        )
        assert resp_shared.status_code == 200
        assert resp_shared.json()["job_id"] is not None

        resp_v1 = client.put(
            f"/api/v1/reading-history/{v1_id}",
            json={"exclude_from_recommendations": True},
            headers={"Authorization": f"Bearer {v1_token}"},
        )
        assert resp_v1.status_code == 200
        assert resp_v1.json()["job_id"] is not None

        explanations = _recommendation_explanations_by_id(client)
        assert explanations[cand_solo["id"]] == ["From Test Feed"]
        assert explanations[cand_shared["id"]] == [
            format_positive_read_explanation("Shared Epic"),
            "You rated a book by this author highly",
            "From Test Feed",
        ]
        assert explanations[cand_v1["id"]] == ["From Test Feed"]


def test_rating_edits_scrub_stale_explanations(tmp_path, monkeypatch):
    from auth_helpers import authenticated_headers

    monkeypatch.setattr(settings, "db", str(tmp_path / "rating_edits_scrub.db"))
    initialize(seed_demo=False)
    headers = authenticated_headers()

    with transaction() as con:
        _seed_read_with_exclusion(
            con, title="Anchor Five", author="Anchor Author", rating=5.0
        )
        r_5_to_1 = _seed_read_with_exclusion(
            con, title="Drop To One", author="Author One", rating=5.0
        )
        r_5_to_3 = _seed_read_with_exclusion(
            con, title="Drop To Three", author="Author Three", rating=5.0
        )
        r_5_to_null = _seed_read_with_exclusion(
            con, title="Drop To Null", author="Author Null", rating=5.0
        )
        r_1_to_5 = _seed_read_with_exclusion(
            con, title="Rise To Five", author="Author Rise", rating=1.0
        )
        r_mixed_drop = _seed_read_with_exclusion(
            con, title="Mixed Drop", author="Author Mixed", rating=5.0
        )
        _seed_read_with_exclusion(
            con, title="Mixed Stay", author="Author Mixed", rating=5.0
        )

        cand_1 = _seed_source_and_candidate(
            con,
            title="Rec One",
            author="Author One",
            explanation=[
                format_positive_read_explanation("Drop To One"),
                "You rated a book by this author highly",
                "From Test Feed",
            ],
            normalized_key="rec-one|author-one",
        )
        cand_3 = _seed_source_and_candidate(
            con,
            title="Rec Three",
            author="Author Three",
            explanation=[
                format_positive_read_explanation("Drop To Three"),
                "You rated a book by this author highly",
                "From Test Feed",
            ],
            normalized_key="rec-three|author-three",
        )
        cand_null = _seed_source_and_candidate(
            con,
            title="Rec Null",
            author="Author Null",
            explanation=[
                format_positive_read_explanation("Drop To Null"),
                "You rated a book by this author highly",
                "From Test Feed",
            ],
            normalized_key="rec-null|author-null",
        )
        cand_rise = _seed_source_and_candidate(
            con,
            title="Rec Rise",
            author="Author Rise",
            explanation=[
                format_negative_read_explanation(1.0, "Rise To Five"),
                "Reduced: you rated a book by this author poorly",
                "From Test Feed",
            ],
            normalized_key="rec-rise|author-rise",
        )
        cand_mixed_pos = _seed_source_and_candidate(
            con,
            title="Rec Mixed Pos",
            author="Author Mixed",
            explanation=[
                "You rated a book by this author highly",
                "This author has mixed ratings in your reading history",
                "From Test Feed",
            ],
            normalized_key="rec-mixed-pos|author-mixed",
        )

    with TestClient(app, headers=headers) as client:
        assert client.put(f"/api/reading-history/{r_5_to_1}", json={"rating": 1}).status_code == 200
        assert client.put(f"/api/reading-history/{r_5_to_3}", json={"rating": 3}).status_code == 200
        assert client.put(f"/api/reading-history/{r_5_to_null}", json={"rating": None}).status_code == 200
        assert client.put(f"/api/reading-history/{r_1_to_5}", json={"rating": 5}).status_code == 200
        assert client.put(f"/api/reading-history/{r_mixed_drop}", json={"rating": 1}).status_code == 200

        explanations = _recommendation_explanations_by_id(client)
        assert explanations[cand_1["id"]] == ["From Test Feed"]
        assert explanations[cand_3["id"]] == ["From Test Feed"]
        assert explanations[cand_null["id"]] == ["From Test Feed"]
        assert explanations[cand_rise["id"]] == ["From Test Feed"]
        assert explanations[cand_mixed_pos["id"]] == [
            "From Test Feed",
            "This author has mixed ratings in your reading history",
        ]


def test_bulk_exclusion_and_restore_items_scrub_stale_explanations(
    tmp_path, monkeypatch
):
    from auth_helpers import authenticated_headers

    monkeypatch.setattr(settings, "db", str(tmp_path / "bulk_excl_scrub.db"))
    initialize(seed_demo=False)
    headers = authenticated_headers()

    with transaction() as con:
        r_bulk = _seed_read_with_exclusion(
            con, title="Bulk Book One", author="Bulk Author One", rating=5.0
        )
        r_restore = _seed_read_with_exclusion(
            con, title="Bulk Book Two", author="Bulk Author Two", rating=5.0
        )

        cand_bulk = _seed_source_and_candidate(
            con,
            title="Bulk Rec One",
            author="Bulk Author One",
            explanation=[
                format_positive_read_explanation("Bulk Book One"),
                "You rated a book by this author highly",
                "From Test Feed",
            ],
            normalized_key="bulk-rec-one|bulk-author-one",
        )
        cand_restore = _seed_source_and_candidate(
            con,
            title="Bulk Rec Two",
            author="Bulk Author Two",
            explanation=[
                format_positive_read_explanation("Bulk Book Two"),
                "You rated a book by this author highly",
                "From Test Feed",
            ],
            normalized_key="bulk-rec-two|bulk-author-two",
        )

    with TestClient(app, headers=headers) as client:
        resp_bulk = client.post(
            "/api/reading-history/bulk-edit",
            json={"ids": [r_bulk], "exclude_from_recommendations": True},
        )
        assert resp_bulk.status_code == 200
        assert resp_bulk.json()["job_id"] is not None

        explanations_after_bulk = _recommendation_explanations_by_id(client)
        assert explanations_after_bulk[cand_bulk["id"]] == ["From Test Feed"]
        assert explanations_after_bulk[cand_restore["id"]] == [
            format_positive_read_explanation("Bulk Book Two"),
            "You rated a book by this author highly",
            "From Test Feed",
        ]

        resp_restore = client.post(
            "/api/reading-history/bulk-edit",
            json={
                "restore_items": [
                    {"id": r_restore, "exclude_from_recommendations": True}
                ]
            },
        )
        assert resp_restore.status_code == 200
        assert resp_restore.json()["job_id"] is not None

        explanations_after_restore = _recommendation_explanations_by_id(client)
        assert explanations_after_restore[cand_restore["id"]] == ["From Test Feed"]


def test_delete_with_excluded_sibling_scrubs_stale_explanations(tmp_path, monkeypatch):
    from auth_helpers import authenticated_headers

    monkeypatch.setattr(settings, "db", str(tmp_path / "delete_excl_sibling.db"))
    initialize(seed_demo=False)
    headers = authenticated_headers()

    with transaction() as con:
        active_id = _seed_read_with_exclusion(
            con, title="Twin Star", author="Twin Author", rating=5.0, excluded=False
        )
        _seed_read_with_exclusion(
            con,
            title="Twin Star",
            author="Twin Author (Edition 2)",
            rating=5.0,
            excluded=True,
        )
        _seed_read_with_exclusion(
            con,
            title="Twin Star Sequel",
            author="Twin Author",
            rating=5.0,
            excluded=True,
        )
        cand = _seed_source_and_candidate(
            con,
            title="Twin Rec",
            author="Twin Author",
            explanation=[
                format_positive_read_explanation("Twin Star"),
                "You rated a book by this author highly",
                "From Test Feed",
            ],
            normalized_key="twin-rec|twin-author",
        )

    with TestClient(app, headers=headers) as client:
        resp = client.delete(f"/api/reading-history/{active_id}")
        assert resp.status_code == 200

        explanations = _recommendation_explanations_by_id(client)
        assert explanations[cand["id"]] == ["From Test Feed"]


def _candidate_explanation(con, candidate_id: int) -> list[str]:
    return json.loads(
        con.execute(
            "SELECT explanation FROM candidates WHERE id=?", (candidate_id,)
        ).fetchone()[0]
    )


def test_duplicate_merge_scrubs_absorbed_excluded_downgraded_and_overridden_explanations(
    tmp_path, monkeypatch
):
    from auth_helpers import authenticated_headers

    monkeypatch.setattr(settings, "db", str(tmp_path / "merge_scrub.db"))
    initialize(seed_demo=False)
    headers = authenticated_headers()

    with transaction() as con:
        # 1. Absorbed edition title disappears while keeper title & author stay backed.
        keep_ed = _seed_read_with_exclusion(
            con, title="Dune", author="Frank Herbert", rating=5.0
        )
        absorb_ed = _seed_read_with_exclusion(
            con,
            title="Dune (Deluxe Collector Edition)",
            author="Frank Herbert",
            rating=5.0,
        )
        cand_absorbed_rec = _seed_source_and_candidate(
            con,
            title="Desert Orbit",
            author="Frank Herbert",
            explanation=[
                format_positive_read_explanation("Dune (Deluxe Collector Edition)"),
                format_positive_read_explanation("Dune"),
                "You rated a book by this author highly",
                "From Test Feed",
            ],
            normalized_key="desert-orbit|frank-herbert",
        )
        cand_absorbed_saved = _seed_source_and_candidate(
            con,
            title="Saved Dune Companion",
            author="Frank Herbert",
            explanation=[
                format_positive_read_explanation("Dune (Deluxe Collector Edition)"),
                "You rated a book by this author highly",
                "From Test Feed",
            ],
            normalized_key="saved-dune-companion|frank-herbert",
        )
        con.execute(
            "UPDATE candidates SET status='saved' WHERE id=?",
            (cand_absorbed_saved["id"],),
        )

        # 2. Merge with exclude_from_recommendations=True scrubs both title and author.
        keep_excl = _seed_read_with_exclusion(
            con, title="Glass Tower", author="Excl Merge Author", rating=5.0
        )
        absorb_excl = _seed_read_with_exclusion(
            con, title="Glass Tower (Audio)", author="Excl Merge Author", rating=4.0
        )
        cand_excl_rec = _seed_source_and_candidate(
            con,
            title="Glass Sequel",
            author="Excl Merge Author",
            explanation=[
                format_positive_read_explanation("Glass Tower"),
                "You rated a book by this author highly",
                "From Test Feed",
            ],
            normalized_key="glass-sequel|excl-merge-author",
        )
        cand_excl_saved = _seed_source_and_candidate(
            con,
            title="Saved Glass Sequel",
            author="Excl Merge Author",
            explanation=[
                format_positive_read_explanation("Glass Tower (Audio)"),
                "You rated a book by this author highly",
                "From Test Feed",
            ],
            normalized_key="saved-glass-sequel|excl-merge-author",
        )
        con.execute(
            "UPDATE candidates SET status='saved' WHERE id=?",
            (cand_excl_saved["id"],),
        )

        # 3. Merge with explicit rating downgrade from 5 to 2 scrubs positive & author reasons.
        keep_down = _seed_read_with_exclusion(
            con, title="Storm Keep", author="Downgrade Author", rating=5.0
        )
        absorb_down = _seed_read_with_exclusion(
            con, title="Storm Keep (Paperback)", author="Downgrade Author", rating=4.0
        )
        cand_down = _seed_source_and_candidate(
            con,
            title="Storm Next",
            author="Downgrade Author",
            explanation=[
                format_positive_read_explanation("Storm Keep"),
                "You rated a book by this author highly",
                "From Test Feed",
            ],
            normalized_key="storm-next|downgrade-author",
        )

        # 4. Merge with title + author overrides scrubs pre-merge title/author reasons
        #    and scrubs unbacked reasons on the overridden target author.
        keep_ovr = _seed_read_with_exclusion(
            con, title="Old Title", author="Old Author", rating=5.0
        )
        absorb_ovr = _seed_read_with_exclusion(
            con, title="Old Title Alt", author="Old Author", rating=4.0
        )
        _seed_read_with_exclusion(
            con, title="Target Existing", author="Target Author", rating=5.0
        )
        cand_old_author = _seed_source_and_candidate(
            con,
            title="Old Author Rec",
            author="Old Author",
            explanation=[
                format_positive_read_explanation("Old Title"),
                "You rated a book by this author highly",
                "From Test Feed",
            ],
            normalized_key="old-author-rec|old-author",
        )
        cand_target_author = _seed_source_and_candidate(
            con,
            title="Target Author Rec",
            author="Target Author",
            explanation=[
                "You rated a book by this author highly",
                "This author has mixed ratings in your reading history",
                "From Test Feed",
            ],
            normalized_key="target-author-rec|target-author",
        )

        # 5. Merge where another active read still backs the author & title preserves reasons.
        keep_preserved = _seed_read_with_exclusion(
            con, title="Shared Horizon", author="Preserved Author", rating=5.0
        )
        absorb_preserved = _seed_read_with_exclusion(
            con,
            title="Shared Horizon (HC)",
            author="Preserved Author",
            rating=5.0,
        )
        _seed_read_with_exclusion(
            con,
            title="Shared Horizon",
            author="Preserved Author (Edition)",
            rating=5.0,
        )
        _seed_read_with_exclusion(
            con,
            title="Shared Horizon Sequel",
            author="Preserved Author",
            rating=4.5,
        )
        cand_preserved = _seed_source_and_candidate(
            con,
            title="Preserved Rec",
            author="Preserved Author",
            explanation=[
                format_positive_read_explanation("Shared Horizon"),
                format_positive_read_explanation("Shared Horizon (HC)"),
                "You rated a book by this author highly",
                "From Test Feed",
            ],
            normalized_key="preserved-rec|preserved-author",
        )

    with TestClient(app, headers=headers) as client:
        r1 = client.post(
            "/api/reading-history/merge",
            json={"keeper_id": keep_ed, "absorbed_ids": [absorb_ed]},
        )
        assert r1.status_code == 200
        assert r1.json()["job_id"] is not None

        r2 = client.post(
            "/api/reading-history/merge",
            json={
                "keeper_id": keep_excl,
                "absorbed_ids": [absorb_excl],
                "exclude_from_recommendations": True,
            },
        )
        assert r2.status_code == 200
        assert r2.json()["job_id"] is not None

        r3 = client.post(
            "/api/reading-history/merge",
            json={
                "keeper_id": keep_down,
                "absorbed_ids": [absorb_down],
                "rating": 2,
            },
        )
        assert r3.status_code == 200

        r4 = client.post(
            "/api/reading-history/merge",
            json={
                "keeper_id": keep_ovr,
                "absorbed_ids": [absorb_ovr],
                "title": "New Canonical Title",
                "author": "Target Author",
                "rating": 1,
            },
        )
        assert r4.status_code == 200

        r5 = client.post(
            "/api/reading-history/merge",
            json={
                "keeper_id": keep_preserved,
                "absorbed_ids": [absorb_preserved],
                "exclude_from_recommendations": True,
            },
        )
        assert r5.status_code == 200

        explanations = _recommendation_explanations_by_id(client)
        assert explanations[cand_absorbed_rec["id"]] == [
            format_positive_read_explanation("Dune"),
            "You rated a book by this author highly",
            "From Test Feed",
        ]
        assert explanations[cand_excl_rec["id"]] == ["From Test Feed"]
        assert explanations[cand_down["id"]] == ["From Test Feed"]
        assert explanations[cand_old_author["id"]] == ["From Test Feed"]
        assert explanations[cand_target_author["id"]] == [
            "From Test Feed",
            "This author has mixed ratings in your reading history",
        ]
        assert explanations[cand_preserved["id"]] == [
            format_positive_read_explanation("Shared Horizon"),
            "You rated a book by this author highly",
            "From Test Feed",
        ]

    with connect() as con:
        assert _candidate_explanation(con, cand_absorbed_saved["id"]) == [
            "You rated a book by this author highly",
            "From Test Feed",
        ]
        assert _candidate_explanation(con, cand_excl_saved["id"]) == ["From Test Feed"]


def test_duplicate_merge_completion_sync_rating_change_and_conflict_rollback(
    tmp_path, monkeypatch
):
    from auth_helpers import authenticated_headers

    monkeypatch.setattr(settings, "db", str(tmp_path / "merge_sync_conflict.db"))
    initialize(seed_demo=False)
    headers = authenticated_headers()

    with transaction() as con:
        # 1. Implicit rating downgrade via completion sync (no explicit rating override):
        #    keeper has an older 5★ read_at, absorbed has a newer 2★ read_at.
        con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source) "
            "VALUES('Echoes', 'Sync Author', 5.0, '2023-01-10', 'manual')"
        )
        keep_sync = int(con.execute("SELECT last_insert_rowid()").fetchone()[0])
        con.execute(
            "INSERT INTO read_completions(read_id, read_at, rating, source) "
            "VALUES(?, '2023-01-10', 5.0, 'manual')",
            (keep_sync,),
        )
        con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source) "
            "VALUES('Echoes (Re-read)', 'Sync Author', 2.0, '2025-06-15', 'manual')"
        )
        absorb_sync = int(con.execute("SELECT last_insert_rowid()").fetchone()[0])
        con.execute(
            "INSERT INTO read_completions(read_id, read_at, rating, source) "
            "VALUES(?, '2025-06-15', 2.0, 'manual')",
            (absorb_sync,),
        )
        cand_sync = _seed_source_and_candidate(
            con,
            title="Echoes Followup",
            author="Sync Author",
            explanation=[
                format_positive_read_explanation("Echoes"),
                "You rated a book by this author highly",
                "From Test Feed",
            ],
            normalized_key="echoes-followup|sync-author",
        )

        # 2. Merge conflict (differing shelf_location) rolls back and leaves explanations untouched.
        con.execute(
            "INSERT INTO reads(title, author, rating, shelf_location, source) "
            "VALUES('Conflict Book', 'Conflict Author', 5.0, 'Shelf A', 'manual')"
        )
        keep_conflict = int(con.execute("SELECT last_insert_rowid()").fetchone()[0])
        con.execute(
            "INSERT INTO reads(title, author, rating, shelf_location, source) "
            "VALUES('Conflict Book (2nd)', 'Conflict Author', 5.0, 'Shelf B', 'manual')"
        )
        absorb_conflict = int(con.execute("SELECT last_insert_rowid()").fetchone()[0])
        cand_conflict = _seed_source_and_candidate(
            con,
            title="Conflict Rec",
            author="Conflict Author",
            explanation=[
                format_positive_read_explanation("Conflict Book (2nd)"),
                "You rated a book by this author highly",
                "From Test Feed",
            ],
            normalized_key="conflict-rec|conflict-author",
        )

    with TestClient(app, headers=headers) as client:
        r_sync = client.post(
            "/api/reading-history/merge",
            json={"keeper_id": keep_sync, "absorbed_ids": [absorb_sync]},
        )
        assert r_sync.status_code == 200
        assert r_sync.json()["merged"]["rating"] == 2

        r_conflict = client.post(
            "/api/reading-history/merge",
            json={"keeper_id": keep_conflict, "absorbed_ids": [absorb_conflict]},
        )
        assert r_conflict.status_code == 409

        explanations = _recommendation_explanations_by_id(client)
        assert explanations[cand_sync["id"]] == ["From Test Feed"]
        assert explanations[cand_conflict["id"]] == [
            format_positive_read_explanation("Conflict Book (2nd)"),
            "You rated a book by this author highly",
            "From Test Feed",
        ]

