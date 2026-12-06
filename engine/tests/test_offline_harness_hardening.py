"""End-to-end regression tests for the hardened offline corpus and replay harness."""
from __future__ import annotations

import base64
from datetime import UTC, date, datetime, timedelta
import json
import os
from pathlib import Path
import sqlite3
import sys

import numpy as np
import pytest
from threadpoolctl import threadpool_limits

ENGINE = Path(__file__).parents[1]
SCRIPTS = ENGINE / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(ENGINE))

import evaluate_embedding_representations as embedding_study
import evaluate_historical_ratings as historical
import evaluate_metric_facets as metric_facets
import evaluate_next_five as next_five
import evaluate_next_five_combinations as next_five_combo
import evaluate_ordinal_interests as ordinal
import evaluate_ranking as ranking_eval
import evaluate_ranking_experiments as ranking_experiments
import evaluate_ranking_synergy as synergy
from afterword_engine.embeddings import content_hash
from afterword_engine.identity import read_metadata_identity_hash
from afterword_engine.ranking import rank_candidates
from afterword_engine.scoring import document


def _vec(x: float, y: float) -> np.ndarray:
    arr = np.array([x, y], dtype=np.float32)
    norm = float(np.linalg.norm(arr))
    return arr / norm if norm else arr


def _embedding_row(entity_type: str, item: dict, vector: np.ndarray, *, backend="test", model="v1") -> dict:
    return {
        "entity_type": entity_type,
        "entity_id": int(item["id"]),
        "backend": backend,
        "model": model,
        "vector": vector.astype(np.float32).tobytes(),
        "dimensions": int(vector.size),
        "content_hash": content_hash(document(item)),
        "updated_at": "2025-01-01T00:00:00Z",
    }


