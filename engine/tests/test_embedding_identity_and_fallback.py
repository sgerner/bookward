from __future__ import annotations

import asyncio
import json
from pathlib import Path

import numpy as np
import pytest

from afterword_engine import embeddings as embeddings_module
from afterword_engine import main as main_module
from afterword_engine.config import settings
from afterword_engine.database import connect, initialize, transaction
from afterword_engine.decision_evidence import (
    _embedding_configuration,
    build_decision_evidence,
    load_decision_evidence,
    verify_decision_evidence_replay,
)
from afterword_engine.embeddings import content_hash, resolve_embedding_target, vector_blob
from afterword_engine.interaction_personalization import load_cached_candidate_vectors
from afterword_engine.learning import create_recommendation_run, record_event_in_connection
from afterword_engine.maintenance import prune_stale_and_dismissed_embeddings
from afterword_engine.main import tracked_recommendations
from afterword_engine.scoring import document, score_all


class _StubEmbedder:
    def __init__(
        self,
        backend: str,
        model: str,
        vectors_by_text: dict[str, list[float]] | None = None,
        *,
        default_dim: int = 4,
    ):
        self.name = backend
        self.backend = backend
        self.model = model
        self._vectors_by_text = vectors_by_text or {}
        self._default_dim = default_dim

    async def embed(self, texts: list[str]) -> list[list[float]]:
        out = []
        for idx, text in enumerate(texts):
            if text in self._vectors_by_text:
                out.append(self._vectors_by_text[text])
            else:
                vec = [0.0] * self._default_dim
                vec[idx % self._default_dim] = 1.0
                out.append(vec)
        return out

    async def health(self) -> dict[str, object]:
        return {"ok": True, "checked": True, "model": self.model}


@pytest.fixture()
def database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "embedding-identity.db"))
    initialize(seed_demo=False)
    return settings.db