def test_sqlite_loader_matches_enriched_json_export_and_preserves_verified_metadata(tmp_path):
    """Requirement 1 & AC 1: SQLite snapshot matches enriched JSON with zero sparse score drift."""
    sqlite_path = tmp_path / "snapshot.sqlite"
    json_path = tmp_path / "enriched.json"

    reads = [
        {
            "id": 1,
            "title": "Loved Foundation",
            "author": "Author Alpha",
            "rating": 5.0,
            "read_at": "2024-01-10",
            "isbn": "9780141036144",
            "source": "csv",
            "created_at": "2024-01-11T00:00:00Z",
            "openlibrary_work_id": "/works/OL100W",
        },
        {
            "id": 2,
            "title": "Disliked Detour",
            "author": "Author Beta",
            "rating": 1.0,
            "read_at": "2024-01-12",
            "isbn": "",
            "source": "csv",
            "created_at": "2024-01-13T00:00:00Z",
            "openlibrary_work_id": "",
        },
    ]
    read_metadata = [
        {
            "read_id": 1,
            "verified_work_id": "/works/OL100W",
            "identity_provider": "openlibrary",
            "identity_provider_id": "/works/OL100W",
            "identity_evidence": "{}",
            "metadata_provenance": "{}",
            "identity_hash": read_metadata_identity_hash(reads[0]),
            "description": "An expansive galactic chronicle of psychohistory and empire.",
            "description_kind": "synopsis",
            "genres": '["Science Fiction", "Space Opera"]',
            "cover_url": "",
            "release_date": "1951",
            "date_kind": "year",
            "metadata_checked_at": "2024-02-01T00:00:00Z",
        }
    ]
    field_provenance = [
        {
            "id": 1,
            "entity_type": "read",
            "entity_id": 1,
            "field": "description",
            "provider": "openlibrary",
            "provider_id": "/works/OL100W",
            "confidence": 1.0,
            "source_payload": "{}",
            "verified_at": "2024-02-01T00:00:00Z",
        }
    ]
    sources = [
        {"id": 10, "name": "Trusted Editorial", "url": "https://example.com/a", "weight": 0.85},
        {"id": 11, "name": "Noisy Feed", "url": "https://example.com/b", "weight": 0.35},
    ]
    # Sparse candidate (id=102) has pending quality_score=0 -> catalog_confidence=0.0,
    # which must shrink its score toward 50 identically in SQLite and JSON.
    candidates_base = [
        {
            "id": 101,
            "title": "Verified Candidate",
            "author": "Author Gamma",
            "description": "A richly documented speculative novel with verified catalog metadata.",
            "genres": '["Science Fiction", "Adventure"]',
            "source_id": 10,
            "status": "recommended",
            "normalized_key": "verified candidate|author gamma",
            "isbn13": "9780316769488",
            "isbn10": "0316769487",
            "created_at": "2025-01-01T00:00:00Z",
        },
        {
            "id": 102,
            "title": "Sparse Unverified Candidate",
            "author": "Author Delta",
            "description": "",
            "genres": "[]",
            "source_id": 11,
            "status": "recommended",
            "normalized_key": "sparse unverified candidate|author delta",
            "isbn13": "",
            "isbn10": "",
            "created_at": "2025-01-01T00:00:00Z",
        },
        {
            "id": 103,
            "title": "Accepted Without Explicit Score",
            "author": "Author Epsilon",
            "description": "Accepted catalog entry without numeric quality_score.",
            "genres": '["Fantasy"]',
            "source_id": 10,
            "status": "recommended",
            "normalized_key": "accepted without explicit score|author epsilon",
            "isbn13": "",
            "isbn10": "",
            "created_at": "2025-01-01T00:00:00Z",
        },
    ]
    quality_rows = [
        {
            "candidate_id": 101,
            "quality_status": "accepted",
            "quality_score": 0.92,
            "metadata_confidence": 0.88,
            "work_id": "/works/OL901W",
            "provider": "openlibrary",
            "isbn13": "9780316769488",
            "isbn10": "0316769487",
        },
        {
            "candidate_id": 102,
            "quality_status": "pending",
            "quality_score": 0.0,
            "metadata_confidence": 0.35,
            "work_id": "",
            "provider": "",
            "isbn13": "",
            "isbn10": "",
        },
        {
            "candidate_id": 103,
            "quality_status": "accepted",
            "quality_score": 0.0,
            "metadata_confidence": 0.65,
            "work_id": "/works/OL903W",
            "provider": "openlibrary",
            "isbn13": "9780140449136",
            "isbn10": "0140449132",
        },
    ]
    feedback_rows = [
        {"id": 1, "candidate_id": 101, "action": "save", "created_at": "2025-02-01T12:00:00Z", "undone_at": None},
        {"id": 2, "candidate_id": 102, "action": "reject", "created_at": "2025-02-01T12:01:00Z", "undone_at": None},
    ]
    runs = [{"id": "run-abc12345", "policy": "default", "policy_version": "v1", "candidate_count": 2, "created_at": "2025-02-01T11:59:00Z"}]
    impressions = [
        {"id": 501, "run_id": "run-abc12345", "candidate_id": 101, "rank": 1, "score": 78.0, "propensity": 1.0, "presented_at": "2025-02-01T11:59:05Z", "visible_at": "2025-02-01T11:59:10Z"},
        {"id": 502, "run_id": "run-abc12345", "candidate_id": 102, "rank": 2, "score": 52.0, "propensity": 1.0, "presented_at": "2025-02-01T11:59:05Z", "visible_at": None},
    ]
    events = [
        {"id": 701, "event_key": "feedback:1", "run_id": "run-abc12345", "candidate_id": 101, "event_type": "save", "source": "ui", "occurred_at": "2025-02-01T12:00:00Z"},
        {"id": 702, "event_key": "feedback:2", "run_id": "run-abc12345", "candidate_id": 102, "event_type": "reject", "source": "ui", "occurred_at": "2025-02-01T12:01:00Z"},
    ]

    read_vecs = [_vec(1.0, 0.0), _vec(0.0, 1.0)]
    cand_vecs = [_vec(0.95, 0.05), _vec(1.0, 0.0), _vec(0.8, 0.2)]
    embeddings = [
        _embedding_row("read", reads[0], read_vecs[0]),
        _embedding_row("read", reads[1], read_vecs[1]),
        _embedding_row("candidate", candidates_base[0], cand_vecs[0]),
        _embedding_row("candidate", candidates_base[1], cand_vecs[1]),
        _embedding_row("candidate", candidates_base[2], cand_vecs[2]),
    ]

    with sqlite3.connect(sqlite_path) as con:
        con.executescript(
            """
            CREATE TABLE sources (id INTEGER PRIMARY KEY, name TEXT, url TEXT, weight REAL);
            CREATE TABLE candidates (
                id INTEGER PRIMARY KEY, title TEXT, author TEXT, description TEXT, genres TEXT,
                source_id INTEGER, status TEXT, normalized_key TEXT, isbn13 TEXT, isbn10 TEXT, created_at TEXT
            );
            CREATE TABLE candidate_quality (
                candidate_id INTEGER PRIMARY KEY, quality_status TEXT, quality_score REAL,
                metadata_confidence REAL, work_id TEXT, provider TEXT, isbn13 TEXT, isbn10 TEXT
            );
            CREATE TABLE reads (
                id INTEGER PRIMARY KEY, title TEXT, author TEXT, rating REAL, read_at TEXT,
                isbn TEXT, source TEXT, created_at TEXT, openlibrary_work_id TEXT
            );
            CREATE TABLE read_metadata (
                read_id INTEGER PRIMARY KEY, verified_work_id TEXT, identity_provider TEXT,
                identity_provider_id TEXT, identity_evidence TEXT, metadata_provenance TEXT,
                identity_hash TEXT, description TEXT, description_kind TEXT, genres TEXT,
                cover_url TEXT, release_date TEXT, date_kind TEXT, metadata_checked_at TEXT
            );
            CREATE TABLE metadata_field_provenance (
                id INTEGER PRIMARY KEY, entity_type TEXT, entity_id INTEGER, field TEXT,
                provider TEXT, provider_id TEXT, confidence REAL, source_payload TEXT, verified_at TEXT
            );
            CREATE TABLE feedback (
                id INTEGER PRIMARY KEY, candidate_id INTEGER, action TEXT, created_at TEXT, undone_at TEXT
            );
            CREATE TABLE recommendation_runs (
                id TEXT PRIMARY KEY, policy TEXT, policy_version TEXT, candidate_count INTEGER, created_at TEXT
            );
            CREATE TABLE recommendation_impressions (
                id INTEGER PRIMARY KEY, run_id TEXT, candidate_id INTEGER, rank INTEGER,
                score REAL, propensity REAL, presented_at TEXT, visible_at TEXT, UNIQUE(run_id, candidate_id)
            );
            CREATE TABLE recommendation_events (
                id INTEGER PRIMARY KEY, event_key TEXT UNIQUE, run_id TEXT, candidate_id INTEGER,
                event_type TEXT, source TEXT, occurred_at TEXT
            );
            CREATE TABLE embeddings (
                entity_type TEXT, entity_id INTEGER, backend TEXT, model TEXT,
                vector BLOB, dimensions INTEGER, content_hash TEXT, updated_at TEXT
            );
            """
        )
        for s in sources:
            con.execute("INSERT INTO sources VALUES (:id,:name,:url,:weight)", s)
        for c in candidates_base:
            con.execute(
                "INSERT INTO candidates VALUES (:id,:title,:author,:description,:genres,"
                ":source_id,:status,:normalized_key,:isbn13,:isbn10,:created_at)",
                c,
            )
        for q in quality_rows:
            con.execute(
                "INSERT INTO candidate_quality VALUES (:candidate_id,:quality_status,:quality_score,"
                ":metadata_confidence,:work_id,:provider,:isbn13,:isbn10)",
                q,
            )
        for r in reads:
            con.execute(
                "INSERT INTO reads VALUES (:id,:title,:author,:rating,:read_at,:isbn,:source,:created_at,:openlibrary_work_id)",
                r,
            )
        for rm in read_metadata:
            con.execute(
                "INSERT INTO read_metadata VALUES (:read_id,:verified_work_id,:identity_provider,"
                ":identity_provider_id,:identity_evidence,:metadata_provenance,:identity_hash,"
                ":description,:description_kind,:genres,:cover_url,:release_date,:date_kind,:metadata_checked_at)",
                rm,
            )
        for fp in field_provenance:
            con.execute(
                "INSERT INTO metadata_field_provenance VALUES (:id,:entity_type,:entity_id,:field,"
                ":provider,:provider_id,:confidence,:source_payload,:verified_at)",
                fp,
            )
        for fb in feedback_rows:
            con.execute("INSERT INTO feedback VALUES (:id,:candidate_id,:action,:created_at,:undone_at)", fb)
        for run in runs:
            con.execute("INSERT INTO recommendation_runs VALUES (:id,:policy,:policy_version,:candidate_count,:created_at)", run)
        for imp in impressions:
            con.execute(
                "INSERT INTO recommendation_impressions VALUES (:id,:run_id,:candidate_id,:rank,:score,:propensity,:presented_at,:visible_at)",
                imp,
            )
        for ev in events:
            con.execute(
                "INSERT INTO recommendation_events VALUES (:id,:event_key,:run_id,:candidate_id,:event_type,:source,:occurred_at)",
                ev,
            )
        for emb in embeddings:
            con.execute(
                "INSERT INTO embeddings VALUES (:entity_type,:entity_id,:backend,:model,:vector,:dimensions,:content_hash,:updated_at)",
                emb,
            )

    # Make SQLite file owner read-only on disk to verify ?mode=ro opens cleanly without write access.
    os.chmod(sqlite_path, 0o400)

    enriched_candidates = []
    src_map = {s["id"]: s for s in sources}
    qual_map = {q["candidate_id"]: q for q in quality_rows}
    for c in candidates_base:
        s = src_map[c["source_id"]]
        q = qual_map[c["id"]]
        cat_conf = q["quality_score"] if q["quality_score"] > 0 else (0.85 if q["quality_status"] == "accepted" else 0.0)
        enriched_candidates.append({
            **c,
            "source_name": s["name"],
            "source_weight": s["weight"],
            "quality_work_id": q["work_id"],
            "quality_provider": q["provider"],
            "quality_isbn13": q["isbn13"],
            "quality_isbn10": q["isbn10"],
            "quality_score": q["quality_score"],
            "quality_status": q["quality_status"],
            "metadata_confidence": q["metadata_confidence"],
            "catalog_confidence": cat_conf,
        })
    json_payload = {
        "reads": reads,
        "candidates": enriched_candidates,
        "read_metadata": read_metadata,
        "metadata_field_provenance": field_provenance,
        "feedback": feedback_rows,
        "recommendation_runs": runs,
        "recommendation_impressions": impressions,
        "recommendation_events": events,
        "embeddings": [
            {**emb, "vector": base64.b64encode(emb["vector"]).decode("ascii")}
            for emb in embeddings
        ],
    }
    json_path.write_text(json.dumps(json_payload))

    sqlite_data = ranking_eval.load_corpus(sqlite_path)
    json_data = ranking_eval.load_corpus(json_path)

    for key in (
        "source_weight",
        "source_name",
        "catalog_confidence",
        "quality_work_id",
        "quality_provider",
        "quality_isbn13",
        "quality_isbn10",
        "quality_score",
        "quality_status",
        "metadata_confidence",
        "isbn13",
        "isbn10",
    ):
        assert [c[key] for c in sqlite_data["candidates"]] == [
            c[key] for c in json_data["candidates"]
        ], f"Mismatch on candidate key {key}"

    assert sqlite_data["read_metadata"] == json_data["read_metadata"]
    assert sqlite_data["metadata_field_provenance"] == json_data["metadata_field_provenance"]
    assert [f["run_id"] for f in sqlite_data["feedback"]] == ["run-abc12345", "run-abc12345"]
    assert [f["visible_at"] for f in sqlite_data["feedback"]] == ["2025-02-01T11:59:10Z", None]
    assert sqlite_data["feedback"] == json_data["feedback"]

    # Zero sparse-candidate score drift between SQLite and enriched JSON:
    sqlite_scores = [
        row["score"]
        for row in rank_candidates(sqlite_data["reads"], read_vecs, sqlite_data["candidates"], cand_vecs)
    ]
    json_scores = [
        row["score"]
        for row in rank_candidates(json_data["reads"], read_vecs, json_data["candidates"], cand_vecs)
    ]
    assert sqlite_scores == json_scores
    # Sparse candidate 102 must NOT get unshrunk metadata_confidence=1.0 score:
    unshrunk_sparse = rank_candidates(
        sqlite_data["reads"],
        read_vecs,
        [{k: v for k, v in candidates_base[1].items()}],
        [cand_vecs[1]],
    )[0]["score"]
    assert sqlite_scores[1] < unshrunk_sparse

    # 100% verified read_metadata retention in evaluate_embedding_representations.build_text_views:
    row_records = [
        (date(2024, 1, 10), sqlite_data["reads"][0], read_vecs[0]),
        (date(2024, 1, 12), sqlite_data["reads"][1], read_vecs[1]),
    ]
    sqlite_views = embedding_study.build_text_views(sqlite_data, row_records)
    json_views = embedding_study.build_text_views(json_data, row_records)
    assert sqlite_views["metadata_mask"].tolist() == [True, False]
    assert sqlite_views["verified_metadata_text"] == json_views["verified_metadata_text"]
    assert "psychohistory" in sqlite_views["verified_metadata_text"][0]


def test_prepare_excludes_subtitle_alias_suffix_isbn_and_work_id_duplicates_and_replay_blocks_cross_split():
    """Requirement 2 & AC 2: Exclude all five duplicate edition classes before splitting."""
    reads = []
    read_metadata = []
    embeddings = []
    start_day = date(2020, 1, 1)

    for idx in range(1, 96):
        item = {
            "id": idx,
            "title": f"Unique Work Number {idx}",
            "author": f"Author {idx % 19}",
            "rating": float((idx % 5) + 1),
            "read_at": (start_day + timedelta(days=idx)).isoformat(),
            "isbn": "",
        }
        reads.append(item)
        embeddings.append(_embedding_row("read", item, _vec(1.0, float(idx % 7) + 0.1)))

    # Five canonical early works (IDs 201..205):
    early_specs = [
        (201, "The Left Hand of Darkness", "Ursula K. Le Guin", "", "2020-05-01"),
        (202, "1984", "George Orwell", "", "2020-05-02"),
        (203, "Mother Night", "Kurt Vonnegut", "", "2020-05-03"),
        (204, "Original Pressing", "Elena Ferrante", "0141036141", "2020-05-04"),
        (205, "First English Translation", "Stanislaw Lem", "", "2020-05-05"),
    ]
    # Five late duplicate variants (IDs 301..305):
    # 301: Subtitle variant matched by ReadIdentityIndex
    # 302: Numeric alias variant
    # 303: Generational suffix variant
    # 304: ISBN-10 <-> ISBN-13 variant (0141036141 == 9780141036144)
    # 305: Verified Open Library work-ID variant via read_metadata
    late_specs = [
        (301, "The Left Hand of Darkness: A Novel", "Ursula K. Le Guin", "", "2022-08-01"),
        (302, "Nineteen Eighty-Four", "George Orwell", "", "2022-08-02"),
        (303, "Mother Night", "Kurt Vonnegut Jr.", "", "2022-08-03"),
        (304, "Completely Retitled Reissue", "Elena Ferrante", "9780141036144", "2022-08-04"),
        (305, "Alternate Retitled Translation", "Stanislaw Lem", "", "2022-08-05"),
    ]
    for rid, title, author, isbn, read_at in early_specs + late_specs:
        item = {
            "id": rid,
            "title": title,
            "author": author,
            "rating": 5.0,
            "read_at": read_at,
            "isbn": isbn,
        }
        reads.append(item)
        embeddings.append(_embedding_row("read", item, _vec(0.9, 0.4)))
        if rid in {205, 305}:
            read_metadata.append({
                "read_id": rid,
                "verified_work_id": "/works/OL424242W",
                "identity_provider": "openlibrary",
                "identity_provider_id": "/works/OL424242W",
                "identity_hash": read_metadata_identity_hash(item),
                "description": "",
                "genres": "[]",
            })

    records, selected, excluded = ranking_eval.prepare(
        {"reads": reads, "read_metadata": read_metadata, "embeddings": embeddings},
        "test",
        "v1",
    )
    kept_ids = {item["id"] for _, item, _ in records}
    assert selected == ("test", "v1")
    assert len(records) == 100
    assert excluded["duplicate_work"] == 5
    assert {201, 202, 203, 204, 205}.issubset(kept_ids)
    assert kept_ids.isdisjoint({301, 302, 303, 304, 305})

    # Direct replay guard: even if raw records contain a cross-split edition pair,
    # historical.replay excludes the matching earlier edition from the query's history.
    raw_records = [
        (ranking_eval.read_time("2020-01-01"), {"id": 1, "title": "Unrelated Baseline", "author": "Other", "rating": 2.0}, _vec(0.0, 1.0)),
        (ranking_eval.read_time("2020-01-02"), {"id": 2, "title": "1984", "author": "George Orwell", "rating": 5.0}, _vec(1.0, 0.0)),
        (ranking_eval.read_time("2020-01-03"), {"id": 3, "title": "Nineteen Eighty-Four: A Novel", "author": "George Orwell", "rating": 5.0}, _vec(1.0, 0.0)),
    ]
    observed_histories = []
    orig_rank = historical.rank_candidates

    def spy_rank(history_rows, history_vecs, query_rows, query_vecs):
        observed_histories.append(([r["id"] for r in query_rows], [h["id"] for h in history_rows]))
        return orig_rank(history_rows, history_vecs, query_rows, query_vecs)

    historical.rank_candidates = spy_rank
    try:
        historical.replay(raw_records, min_history=1)
    finally:
        historical.rank_candidates = orig_rank
    assert ([3], [1]) in observed_histories