@pytest.mark.parametrize(
    ("backend", "expected_model"),
    [
        ("ollama", "qwen3-embedding:0.6b"),
        ("fastembed", "BAAI/bge-small-en-v1.5"),
        ("sentence-transformers", "sentence-transformers/all-MiniLM-L6-v2"),
    ],
)
def test_provider_default_resolution_matches_across_scoring_serving_maintenance_and_evidence(
    database,
    monkeypatch: pytest.MonkeyPatch,
    backend: str,
    expected_model: str,
):
    # Mirror compose.yaml / .env.example / config.py default sentinel model.
    monkeypatch.setattr(settings, "embedding_backend", backend)
    monkeypatch.setattr(settings, "embedding_model", "hashing-768")
    monkeypatch.setattr(settings, "embedding_url", "http://127.0.0.1:11434")

    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE is_default=1 LIMIT 1"
        ).fetchone()[0]
        con.execute(
            "INSERT INTO reads(title,author,rating,source) "
            "VALUES('Loved Space Novel','A. Reader',5,'manual')"
        )
        cand_a = con.execute(
            "INSERT INTO candidates(title,author,genres,description,status,source_id,normalized_key) "
            "VALUES('Orbital Horizon','Writer One',?,'Deep space exploration','new',?,?)",
            (json.dumps(["Science Fiction"]), source_id, "orbital horizon writer one"),
        ).lastrowid
        cand_b = con.execute(
            "INSERT INTO candidates(title,author,genres,description,status,source_id,normalized_key) "
            "VALUES('Orbital Echo','Writer Two',?,'Station diplomacy','new',?,?)",
            (json.dumps(["Science Fiction"]), source_id, "orbital echo writer two"),
        ).lastrowid
        interacted = con.execute(
            "INSERT INTO candidates(title,author,genres,description,status,source_id,normalized_key) "
            "VALUES('Saved Orbit','Writer Three',?,'Beloved space classic','saved',?,?)",
            (json.dumps(["Science Fiction"]), source_id, "saved orbit writer three"),
        ).lastrowid
        for cid in (cand_a, cand_b, interacted):
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',metadata_confidence=1 "
                "WHERE candidate_id=?",
                (cid,),
            )
        record_event_in_connection(
            con,
            event_key="saved-orbit-1",
            candidate_id=interacted,
            event_type="save",
            occurred_at="2026-10-01T12:00:00+00:00",
        )
        # Seed a stale local embedding row to verify maintenance preserves only the resolved active model.
        con.execute(
            "INSERT INTO embeddings(entity_type,entity_id,backend,model,vector,dimensions,content_hash) "
            "VALUES('candidate',?,'local','hashing-768',?,?,?)",
            (cand_a, vector_blob([1.0, 0.0, 0.0, 0.0]), 4, "stale-local"),
        )

    def fake_get_embedder(req_backend=None, req_model=None, req_url=None, req_api_key=None):
        resolved_b, resolved_m = resolve_embedding_target(req_backend, req_model)
        return _StubEmbedder(
            resolved_b,
            resolved_m,
            {
                document(
                    {
                        "title": "Orbital Horizon",
                        "author": "Writer One",
                        "genres": json.dumps(["Science Fiction"]),
                        "description": "Deep space exploration",
                    }
                ): [1.0, 0.0, 0.0, 0.0],
                document(
                    {
                        "title": "Orbital Echo",
                        "author": "Writer Two",
                        "genres": json.dumps(["Science Fiction"]),
                        "description": "Station diplomacy",
                    }
                ): [0.0, 1.0, 0.0, 0.0],
                document(
                    {
                        "title": "Saved Orbit",
                        "author": "Writer Three",
                        "genres": json.dumps(["Science Fiction"]),
                        "description": "Beloved space classic",
                    }
                ): [1.0, 0.0, 0.0, 0.0],
            },
        )

    monkeypatch.setattr("afterword_engine.scoring.get_embedder", fake_get_embedder)
    scored = asyncio.run(score_all())
    assert scored == 3

    # Serving paths must never instantiate an embedder and must reuse the single supplied connection.
    def fail_embedder(*_args, **_kwargs):
        raise AssertionError("Serving path must never instantiate an embedder")

    monkeypatch.setattr(embeddings_module, "get_embedder", fail_embedder)
    monkeypatch.setattr(main_module, "get_embedder", fail_embedder)

    retention = prune_stale_and_dismissed_embeddings()
    assert retention["removed_stale_model"] == 1

    expected_safe_model = (
        expected_model.replace("/", "_") if "/" in expected_model else expected_model
    )
    with connect() as con:
        cfg_backend, cfg_model = _embedding_configuration(con)
        assert cfg_backend == backend
        assert cfg_model

        def fail_unscoped_rows(*_args, **_kwargs):
            raise AssertionError("Vector lookup must reuse supplied connection")

        monkeypatch.setattr(
            "afterword_engine.interaction_personalization.rows",
            fail_unscoped_rows,
        )

        served, run_id = tracked_recommendations(
            status="recommended",
            limit=5,
            connection=con,
        )
        assert len(served) == 2
        assert run_id

    with connect() as con:
        loaded = load_decision_evidence(con, run_id)
        assert loaded is not None
        assert loaded["capture_status"] == "complete"
        decision = loaded["decision"]
        assert decision["policy"]["embedding_backend"] == backend
        assert decision["policy"]["embedding_model"] == cfg_model
        assert expected_safe_model or cfg_model == expected_model
        assert decision["vectors"]
        assert {v["backend"] for v in decision["vectors"]} == {backend}
        assert {v["model"] for v in decision["vectors"]} == {cfg_model}
        assert {v["source_hash_status"] for v in decision["vectors"]} == {"cache_match"}
        assert verify_decision_evidence_replay(loaded)["matches_archived"] is True