def test_feedback_streaks_preserve_initial_timestamps_exclude_post_imports_and_stratify_regimes():
    """Requirements 4, 5, 6, 7 & AC 4 across evaluate_ranking and evaluate_ranking_experiments."""
    pos_vec = _vec(1.0, 0.0)
    neg_vec = _vec(0.0, 1.0)

    # Backlog imported at 2025-06-10T00:00:00Z (read_at in 2021):
    # High ratings align with pos_vec; low ratings align with neg_vec.
    records = []
    for idx in range(1, 21):
        is_liked = idx <= 10
        vec = pos_vec if is_liked else neg_vec
        read_item = {
            "id": idx,
            "title": "1984" if idx == 1 else f"Backlog Read {idx}",
            "author": "George Orwell" if idx == 1 else f"Backlog Author {idx}",
            "rating": 5.0 if is_liked else 1.0,
            "read_at": f"2021-01-{idx:02d}",
            "created_at": "2025-06-10T00:00:00Z",
        }
        records.append((ranking_eval.read_time(read_item["read_at"]), read_item, vec))

    # Candidates:
    # 101: Cold-start save at 2025-06-01 (aligns with neg_vec!), then repeat Librarr save at 2025-06-20.
    #      Without streak timestamp retention, 2025-06-20 would see the 2025-06-10 backlog and score low!
    # 102: Cold-start reject at 2025-06-01.
    # 103: Post-import save at 2025-06-15 (aligns with pos_vec -> high score) in run-warm (visible).
    # 104: Post-import reject at 2025-06-15 (aligns with neg_vec -> low score) in run-warm (visible).
    # 105: Post-import save at 2025-06-16 on an edition alias of read #1 ("Nineteen Eighty-Four: A Novel")
    #      so ReadIdentityIndex must exclude read #1 from its history.
    candidates = [
        {
            "id": 101,
            "title": "Cold Start Saved Book",
            "author": "New Writer A",
            "description": "Full catalog synopsis " * 20,
            "genres": '["Fiction", "Drama", "History", "Mystery"]',
            "source_weight": 1.0,
            "catalog_confidence": 0.9,
        },
        {
            "id": 102,
            "title": "Cold Start Rejected Book",
            "author": "New Writer B",
            "description": "Full catalog synopsis " * 20,
            "genres": '["Fiction", "Drama", "History", "Mystery"]',
            "source_weight": 1.0,
            "catalog_confidence": 0.9,
        },
        {
            "id": 103,
            "title": "Warm Saved Book",
            "author": "New Writer C",
            "description": "Full catalog synopsis " * 20,
            "genres": '["Fiction", "Drama", "History", "Mystery"]',
            "source_weight": 1.0,
            "catalog_confidence": 0.9,
        },
        {
            "id": 104,
            "title": "Warm Rejected Book",
            "author": "New Writer D",
            "description": "Full catalog synopsis " * 20,
            "genres": '["Fiction", "Drama", "History", "Mystery"]',
            "source_weight": 1.0,
            "catalog_confidence": 0.9,
        },
        {
            "id": 105,
            "title": "Nineteen Eighty-Four: A Novel",
            "author": "George Orwell",
            "description": "Full catalog synopsis " * 20,
            "genres": '["Fiction", "Drama", "History", "Mystery"]',
            "source_weight": 1.0,
            "catalog_confidence": 0.9,
        },
    ]
    cand_vectors = {
        101: neg_vec,
        102: pos_vec,
        103: pos_vec,
        104: neg_vec,
        105: pos_vec,
    }
    embeddings = [
        _embedding_row("candidate", c, cand_vectors[c["id"]])
        for c in candidates
    ]
    feedback = [
        # Initial save before CSV import, then Librarr download repeat save after CSV import:
        {"id": 1, "candidate_id": 101, "action": "save", "created_at": "2025-06-01T10:00:00Z", "run_id": "run-cold"},
        {"id": 2, "candidate_id": 101, "action": "save", "created_at": "2025-06-20T18:00:00Z"},
        # Cold-start reject:
        {"id": 3, "candidate_id": 102, "action": "reject", "created_at": "2025-06-01T10:01:00Z", "run_id": "run-cold"},
        # Action switch before warm period (reject -> save starts a fresh save streak at 2025-06-15):
        {"id": 4, "candidate_id": 103, "action": "reject", "created_at": "2025-06-01T10:02:00Z"},
        {"id": 5, "candidate_id": 103, "action": "save", "created_at": "2025-06-15T12:00:00Z", "run_id": "run-warm", "visible_at": "2025-06-15T11:59:00Z"},
        {"id": 6, "candidate_id": 104, "action": "reject", "created_at": "2025-06-15T12:01:00Z", "run_id": "run-warm", "visible_at": "2025-06-15T11:59:00Z"},
        {"id": 7, "candidate_id": 105, "action": "save", "created_at": "2025-06-16T12:00:00Z"},
    ]
    data = {"candidates": candidates, "embeddings": embeddings, "feedback": feedback}

    # Check edition exclusion directly on candidate 105:
    prior_105, counts_105 = ranking_eval.feedback_history_available_at(
        records, ranking_eval.read_time("2025-06-16T12:00:00Z"), candidates[4]
    )
    assert counts_105["same_identity"] == 1
    assert 1 not in {r["id"] for r, _ in prior_105}

    diag = ranking_eval.feedback_check(data, records, ("test", "v1"), strict_provenance=True)
    avail_diag = ranking_eval.feedback_check_engine_available_history(
        data, records, ("test", "v1"), strict_provenance=True
    )
    exp_diag = ranking_experiments.feedback_replay(
        data, records, ("test", "v1"), "current", strict_provenance=True
    )

    # Candidate 101 kept its 2025-06-01 timestamp across the Librarr repeat save,
    # so cold_start_zero_history has 2 items (101 and 102) and history_backed has 3 (103, 104, 105):
    assert diag["pooled_across_regimes"] is False
    assert diag["streak_preparation"]["repeat_events_collapsed"] == 1
    assert diag["cohorts"]["cold_start_zero_history"]["usable_candidates"] == 2
    assert diag["cohorts"]["history_backed"]["usable_candidates"] == 3
    assert diag["cohorts"]["history_backed"]["neighborhood"]["auc"] == 1.0
    assert diag["cohorts"]["same_run_slates"]["visible_same_run"]["usable"] == 2
    assert (
        diag["cohorts"]["same_run_slates"]["visible_same_run"]["metrics"]["neighborhood"][
            "within_run_macro_auc"
        ]
        == 1.0
    )

    assert avail_diag["cohorts"]["cold_start_zero_history"]["usable_candidates"] == 2
    assert avail_diag["cohorts"]["history_backed"]["usable_candidates"] == 3
    assert avail_diag["cohorts"]["history_backed"]["neighborhood"]["auc"] == 1.0

    assert exp_diag["pooled_across_regimes"] is False
    assert exp_diag["streak_preparation"]["repeat_events_collapsed"] == 1
    assert exp_diag["cohorts"]["cold_start_zero_history"]["usable"] == 2
    assert exp_diag["cohorts"]["history_backed"]["usable"] == 3
    assert exp_diag["cohorts"]["history_backed"]["metrics"]["current"]["save_auc"] == 1.0
    assert (
        exp_diag["cohorts"]["same_run_slates"]["visible_same_run"]["metrics"]["current"][
            "within_run_macro_auc"
        ]
        == 1.0
    )

    # Missing catalog provenance warns by default and fails closed when strict_provenance=True:
    stripped_candidates = [
        {k: v for k, v in c.items() if k not in {"catalog_confidence", "source_weight"}}
        for c in candidates
    ]
    stripped_data = {**data, "candidates": stripped_candidates}
    with pytest.warns(UserWarning, match="lack catalog_confidence"):
        warned = ranking_eval.feedback_check(stripped_data, records, ("test", "v1"))
    assert warned["provenance"]["status"] == "missing_catalog_provenance_warning"

    with pytest.raises(ValueError, match="Missing required candidate catalog provenance"):
        ranking_eval.feedback_check(
            stripped_data, records, ("test", "v1"), strict_provenance=True
        )
    with pytest.raises(ValueError, match="Missing required candidate catalog provenance"):
        ranking_experiments.feedback_replay(
            stripped_data, records, ("test", "v1"), "current", strict_provenance=True
        )