@pytest.mark.parametrize("lagging", ["none", "candidates", "feedback", "both"])
def test_only_current_documents_influence_semantic_feedback_and_variety(database, lagging):
    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE is_default=1 LIMIT 1"
        ).fetchone()[0]
        con.executemany(
            "INSERT INTO settings(key,value) VALUES(?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            [("embedding_backend", "ollama"), ("embedding_model", "qwen3-embedding:0.6b")],
        )
        # 3 recommended candidates + 10 interacted candidates (5 saved, 5 rejected so E12 activates):
        # 1 & 2 are near-duplicates in vector space (cosine > 0.75 E16 threshold) and match saved events.
        # When current, the first pair are near duplicates and the third
        # book is orthogonal, so it replaces the second on a two-book page.
        specs: list[tuple[str, str, str, float, list[float]]] = [
            ("Starship Alpha", "Author A", "recommended", 80.0, [1.0, 0.0, 0.0, 0.0]),
            ("Starship Beta", "Author B", "recommended", 79.0, [0.99, 0.14, 0.0, 0.0]),
            ("Garden Almanac", "Author C", "recommended", 78.5, [0.0, 0.0, 1.0, 0.0]),
        ]
        for s_idx in range(5):
            specs.append(
                (
                    f"Starship Saved {s_idx}",
                    f"Saved Author {s_idx}",
                    "saved",
                    0.0,
                    [1.0, 0.0, 0.0, 0.0],
                )
            )
        for r_idx in range(5):
            specs.append(
                (
                    f"Boring Manual {r_idx}",
                    f"Reject Author {r_idx}",
                    "rejected",
                    0.0,
                    [0.0, 1.0, 0.0, 0.0],
                )
            )
        ids: list[int] = []
        for idx, (title, author, status, score, vec) in enumerate(specs, start=1):
            genres = json.dumps(["UniqueGenre" + str(idx)])
            cid = con.execute(
                "INSERT INTO candidates("
                "title,author,genres,description,status,score,explanation,source_id,normalized_key"
                ") VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    title,
                    author,
                    genres,
                    f"Initial synopsis {idx}",
                    status,
                    score,
                    "Matches Space Opera",
                    source_id,
                    f"fallback test {idx}",
                ),
            ).lastrowid
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',metadata_confidence=1 "
                "WHERE candidate_id=?",
                (cid,),
            )
            initial_hash = content_hash(
                document(
                    {
                        "title": title,
                        "author": author,
                        "genres": genres,
                        "description": f"Initial synopsis {idx}",
                    }
                )
            )
            con.execute(
                "INSERT INTO embeddings(entity_type,entity_id,backend,model,vector,dimensions,content_hash) "
                "VALUES('candidate',?,'ollama','qwen3-embedding:0.6b',?,?,?)",
                (cid, vector_blob(vec), len(vec), initial_hash),
            )
            ids.append(cid)

        for s_idx, cid in enumerate(ids[3:8]):
            record_event_in_connection(
                con,
                event_key=f"saved-starship-{s_idx}",
                candidate_id=cid,
                event_type="save",
            )
        for r_idx, cid in enumerate(ids[8:13]):
            record_event_in_connection(
                con,
                event_key=f"rejected-manual-{r_idx}",
                candidate_id=cid,
                event_type="reject",
            )

        # Simulate mid-sync metadata update editing descriptions before rebuild/score_all runs.
        changed = set()
        if lagging in ("candidates", "both"):
            changed.update(ids[:2])
        if lagging in ("feedback", "both"):
            changed.add(ids[3])
        for cid in changed:
            con.execute(
                "UPDATE candidates SET description='Mid-sync expanded publisher synopsis' WHERE id=?",
                (cid,),
            )

    with connect() as con:
        served, run_id = tracked_recommendations(
            status="recommended",
            limit=2,
            connection=con,
        )

    expected = [ids[0], ids[1]] if ids[0] in changed else [ids[0], ids[2]]
    assert [int(item["id"]) for item in served] == expected
    assert run_id

    with connect() as con:
        loaded = load_decision_evidence(con, run_id)
        assert loaded is not None
        assert loaded["capture_status"] == "complete"
        ranking_diag = loaded["decision"]["policy"]["ranking"]
        slate_diag = loaded["decision"]["policy"]["discovery_slate"]
        if changed:
            assert ranking_diag["semantic_adjusted_candidates"] == 0
            assert float(served[0]["score"]) == 80.0
        else:
            assert ranking_diag["semantic_adjusted_candidates"] >= 2
            assert float(served[0]["score"]) > 80.0
        assert bool(slate_diag["similarity_swaps"]) == (ids[0] not in changed)
        vectors = loaded["decision"]["vectors"]
        assert {int(v["entity_id"]) for v in vectors} == set(ids) - changed
        assert {v["source_hash_status"] for v in vectors} == {"cache_match"}
        assert {v["dimension_status"] for v in vectors} == {"cache_match"}
        assert loaded["decision"]["policy"]["version"].endswith("-slate-v6")
        replay_check = verify_decision_evidence_replay(loaded)
        assert replay_check["matches_archived"] is True
        assert replay_check["max_score_drift"] == 0.0