def test_all_benchmark_tail_helpers_are_order_invariant_under_boundary_ties():
    """Requirement 8 & AC 5: All offline tail metrics agree and ignore input row order."""
    ratings = np.array([1, 2, 5, 1, 4] + [3] * 20 + [5, 5, 4, 1, 2], dtype=float)
    # 25 tied floor scores at 10.0 and 5 tied ceiling scores at 90.0 (total n=30):
    scores = np.array([10.0] * 25 + [90.0] * 5, dtype=float)
    rng = np.random.default_rng(20261121)
    perm = rng.permutation(len(ratings))

    for candidate_ratings, candidate_scores in (
        (ratings[::-1], scores[::-1]),
        (ratings[perm], scores[perm]),
    ):
        assert historical.raw_ranking_metrics(ratings, scores)["low_rated_in_bottom_20"] == pytest.approx(
            historical.raw_ranking_metrics(candidate_ratings, candidate_scores)["low_rated_in_bottom_20"]
        )
        assert historical.raw_ranking_metrics(ratings, scores)["high_rated_in_top_20"] == pytest.approx(
            historical.raw_ranking_metrics(candidate_ratings, candidate_scores)["high_rated_in_top_20"]
        )
        assert historical.raw_ranking_metrics(ratings, scores)["graded_ndcg_at_20"] == pytest.approx(
            historical.raw_ranking_metrics(candidate_ratings, candidate_scores)["graded_ndcg_at_20"]
        )
        assert next_five_combo.metrics(ratings, scores) == pytest.approx(
            next_five_combo.metrics(candidate_ratings, candidate_scores)
        )
        assert ordinal.metric_set(ratings, scores) == pytest.approx(
            ordinal.metric_set(candidate_ratings, candidate_scores)
        )
        assert metric_facets._metrics(ratings, scores) == pytest.approx(
            metric_facets._metrics(candidate_ratings, candidate_scores)
        )
        assert embedding_study.metric_set(ratings, scores) == pytest.approx(
            embedding_study.metric_set(candidate_ratings, candidate_scores)
        )
        assert ranking_eval.metrics(ratings >= 4, scores) == pytest.approx(
            ranking_eval.metrics(candidate_ratings >= 4, candidate_scores)
        )


def test_expanding_history_is_default_and_frozen_prefix_is_labeled_explicitly():
    """Requirement 9: Standalone and historical evaluators default to expanding history."""
    records = []
    origin = datetime(2020, 1, 1, tzinfo=UTC)
    for idx in range(200):
        liked = idx % 2 == 0
        vec = _vec(1.0, 0.1) if liked else _vec(0.1, 1.0)
        item = {
            "id": idx + 1,
            "title": f"Chronological Book {idx + 1}",
            "author": f"Chronological Author {idx % 11}",
            "rating": 5.0 if liked else 1.0,
            "read_at": (origin + timedelta(days=idx)).date().isoformat(),
        }
        records.append((origin + timedelta(days=idx), item, vec))

    default_protocol, default_splits = ranking_eval.evaluate_splits(records)
    frozen_protocol, frozen_splits = ranking_eval.evaluate_splits(
        records, history_mode="frozen-prefix"
    )
    assert "strictly earlier-day expanding history" in default_protocol
    assert default_splits["validation"]["history_mode"] == "expanding"
    assert default_splits["validation"]["max_history"] > default_splits["validation"]["training"]
    assert "optional frozen-prefix" in frozen_protocol
    assert frozen_splits["validation"]["history_mode"] == "frozen-prefix"
    assert frozen_splits["validation"]["max_history"] == frozen_splits["validation"]["training"]

    hist_default = historical.evaluate(records)
    hist_frozen = historical.evaluate(records, history_mode="frozen-prefix")
    assert hist_default["history_mode"] == "expanding"
    assert "per-book strictly earlier-day history" in hist_default["protocol"]
    assert hist_frozen["history_mode"] == "frozen-prefix"
    assert "optional frozen-prefix split history" in hist_frozen["protocol"]