def test_current_vectors_require_complete_matching_documents_and_valid_dimensions(
    database,
):
    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE is_default=1 LIMIT 1"
        ).fetchone()[0]

        def _insert_candidate(slug: str, desc: str = "New desc") -> dict[str, object]:
            cid = con.execute(
                "INSERT INTO candidates(title,author,genres,description,status,source_id,normalized_key) "
                "VALUES(?,?, '[]', ?, 'recommended', ?, ?)",
                (f"Book {slug}", f"Author {slug}", desc, source_id, f"book-{slug}"),
            ).lastrowid
            return {
                "id": int(cid),
                "title": f"Book {slug}",
                "author": f"Author {slug}",
                "genres": "[]",
                "description": desc,
            }

        fresh_item = _insert_candidate("fresh", "Desc fresh")
        lagging_item = _insert_candidate("good-fb")
        different_size = _insert_candidate("wrong-dim")
        corrupt_col_dim = _insert_candidate("corrupt-col")
        zero_col_dim = _insert_candidate("zero-col")
        zero_norm_item = _insert_candidate("zero-norm")
        nan_item = _insert_candidate("nan")
        collided_event_item = {
            **lagging_item,
            "candidate_id": int(lagging_item["id"]) + 9999,
        }

        con.executemany(
            "INSERT INTO embeddings(entity_type,entity_id,backend,model,vector,dimensions,content_hash) "
            "VALUES('candidate',?,'local','hashing-768',?,?,?)",
            [
                (
                    fresh_item["id"],
                    vector_blob([1.0, 0.0, 0.0, 0.0]),
                    4,
                    content_hash(document(fresh_item)),
                ),
                (
                    lagging_item["id"],
                    vector_blob([0.0, 1.0, 0.0, 0.0]),
                    4,
                    "lagging-valid-hash",
                ),
                (
                    different_size["id"],
                    vector_blob([1.0, 0.0]),
                    2,
                    content_hash(document(different_size)),
                ),
                # Stored dimensions=4 disagrees with 2-float payload.
                (
                    corrupt_col_dim["id"],
                    vector_blob([1.0, 0.0]),
                    4,
                    content_hash(document(corrupt_col_dim)),
                ),
                # Stored dimensions=0 disagrees with 4-float payload.
                (
                    zero_col_dim["id"],
                    vector_blob([0.0, 0.0, 1.0, 0.0]),
                    0,
                    content_hash(document(zero_col_dim)),
                ),
                (
                    zero_norm_item["id"],
                    vector_blob([0.0, 0.0, 0.0, 0.0]),
                    4,
                    content_hash(document(zero_norm_item)),
                ),
                (
                    nan_item["id"],
                    vector_blob([1.0, float("nan"), 0.0, 0.0]),
                    4,
                    content_hash(document(nan_item)),
                ),
            ],
        )

    with connect() as con:
        loaded = load_cached_candidate_vectors(
            [
                fresh_item,
                lagging_item,
                corrupt_col_dim,
                zero_col_dim,
                zero_norm_item,
                nan_item,
            ],
            connection=con,
        )
        assert set(loaded) == {int(fresh_item["id"])}
        assert set(load_cached_candidate_vectors([{**fresh_item, "rating": 3}], con)) == {fresh_item["id"]}
        conflicting = {**fresh_item, "candidate_id": fresh_item["id"], "description": "Changed"}
        for docs in ((fresh_item, conflicting), (conflicting, fresh_item)):
            disputed = load_cached_candidate_vectors(docs, con)
            assert not disputed and fresh_item["id"] not in disputed.document_hashes
        # Representations that produce the same embedding input can share a vector.
        equivalent = {**fresh_item, "genres": [], "candidate_id": fresh_item["id"]}
        assert set(load_cached_candidate_vectors([fresh_item, equivalent], con)) == {fresh_item["id"]}
        for field in ("title", "author", "description", "genres"):
            incomplete = {k: v for k, v in fresh_item.items() if k != field}
            assert not load_cached_candidate_vectors([fresh_item, incomplete], con)
            changed_item = {**fresh_item, field: '["mystery"]' if field == "genres" else "Edited"}
            assert not load_cached_candidate_vectors([changed_item], con)
        # Event rows whose id collides with another candidate_id must be ignored.
        assert load_cached_candidate_vectors([collided_event_item], connection=con) == {}

        # Two current entries for this model disagree about the dimensions.
        assert load_cached_candidate_vectors([fresh_item, different_size], connection=con) == {}

    # Even a matching dimension across the whole model cannot validate stale text.
    with transaction() as con:
        con.execute(
            "DELETE FROM embeddings WHERE entity_type='candidate' AND entity_id=?",
            (different_size["id"],),
        )
        read_id = con.execute(
            "INSERT INTO reads(title,author,rating,source) VALUES('Read Anchor','R. Author',5,'manual')"
        ).lastrowid
        con.execute(
            "INSERT INTO embeddings(entity_type,entity_id,backend,model,vector,dimensions,content_hash) "
            "VALUES('read',?,'local','hashing-768',?,4,'read-hash')",
            (read_id, vector_blob([0.5, 0.5, 0.0, 0.0])),
        )

    with connect() as con:
        stale_only = load_cached_candidate_vectors([lagging_item], connection=con)
        assert not stale_only

        # Direct decision-evidence provenance round-trip for cache_row_missing and dimension mismatch.
        missing_row_item = {
            **different_size,
            "status": "recommended",
            "score": 71.0,
        }
        corrupt_dim_item = {
            **corrupt_col_dim,
            "description": "Changed since the malformed vector was stored",
            "status": "recommended",
            "score": 72.0,
        }
        direct_evidence = build_decision_evidence(
            con,
            base_pool=[corrupt_dim_item, missing_row_item],
            personalized_pool=[corrupt_dim_item, missing_row_item],
            final_pool=[corrupt_dim_item, missing_row_item],
            interaction_events=[],
            cached_vectors={
                int(corrupt_dim_item["id"]): np.asarray([1.0, 0.0], dtype=np.float32),
                int(missing_row_item["id"]): np.asarray([0.0, 1.0], dtype=np.float32),
            },
            ranking_metadata={},
            discovery_slate_metadata={},
            request_context={"ranking_at": "2026-10-02T19:37:00+00:00"},
        )
    direct_run = create_recommendation_run(
        [corrupt_dim_item, missing_row_item], decision_evidence=direct_evidence
    )
    with connect() as con:
        persisted = load_decision_evidence(con, direct_run)
        assert persisted is not None
        by_id = {int(v["entity_id"]): v for v in persisted["decision"]["vectors"]}
        assert by_id[int(corrupt_dim_item["id"])]["source_hash_status"] == "cache_mismatch"
        assert by_id[int(corrupt_dim_item["id"])]["dimension_status"] == "cache_mismatch"
        assert by_id[int(corrupt_dim_item["id"])]["stored_cache_dimensions"] == 4
        assert by_id[int(missing_row_item["id"])]["source_hash_status"] == "cache_row_missing"
        assert by_id[int(missing_row_item["id"])]["dimension_status"] == "cache_row_missing"