def test_all_four_shadow_scorers_match_rank_candidates_across_coauthored_authorless_and_fractional_fixtures(tmp_path):
    """Requirements 1, 2, 3 & AC 1: Zero served-point drift across all four shadow-scoring scripts."""
    rng = np.random.default_rng(20261205)
    origin = date(2021, 1, 1)
    history = [
        # Co-authored history entries (inline separator + additional_authors) with high/low ratings:
        {
            "id": 1,
            "title": "Good Omens",
            "author": "Neil Gaiman",
            "additional_authors": "Terry Pratchett",
            "rating": 5.0,
            "read_at": "2021-01-01",
        },
        {
            "id": 2,
            "title": "Solo Pratchett Work",
            "author": "Terry Pratchett",
            "rating": 2.5,
            "read_at": "2021-01-02",
        },
        {
            "id": 3,
            "title": "Inline Coauthored Entry",
            "author": "Ada Lovelace, Charles Babbage",
            "rating": 3.5,
            "read_at": "2021-01-03",
        },
        # Authorless and Unknown Author rows (must never match authorless candidates):
        {
            "id": 4,
            "title": "Anonymous Pamphlet",
            "author": "",
            "rating": 5.0,
            "read_at": "2021-01-04",
        },
        {
            "id": 5,
            "title": "Unattributed Ballad",
            "author": "Unknown Author",
            "rating": 1.0,
            "read_at": "2021-01-05",
        },
        # Fractional polar boundary ratings (3.5, 3.75 positive; 0.25, 2.25, 2.5 negative; 2.75, 3.25 neutral):
        {
            "id": 6,
            "title": "Half Star Positive",
            "author": "Boundary Writer A",
            "rating": 3.5,
            "read_at": "2021-01-06",
        },
        {
            "id": 7,
            "title": "Quarter Star Positive",
            "author": "Boundary Writer B",
            "rating": 3.75,
            "read_at": "2021-01-07",
        },
        {
            "id": 8,
            "title": "Half Star Negative",
            "author": "Boundary Writer C",
            "rating": 2.5,
            "read_at": "2021-01-08",
        },
        {
            "id": 9,
            "title": "Quarter Star Negative",
            "author": "Boundary Writer D",
            "rating": 0.25,
            "read_at": "2021-01-09",
        },
        {
            "id": 10,
            "title": "Just Above Negative Cutoff",
            "author": "Boundary Writer E",
            "rating": 2.75,
            "read_at": "2021-01-10",
        },
        {
            "id": 11,
            "title": "Just Below Positive Cutoff",
            "author": "Boundary Writer F",
            "rating": 3.25,
            "read_at": "2021-01-11",
        },
    ]
    for idx in range(12, 56):
        history.append(
            {
                "id": idx,
                "title": f"Filler Read {idx}",
                "author": f"Filler Author {idx % 9}",
                "rating": [0.5, 1.75, 2.5, 3.0, 3.5, 4.25, 5.0][idx % 7],
                "read_at": (origin + timedelta(days=idx)).isoformat(),
            }
        )

    queries = [
        # Shares BOTH Neil Gaiman and Terry Pratchett with read #1 (must deduplicate index 0):
        {
            "id": 501,
            "title": "New Gaiman Pratchett Collaboration",
            "author": "Neil Gaiman, Terry Pratchett",
            "source_weight": 1.15,
            "catalog_confidence": 0.9,
            "description": "Collaborative comic fantasy novel " * 12,
            "genres": '["Fantasy", "Humor"]',
        },
        # Secondary author in additional_authors on candidate row:
        {
            "id": 502,
            "title": "Analytical Engine Notes",
            "author": "New Lead",
            "additional_authors": "Ada Lovelace, Charles Babbage",
            "source_weight": 1.0,
        },
        # Empty author and Unknown Author candidates:
        {
            "id": 503,
            "title": "Authorless Candidate",
            "author": "",
            "source_weight": 1.0,
        },
        {
            "id": 504,
            "title": "Unknown Author Candidate",
            "author": "Unknown Author",
            "source_weight": 0.85,
            "catalog_confidence": 0.0,
            "description": "",
            "genres": "[]",
        },
        {
            "id": 505,
            "title": "Boundary Author Followup",
            "author": "Boundary Writer A",
            "source_weight": 1.0,
        },
    ]

    history_vectors = rng.normal(size=(len(history), 8)).astype(np.float32)
    query_vectors = rng.normal(size=(len(queries), 8)).astype(np.float32)

    # Sort history by ID so similarity tie-breaking aligns directly with rank_candidates.
    ordered_pairs = sorted(zip(history, history_vectors), key=lambda pair: pair[0]["id"])
    ordered_history = [pair[0] for pair in ordered_pairs]
    ordered_hvecs = np.stack([pair[1] for pair in ordered_pairs]).astype(np.float32)

    served = rank_candidates(ordered_history, ordered_hvecs, queries, query_vectors)
    served_by_id = {row["id"]: float(row["score"]) for row in served}
    expected_scores = np.asarray([served_by_id[q["id"]] for q in queries], dtype=np.float64)

    exp_scores = np.round(
        ranking_experiments.scores_for_group(ordered_history, ordered_hvecs, queries, query_vectors)["current"],
        1,
    )
    _, ord_scores = ordinal.history_components(ordered_history, ordered_hvecs, queries, query_vectors)
    ord_served = np.round(ord_scores, 1)

    unit_h = ordered_hvecs / np.linalg.norm(ordered_hvecs, axis=1, keepdims=True)
    unit_q = query_vectors / np.linalg.norm(query_vectors, axis=1, keepdims=True)
    sims = unit_q @ unit_h.T
    facet_scores = np.asarray(
        [
            metric_facets.score_from_similarities(ordered_history, candidate, sims[idx])
            for idx, candidate in enumerate(queries)
        ],
        dtype=np.float64,
    )

    np.testing.assert_array_equal(exp_scores, expected_scores)
    np.testing.assert_array_equal(ord_served, expected_scores)
    np.testing.assert_array_equal(facet_scores, expected_scores)

    # Also verify evaluate_next_five.build_features and build_rich_features preserve additional_authors with 0 mismatches.
    corpus_reads = []
    corpus_embeddings = []
    rich_read_vecs = []
    rich_query_vecs = []
    for idx in range(28):
        day_str = (date(2022, 1, 1) + timedelta(days=idx)).isoformat()
        author = "" if idx % 9 == 0 else f"Primary Writer {idx % 4}"
        add_authors = "Coauthor Shared, Second Coauthor" if idx % 3 == 0 and author else ""
        rating = [0.25, 1.5, 2.5, 3.5, 4.25, 5.0][idx % 6]
        row = {
            "id": idx + 1,
            "title": f"Replay Book {idx + 1}",
            "author": author,
            "additional_authors": add_authors,
            "rating": rating,
            "read_at": day_str,
        }
        vec = rng.normal(size=6).astype(np.float32)
        vec /= np.linalg.norm(vec)
        corpus_reads.append(row)
        corpus_embeddings.append(_embedding_row("read", row, vec))
        r_vec = rng.normal(size=6).astype(np.float32)
        q_vec = rng.normal(size=6).astype(np.float32)
        rich_read_vecs.append(r_vec / np.linalg.norm(r_vec))
        rich_query_vecs.append(q_vec / np.linalg.norm(q_vec))

    corpus_path = tmp_path / "next_five_corpus.json"
    corpus_path.write_text(
        json.dumps(
            {
                "reads": corpus_reads,
                "embeddings": [
                    {**e, "vector": base64.b64encode(e["vector"]).decode("ascii")}
                    for e in corpus_embeddings
                ],
            }
        )
    )
    out_dir = tmp_path / "next_five_out"
    manifest = next_five.build_features(corpus_path, out_dir, "test", "v1", min_history=10)
    assert manifest["exact_ranker_parity"]["mismatches_at_served_precision"] == 0

    views_path = tmp_path / "frozen_views.npz"
    actual_ta = np.stack(
        [np.frombuffer(e["vector"], dtype=np.float32) for e in corpus_embeddings]
    )
    np.savez(
        views_path,
        read_ids=np.asarray([r["id"] for r in corpus_reads], dtype=np.int64),
        read_actual_ta=actual_ta,
        read_full=np.stack(rich_read_vecs),
        query_new_full=np.stack(rich_query_vecs),
        full_mask=np.ones(len(corpus_reads), dtype=bool),
    )
    rich_manifest = next_five.build_rich_features(
        corpus_path, out_dir, views_path, "test", "v1", min_history=10
    )
    assert rich_manifest["exact_ranker_parity"]["mismatches_at_served_precision"] == 0