def test_backend_and_model_mismatch_never_serves_stale_vectors(database):
    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE is_default=1 LIMIT 1"
        ).fetchone()[0]
        cid = con.execute(
            "INSERT INTO candidates(title,author,genres,description,status,score,source_id,normalized_key) "
            "VALUES('Cross Model Book','Author X','[]','Synopsis','recommended',82.0,?,'cross-model-book')",
            (source_id,),
        ).lastrowid
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',metadata_confidence=1 "
            "WHERE candidate_id=?",
            (cid,),
        )
        candidate = {
            "id": int(cid),
            "title": "Cross Model Book",
            "author": "Author X",
            "genres": "[]",
            "description": "Synopsis",
        }
        doc_hash = content_hash(document(candidate))
        # Seed cached vectors for ('local', 'hashing-768') and ('ollama', 'qwen3-embedding:0.6b').
        con.executemany(
            "INSERT INTO embeddings(entity_type,entity_id,backend,model,vector,dimensions,content_hash) "
            "VALUES('candidate',?,?,?,?,?,?)",
            [
                (
                    cid,
                    "local",
                    "hashing-768",
                    vector_blob([1.0, 0.0, 0.0, 0.0]),
                    4,
                    doc_hash,
                ),
                (
                    cid,
                    "ollama",
                    "qwen3-embedding:0.6b",
                    vector_blob([0.0, 1.0, 0.0, 0.0]),
                    4,
                    doc_hash,
                ),
            ],
        )

    for backend, model, expected_resolved in [
        # Same backend ('ollama'), different model -> must not serve qwen3-embedding:0.6b.
        ("ollama", "nomic-embed-text", ("ollama", "nomic-embed-text")),
        # Different backend ('fastembed') with leftover local sentinel -> resolves to BAAI/bge-small-en-v1.5, must not serve local/hashing-768.
        ("fastembed", "hashing-768", ("fastembed", "BAAI/bge-small-en-v1.5")),
        # Unconfigured openai-compatible with leftover local sentinel -> resolves to ('openai-compatible', ''), must not serve local/hashing-768.
        ("openai-compatible", "hashing-768", ("openai-compatible", "")),
        ("openai-compatible", "", ("openai-compatible", "")),
    ]:
        with transaction() as con:
            con.executemany(
                "INSERT INTO settings(key,value) VALUES(?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                [("embedding_backend", backend), ("embedding_model", model)],
            )
        with connect() as con:
            vectors = load_cached_candidate_vectors([candidate], connection=con)
            assert dict(vectors) == {}
            assert (
                getattr(vectors, "embedding_backend", None),
                getattr(vectors, "embedding_model", None),
            ) == expected_resolved
            assert getattr(vectors, "document_hashes", None) == {int(cid): doc_hash}
            assert getattr(vectors, "queried_ids", None) == frozenset({int(cid)})

            served, run_id = tracked_recommendations(
                status="recommended",
                limit=5,
                connection=con,
            )
            assert [int(item["id"]) for item in served] == [int(cid)]
            loaded = load_decision_evidence(con, run_id)
            assert loaded is not None
            assert loaded["decision"]["vectors"] == []
            assert verify_decision_evidence_replay(loaded)["matches_archived"] is True