def test_read_time_and_prepare_accept_partial_year_month_and_month_name_dates():
    """Requirement 5 & AC 3: Parse YYYY, YYYY[-/]MM, and month-name dates without undated exclusions."""
    assert ranking_eval.read_time("2024") == datetime(2024, 1, 1, tzinfo=UTC)
    assert ranking_eval.read_time("2024-06") == datetime(2024, 6, 1, tzinfo=UTC)
    assert ranking_eval.read_time("2024/06") == datetime(2024, 6, 1, tzinfo=UTC)
    assert ranking_eval.read_time("June 15, 2024") == datetime(2024, 6, 15, tzinfo=UTC)
    assert ranking_eval.read_time("Jun 15, 2024") == datetime(2024, 6, 15, tzinfo=UTC)
    assert ranking_eval.read_time("15 June 2024") == datetime(2024, 6, 15, tzinfo=UTC)
    assert ranking_eval.read_time("15 Jun 2024") == datetime(2024, 6, 15, tzinfo=UTC)
    assert ranking_eval.read_time("0999") is None
    assert ranking_eval.read_time("2024-13") is None
    assert ranking_eval.read_time("") is None

    date_samples = [
        "2020",
        "2021-03",
        "2021/07",
        "August 12, 2021",
        "Sep 04, 2021",
        "19 October 2021",
        "05 Nov 2021",
        "2022-01-15",
    ]
    reads = []
    embeddings = []
    for idx in range(16):
        item = {
            "id": idx + 1,
            "title": f"Partial Date Book {idx + 1}",
            "author": f"Author {idx % 5}",
            "rating": 4.5 if idx % 2 == 0 else 1.5,
            "read_at": date_samples[idx % len(date_samples)],
        }
        reads.append(item)
        embeddings.append(_embedding_row("read", item, _vec(1.0, float((idx % 5) + 1))))

    records, _, excluded = ranking_eval.prepare(
        {"reads": reads, "embeddings": embeddings}, "test", "v1", min_history=12
    )
    assert len(records) == 16
    assert excluded["undated"] == 0


def test_single_day_corpora_100_to_168_and_quarter_stars_complete_replays_and_preserve_large_cuts(tmp_path):
    """Requirements 4, 6, 7, Constraint 4 & AC 2, 4: Midsize 100-168 replays succeed; large cuts stay exact."""
    rng = np.random.default_rng(20261206)
    rating_cycle = [0.25, 3.75, 2.25, 4.75, 1.5, 5.0, 2.5, 4.25, 1.25, 3.5]

    def build_corpus(count: int):
        reads = []
        embeddings = []
        records = []
        start = datetime(2019, 1, 1, tzinfo=UTC)
        for idx in range(count):
            rating = 3.0 if idx == 0 else rating_cycle[idx % len(rating_cycle)]
            vec = (
                np.asarray([1.0, 0.15 * ((idx % 5) + 1), 0.05], dtype=np.float32)
                if rating >= 3.5
                else np.asarray([0.1, 1.0, 0.2 * ((idx % 4) + 1)], dtype=np.float32)
            ) + rng.normal(0.0, 0.03, size=3).astype(np.float32)
            vec /= np.linalg.norm(vec)
            dt = start + timedelta(days=idx)
            item = {
                "id": idx + 1,
                "title": f"Single Day Work {idx + 1}",
                "author": f"Writer {idx % 11}",
                "rating": rating,
                "read_at": dt.date().isoformat(),
            }
            reads.append(item)
            embeddings.append(_embedding_row("read", item, vec))
            records.append((dt, item, vec))
        return reads, embeddings, records

    for total_works, min_hist in ((100, 60), (120, 100), (168, 100)):
        reads, embeddings, records = build_corpus(total_works)
        corpus_file = tmp_path / f"corpus_{total_works}.json"
        corpus_file.write_text(
            json.dumps(
                {
                    "reads": reads,
                    "embeddings": [
                        {**e, "vector": base64.b64encode(e["vector"]).decode("ascii")}
                        for e in embeddings
                    ],
                }
            )
        )

        hist_report = historical.evaluate(records, min_history=min_hist)
        assert hist_report["counts"]["train"] > 0
        assert hist_report["counts"]["validation"] > 0
        assert hist_report["counts"]["test"] > 0

        _, _, ratings, _, predictions, parity = ranking_experiments.replay(
            records, min_history=min_hist
        )
        assert parity["mismatches_at_served_precision"] == 0
        _, cuts = historical.whole_day_cuts(records, min_history=min_hist)
        exp_eval = ranking_experiments.fit_evaluation(
            ratings, predictions, cuts, bootstrap_iterations=10, bootstrap_seed=7, minimum_history=min_hist
        )
        assert exp_eval["split"]["minimum_history"] == min_hist

        with threadpool_limits(limits=1):
            _, _, ord_ratings, ord_dates, base_X, current, _, ord_runtime = ordinal.extract_features(
                records, min_history=min_hist
            )
            assert ord_runtime["exact_ranker_parity"]["mismatches_at_served_precision"] == 0
            usable = np.isfinite(current)
            train_idx = np.flatnonzero(usable & (np.arange(len(records)) < cuts[0]))
            ord_model = ordinal.fit_ordinal(base_X[train_idx], ord_ratings[train_idx])
            assert ord_model["optimizer_success"] is True
            _, exp_expected, _ = ordinal.expanding_ordinal_replay(
                records, ord_dates, base_X, ord_ratings, usable, cuts[0], cuts[1]
            )
        assert np.isfinite(exp_expected[cuts[0]:]).all()

        out_dir = tmp_path / f"next5_{total_works}"
        nf_manifest = next_five.build_features(
            corpus_file, out_dir, "test", "v1", min_history=min_hist
        )
        assert len(nf_manifest["development_folds"]) == 3
        assert nf_manifest["exact_ranker_parity"]["mismatches_at_served_precision"] == 0

    # Also verify 100 works on default replay & direct development_folds without ValueError:
    _, _, records_100 = build_corpus(100)
    _, _, _, _, _, parity_100 = ranking_experiments.replay(records_100)
    assert parity_100["mismatches_at_served_precision"] == 0
    days_100 = np.arange(100, dtype=np.int64)
    folds_60 = next_five.development_folds(days_100, 60)
    assert [(f["evaluation_start"], f["evaluation_stop"]) for f in folds_60] == [
        (15, 30),
        (30, 45),
        (45, 60),
    ]

    # Constraint 4: Large corpora preserve exact 60/20/20 cuts and fixed 300/500/700 folds.
    _, _, records_200 = build_corpus(200)
    _, large_cuts = historical.whole_day_cuts(records_200)
    assert large_cuts == [120, 160]
    days_900 = np.arange(900, dtype=np.int64)
    folds_800 = next_five.development_folds(days_900, 800)
    assert [(f["evaluation_start"], f["evaluation_stop"]) for f in folds_800] == [
        (300, 500),
        (500, 700),
        (700, 800),
    ]