def test_replay_provenance_through_embedding_configuration_change(
    database,
    monkeypatch: pytest.MonkeyPatch,
):
    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE is_default=1 LIMIT 1"
        ).fetchone()[0]
        con.executemany(
            "INSERT INTO settings(key,value) VALUES(?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            [("embedding_backend", "ollama"), ("embedding_model", "qwen3-embedding:0.6b")],
        )
        con.execute(
            "INSERT INTO reads(title,author,rating,source) "
            "VALUES('Galactic Odyssey','Classic Reader',5,'manual')"
        )

        # 3 unread candidates + 10 interacted candidates (5 saved, 5 rejected) so E12 + E16 both engage.
        rec_specs = [
            ("Nebula Prime", "Writer Alpha", "Space opera fleet flagship"),
            ("Nebula Twin", "Writer Beta", "Space opera sister flagship"),
            ("Botanical Treatise", "Writer Gamma", "Quiet greenhouse flora"),
        ]
        rec_ids: list[int] = []
        for idx, (title, author, desc) in enumerate(rec_specs, start=1):
            cid = con.execute(
                "INSERT INTO candidates(title,author,genres,description,status,source_id,normalized_key) "
                "VALUES(?,?,?,?, 'new', ?, ?)",
                (
                    title,
                    author,
                    json.dumps([f"Genre-{idx}"]),
                    desc,
                    source_id,
                    f"cfg-change-rec-{idx}",
                ),
            ).lastrowid
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',metadata_confidence=1 "
                "WHERE candidate_id=?",
                (cid,),
            )
            rec_ids.append(int(cid))

        saved_ids: list[int] = []
        rejected_ids: list[int] = []
        for s_idx in range(5):
            cid = con.execute(
                "INSERT INTO candidates(title,author,genres,description,status,source_id,normalized_key) "
                "VALUES(?,?,?,?, 'saved', ?, ?)",
                (
                    f"Saved Fleet {s_idx}",
                    f"Saved Writer {s_idx}",
                    json.dumps([f"SavedGenre-{s_idx}"]),
                    "Loved space opera",
                    source_id,
                    f"cfg-change-saved-{s_idx}",
                ),
            ).lastrowid
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',metadata_confidence=1 "
                "WHERE candidate_id=?",
                (cid,),
            )
            record_event_in_connection(
                con,
                event_key=f"cfg-save-{s_idx}",
                candidate_id=cid,
                event_type="save",
                occurred_at="2026-10-01T10:00:00+00:00",
            )
            saved_ids.append(int(cid))

        for r_idx in range(5):
            cid = con.execute(
                "INSERT INTO candidates(title,author,genres,description,status,source_id,normalized_key) "
                "VALUES(?,?,?,?, 'rejected', ?, ?)",
                (
                    f"Rejected Ledger {r_idx}",
                    f"Rejected Writer {r_idx}",
                    json.dumps([f"RejectGenre-{r_idx}"]),
                    "Disliked accounting manual",
                    source_id,
                    f"cfg-change-reject-{r_idx}",
                ),
            ).lastrowid
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',metadata_confidence=1 "
                "WHERE candidate_id=?",
                (cid,),
            )
            record_event_in_connection(
                con,
                event_key=f"cfg-reject-{r_idx}",
                candidate_id=cid,
                event_type="reject",
                occurred_at="2026-10-01T10:05:00+00:00",
            )
            rejected_ids.append(int(cid))

    # Phase 1: Score under Config A ('ollama' / 'qwen3-embedding:0.6b', 4-dim vectors).
    def embedder_config_a(req_backend=None, req_model=None, req_url=None, req_api_key=None):
        resolved_b, resolved_m = resolve_embedding_target(req_backend, req_model)

        class _ConfigAEmbedder(_StubEmbedder):
            async def embed(self, texts: list[str]) -> list[list[float]]:
                vectors: list[list[float]] = []
                for text in texts:
                    if "Galactic Odyssey" in text:
                        vectors.append([0.8, 0.0, 0.6, 0.0])
                    elif "Nebula Prime" in text or "Saved Fleet" in text:
                        vectors.append([1.0, 0.0, 0.0, 0.0])
                    elif "Nebula Twin" in text:
                        vectors.append([0.99, 0.141, 0.0, 0.0])
                    elif "Botanical Treatise" in text:
                        vectors.append([0.28, 0.0, 0.96, 0.0])
                    else:
                        vectors.append([0.0, 1.0, 0.0, 0.0])
                return vectors

        return _ConfigAEmbedder(resolved_b, resolved_m, default_dim=4)

    monkeypatch.setattr("afterword_engine.scoring.get_embedder", embedder_config_a)
    assert asyncio.run(score_all("ollama", "qwen3-embedding:0.6b")) == 8

    with transaction() as con:
        prior_prime_hash = con.execute(
            "SELECT content_hash FROM embeddings "
            "WHERE entity_type='candidate' AND entity_id=? "
            "AND backend='ollama' AND model='qwen3-embedding:0.6b'",
            (rec_ids[0],),
        ).fetchone()[0]
        # Trigger mid-sync text edit on Nebula Prime so Run 1 exercises fallback serving + stale_batch_input.
        con.execute(
            "UPDATE candidates SET description='Expanded space opera fleet flagship edition' WHERE id=?",
            (rec_ids[0],),
        )

    # Recreate the original v5 input explicitly. A v5 run could use the old
    # vector during a text edit. Only replay should see that vector today.
    from afterword_engine import decision_evidence, learning

    def legacy_vectors(items, connection):
        vectors = load_cached_candidate_vectors(items, connection)
        cid = rec_ids[0]
        assert cid not in vectors
        row = connection.execute(
            "SELECT vector,dimensions,content_hash FROM embeddings WHERE entity_type='candidate' "
            "AND entity_id=? AND backend=? AND model=?",
            (cid, vectors.embedding_backend, vectors.embedding_model),
        ).fetchone()
        vectors[cid] = np.frombuffer(row["vector"], dtype=np.float32).copy()
        vectors.embedding_rows[cid] = (row["content_hash"], row["dimensions"])
        return vectors

    legacy_policy = "rating-kernel-recency-era-confidence-interaction-installation-slate-v5"
    with monkeypatch.context() as old, connect() as con:
        old.setattr(decision_evidence, "POLICY_VERSION", legacy_policy)
        old.setattr(learning, "POLICY_VERSION", legacy_policy)
        old.setattr(main_module, "load_cached_candidate_vectors", legacy_vectors)
        served_before, run_before_switch = tracked_recommendations(
            status="recommended",
            limit=2,
            connection=con,
        )
    # E16 swaps near-duplicate Nebula Twin out in favor of Botanical Treatise.
    assert [int(item["id"]) for item in served_before] == [rec_ids[0], rec_ids[2]]

    # Phase 2: Change embedding configuration to Config B ('fastembed' / 'BAAI/bge-small-en-v1.5')
    # BEFORE rebuild runs (embeddings table still holds only Config A 4-dim vectors).
    with transaction() as con:
        con.executemany(
            "INSERT INTO settings(key,value) VALUES(?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            [("embedding_backend", "fastembed"), ("embedding_model", "hashing-768")],
        )

    with connect() as con:
        expected_b_backend, expected_b_model = _embedding_configuration(con)
        served_transition, run_during_transition = tracked_recommendations(
            status="recommended",
            limit=2,
            connection=con,
        )
        loaded_transition = load_decision_evidence(con, run_during_transition)
        assert loaded_transition is not None
        transition_decision = loaded_transition["decision"]
        # Stale Config A vectors must NOT be served during transition.
        assert transition_decision["vectors"] == []
        assert transition_decision["policy"]["embedding_backend"] == expected_b_backend
        assert transition_decision["policy"]["embedding_model"] == expected_b_model
        assert transition_decision["policy"]["ranking"]["semantic_adjusted_candidates"] == 0
        assert transition_decision["policy"]["discovery_slate"]["similarity_swaps"] == 0
        assert transition_decision["base_score_provenance"]["derivation_status"] == "complete"
        assert transition_decision["base_score_provenance"]["stale_input_candidate_count"] == 1
        assert len(served_transition) == 2
        assert verify_decision_evidence_replay(loaded_transition)["matches_archived"] is True

    # Phase 3: Rebuild/rescore under Config B (6-dim vectors) and prune stale Config A cache rows.
    def embedder_config_b(req_backend=None, req_model=None, req_url=None, req_api_key=None):
        resolved_b, resolved_m = resolve_embedding_target(req_backend, req_model)

        class _ConfigBEmbedder(_StubEmbedder):
            async def embed(self, texts: list[str]) -> list[list[float]]:
                vectors: list[list[float]] = []
                for text in texts:
                    if "Galactic Odyssey" in text or "Botanical Treatise" in text or "Saved Fleet" in text:
                        vectors.append([0.0, 0.0, 1.0, 0.0, 0.5, 0.0])
                    elif "Nebula Prime" in text:
                        vectors.append([1.0, 0.0, 0.0, 0.0, 0.0, 0.5])
                    elif "Nebula Twin" in text:
                        vectors.append([0.0, 1.0, 0.0, 0.0, 0.0, 0.5])
                    else:
                        vectors.append([0.0, 0.0, 0.0, 1.0, 0.0, 0.0])
                return vectors

        return _ConfigBEmbedder(resolved_b, resolved_m, default_dim=6)

    monkeypatch.setattr("afterword_engine.scoring.get_embedder", embedder_config_b)
    assert asyncio.run(score_all("fastembed", "hashing-768")) == 8
    pruned = prune_stale_and_dismissed_embeddings()
    assert pruned["removed_stale_model"] > 0

    with connect() as con:
        remaining_models = {
            (str(r["backend"]), str(r["model"]), int(r["dimensions"]))
            for r in con.execute(
                "SELECT DISTINCT backend, model, dimensions FROM embeddings"
            ).fetchall()
        }
        assert remaining_models == {("fastembed", "BAAI/bge-small-en-v1.5", 6)}

        served_after, run_after_rebuild = tracked_recommendations(
            status="recommended",
            limit=2,
            connection=con,
        )
        assert len(served_after) == 2
        loaded_after = load_decision_evidence(con, run_after_rebuild)
        assert loaded_after is not None
        after_decision = loaded_after["decision"]
        assert after_decision["policy"]["embedding_backend"] == expected_b_backend
        assert after_decision["policy"]["embedding_model"] == expected_b_model
        assert after_decision["vectors"]
        assert {
            (v["backend"], v["model"], int(v["dimensions"]), v["source_hash_status"])
            for v in after_decision["vectors"]
        } == {(expected_b_backend, expected_b_model, 6, "cache_match")}
        assert verify_decision_evidence_replay(loaded_after)["matches_archived"] is True

    # Mutate live catalog rows further to ensure historical replay relies strictly on archived evidence.
    with transaction() as con:
        con.execute(
            "UPDATE candidates SET description='Completely rewritten post-rebuild catalog copy', score=12.5"
        )

    # Phase 4: Reload and replay Run 1 (Config A with fallback cache_mismatch) and Run 2 (Config B pre-rebuild)
    # after Config A embeddings were wiped and catalog rows were rewritten.
    with connect() as con:
        reloaded_before = load_decision_evidence(con, run_before_switch)
        assert reloaded_before is not None
        before_decision = reloaded_before["decision"]
        assert before_decision["policy"]["version"] == legacy_policy
        assert before_decision["policy"]["embedding_backend"] == "ollama"
        assert before_decision["policy"]["embedding_model"] == "qwen3-embedding:0.6b"
        before_vectors = {
            int(v["entity_id"]): v
            for v in before_decision["vectors"]
            if v["entity_type"] == "candidate"
        }
        assert {
            (v["backend"], v["model"], int(v["dimensions"]))
            for v in before_decision["vectors"]
        } == {("ollama", "qwen3-embedding:0.6b", 4)}
        assert before_vectors[rec_ids[0]]["source_hash_status"] == "cache_mismatch"
        assert before_vectors[rec_ids[0]]["stored_cache_content_hash"] == prior_prime_hash
        assert before_vectors[rec_ids[2]]["source_hash_status"] == "cache_match"

        replay_before = verify_decision_evidence_replay(reloaded_before)
        assert replay_before["matches_archived"] is True
        assert replay_before["max_score_drift"] == 0.0

        reloaded_transition = load_decision_evidence(con, run_during_transition)
        assert reloaded_transition is not None
        replay_transition = verify_decision_evidence_replay(reloaded_transition)
        assert replay_transition["matches_archived"] is True
        assert replay_transition["max_score_drift"] == 0.0