def test_unaudited_sqlite_and_json_candidates_emit_none_catalog_confidence_and_fail_strict_provenance(
    tmp_path, monkeypatch
):
    """Requirement 8, Constraints 2 & 3, AC 5: Missing candidate_quality rows emit NULL/None and fail strict checks."""
    sqlite_path = tmp_path / "unaudited.sqlite"
    json_path = tmp_path / "unaudited.json"

    reads = []
    embeddings = []
    for idx in range(12):
        item = {
            "id": idx + 1,
            "title": f"Read {idx + 1}",
            "author": f"Author {idx % 4}",
            "rating": 5.0 if idx % 2 == 0 else 1.0,
            "read_at": f"2024-01-{idx + 1:02d}",
            "created_at": "2024-02-01T00:00:00Z",
        }
        reads.append(item)
        embeddings.append(_embedding_row("read", item, _vec(1.0, float((idx % 3) + 1))))

    candidates = [
        {"id": 101, "title": "Audited Accepted", "author": "Writer A", "source_id": 1},
        {"id": 102, "title": "Audited Pending Zero", "author": "Writer B", "source_id": 1},
        {"id": 103, "title": "Unaudited Missing Quality Row", "author": "Writer C", "source_id": 1},
    ]
    quality_rows = [
        {"candidate_id": 101, "quality_status": "accepted", "quality_score": 0.91},
        {"candidate_id": 102, "quality_status": "pending", "quality_score": 0.0},
    ]
    sources = [{"id": 1, "name": "Feed", "weight": 1.0}]

    with sqlite3.connect(sqlite_path) as con:
        con.executescript(
            """
            CREATE TABLE sources (id INTEGER PRIMARY KEY, name TEXT, weight REAL);
            CREATE TABLE candidates (id INTEGER PRIMARY KEY, title TEXT, author TEXT, source_id INTEGER);
            CREATE TABLE candidate_quality (candidate_id INTEGER PRIMARY KEY, quality_status TEXT, quality_score REAL);
            CREATE TABLE reads (id INTEGER PRIMARY KEY, title TEXT, author TEXT, rating REAL, read_at TEXT, created_at TEXT);
            CREATE TABLE embeddings (
                entity_type TEXT, entity_id INTEGER, backend TEXT, model TEXT,
                vector BLOB, dimensions INTEGER, content_hash TEXT, updated_at TEXT
            );
            """
        )
        for s in sources:
            con.execute("INSERT INTO sources VALUES (:id,:name,:weight)", s)
        for c in candidates:
            con.execute("INSERT INTO candidates VALUES (:id,:title,:author,:source_id)", c)
        for q in quality_rows:
            con.execute(
                "INSERT INTO candidate_quality VALUES (:candidate_id,:quality_status,:quality_score)",
                q,
            )
        for r in reads:
            con.execute(
                "INSERT INTO reads VALUES (:id,:title,:author,:rating,:read_at,:created_at)", r
            )
        for emb in embeddings:
            con.execute(
                "INSERT INTO embeddings VALUES (:entity_type,:entity_id,:backend,:model,:vector,:dimensions,:content_hash,:updated_at)",
                emb,
            )
    os.chmod(sqlite_path, 0o400)

    json_path.write_text(
        json.dumps(
            {
                "sources": sources,
                "candidates": candidates,
                "candidate_quality": quality_rows,
                "reads": reads,
                "embeddings": [
                    {**e, "vector": base64.b64encode(e["vector"]).decode("ascii")}
                    for e in embeddings
                ],
            }
        )
    )

    sqlite_loaded = ranking_eval.load_corpus(sqlite_path)
    json_loaded = ranking_eval.load_corpus(json_path)

    sqlite_by_id = {c["id"]: c for c in sqlite_loaded["candidates"]}
    json_by_id = {c["id"]: c for c in json_loaded["candidates"]}

    assert sqlite_by_id[101]["catalog_confidence"] == pytest.approx(0.91)
    assert sqlite_by_id[102]["catalog_confidence"] == 0.0
    assert sqlite_by_id[103]["catalog_confidence"] is None
    assert json_by_id[101]["catalog_confidence"] == pytest.approx(0.91)
    assert json_by_id[102]["catalog_confidence"] == 0.0
    assert json_by_id[103]["catalog_confidence"] is None

    with pytest.raises(ValueError, match="Missing required candidate catalog provenance"):
        ranking_eval.assess_candidate_provenance(sqlite_loaded["candidates"], strict=True)

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "evaluate_ranking.py",
            str(sqlite_path),
            "--backend",
            "test",
            "--model",
            "v1",
            "--min-history",
            "10",
            "--require-catalog-provenance",
        ],
    )
    with pytest.raises(ValueError, match="Missing required candidate catalog provenance"):
        ranking_eval.main()
