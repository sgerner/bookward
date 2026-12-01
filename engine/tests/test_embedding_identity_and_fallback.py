from __future__ import annotations

import asyncio
import json
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from auth_helpers import authenticated_headers
from afterword_engine import embeddings as embeddings_module
from afterword_engine import database as database_module
from afterword_engine import main as main_module
from afterword_engine.config import settings
from afterword_engine.database import connect, initialize, transaction
from afterword_engine.decision_evidence import (
    _embedding_configuration,
    load_decision_evidence,
)
from afterword_engine.embeddings import content_hash, resolve_embedding_target, vector_blob
from afterword_engine.ingestion import (
    METADATA_NORMALIZATION_VERSION,
    refresh_missing_candidate_metadata,
)
from afterword_engine.interaction_personalization import load_cached_candidate_vectors
from afterword_engine.learning import record_event_in_connection
from afterword_engine.maintenance import prune_stale_and_dismissed_embeddings
from afterword_engine.main import app, handle_job, safe_settings, tracked_recommendations
from afterword_engine.scoring import document, score_all


class _StubEmbedder:
    def __init__(self, backend: str, model: str, vectors_by_text: dict[str, list[float]] | None = None):
        self.name = backend
        self.backend = backend
        self.model = model
        self._vectors_by_text = vectors_by_text or {}

    async def embed(self, texts: list[str]) -> list[list[float]]:
        out = []
        for idx, text in enumerate(texts):
            if text in self._vectors_by_text:
                out.append(self._vectors_by_text[text])
            else:
                vec = [0.0, 0.0, 0.0, 0.0]
                vec[idx % 4] = 1.0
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
    ],
)
def test_provider_default_resolution_matches_across_scoring_serving_settings_maintenance_and_evidence(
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
        # Seed a stale local embedding row to verify maintenance preserves the resolved active model.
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
    assert scored == 2

    # Serving paths must never instantiate an embedder and must reuse the single supplied connection.
    def fail_embedder(*_args, **_kwargs):
        raise AssertionError("Serving path must never instantiate an embedder")

    monkeypatch.setattr(embeddings_module, "get_embedder", fail_embedder)
    monkeypatch.setattr(main_module, "get_embedder", fail_embedder)

    retention = prune_stale_and_dismissed_embeddings()
    assert retention["removed_stale_model"] == 1

    with connect() as con:
        assert _embedding_configuration(con) == (backend, expected_model)
        exposed = safe_settings(include_api_tokens=False, connection=con)
        assert exposed["embedding_backend"] == backend
        assert exposed["embedding_model"] == expected_model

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
        assert decision["policy"]["embedding_model"] == expected_model
        assert decision["vectors"]
        assert {v["backend"] for v in decision["vectors"]} == {backend}
        assert {v["model"] for v in decision["vectors"]} == {expected_model}
        assert {v["source_hash_status"] for v in decision["vectors"]} == {"cache_match"}


def test_settings_api_validates_openai_compatible_models_and_dedupes_rebuild_jobs(
    database,
    monkeypatch: pytest.MonkeyPatch,
):
    health_calls: list[tuple[str, str, str]] = []

    def fake_get_embedder(backend=None, model=None, url=None, api_key=None):
        resolved_b, resolved_m = resolve_embedding_target(backend, model)
        if resolved_b == "openai-compatible" and not resolved_m:
            raise ValueError("OpenAI-compatible providers require an explicit model name")
        health_calls.append((resolved_b, resolved_m, str(url or "")))
        return _StubEmbedder(resolved_b, resolved_m)

    monkeypatch.setattr(main_module, "get_embedder", fake_get_embedder)
    monkeypatch.setattr(settings, "embedding_allowed_hosts", "127.0.0.1")
    headers = authenticated_headers()

    with TestClient(app) as client:
        for invalid_payload in (
            {
                "embedding_backend": "openai-compatible",
                "embedding_model": "",
                "embedding_url": "http://127.0.0.1:8080/v1",
            },
            {
                "embedding_backend": "openai-compatible",
                "embedding_model": "hashing-768",
                "embedding_url": "http://127.0.0.1:8080/v1",
            },
            {
                "embedding_backend": "openai-compatible",
                "embedding_url": "http://127.0.0.1:8080/v1",
            },
        ):
            resp = client.put("/api/settings", json=invalid_payload, headers=headers)
            assert resp.status_code == 400
            assert "explicit model" in resp.json()["detail"].lower()

        assert health_calls == []

        # Switch to ollama with sentinel model -> resolves to qwen3-embedding:0.6b and queues 1 rebuild job.
        ollama_resp = client.put(
            "/api/settings",
            json={
                "embedding_backend": "ollama",
                "embedding_model": "hashing-768",
                "embedding_url": "http://127.0.0.1:11434",
            },
            headers=headers,
        )
        assert ollama_resp.status_code == 200
        first_job_id = ollama_resp.json()["job_id"]
        assert first_job_id is not None

        overview_settings = safe_settings(include_api_tokens=False)
        assert overview_settings["embedding_backend"] == "ollama"
        assert overview_settings["embedding_model"] == "qwen3-embedding:0.6b"

        # Switching URL before worker claims the queued rebuild job reuses the deduplicated queued job.
        url_resp = client.put(
            "/api/settings",
            json={
                "embedding_backend": "ollama",
                "embedding_model": "qwen3-embedding:0.6b",
                "embedding_url": "http://127.0.0.1:11435",
            },
            headers=headers,
        )
        assert url_resp.status_code == 200
        assert url_resp.json()["job_id"] == first_job_id

        with connect() as con:
            queued_rebuilds = con.execute(
                "SELECT id FROM jobs WHERE kind='rebuild_embeddings' AND status IN ('queued','running')"
            ).fetchall()
            assert len(queued_rebuilds) == 1

        # Librarr-only update must skip embedding checks and must not queue another rebuild job.
        calls_before_librarr = len(health_calls)
        monkeypatch.setattr(settings, "librarr_allowed_hosts", "127.0.0.1")
        librarr_resp = client.put(
            "/api/settings",
            json={
                "librarr_url": "http://127.0.0.1:5055",
                "librarr_api_key": "librarr-secret",
                "librarr_media_type": "ebook",
            },
            headers=headers,
        )
        assert librarr_resp.status_code == 200
        assert librarr_resp.json()["job_id"] is None
        assert librarr_resp.json()["embedding"]["checked"] is False
        assert len(health_calls) == calls_before_librarr


def test_metadata_job_counts_normalized_subjects_and_queues_rescore(database):
    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE is_default=1 LIMIT 1"
        ).fetchone()[0]
        candidate_id = con.execute(
            "INSERT INTO candidates("
            "title,author,genres,description,cover_url,source_url,release_date,date_kind,"
            "status,source_id,normalized_key"
            ") VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                "Clean Complete Metadata Book",
                "Complete Author",
                json.dumps(["813.54 | Science Fiction", "nyt:fiction=2025-01-01"]),
                "Already has a complete synopsis so no external lookup is needed.",
                "https://covers.openlibrary.org/b/id/12345-L.jpg",
                "https://openlibrary.org/works/OL123W",
                "2026-12-01",
                "publication",
                "recommended",
                source_id,
                "clean complete metadata book complete author",
            ),
        ).lastrowid
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',metadata_confidence=1,"
            "metadata_version=?,metadata_checked_at=CURRENT_TIMESTAMP "
            "WHERE candidate_id=?",
            (METADATA_NORMALIZATION_VERSION, candidate_id),
        )

    result = asyncio.run(handle_job("metadata"))
    assert result["metadata"] == 1
    assert result["score_job_id"] is not None

    with connect() as con:
        stored_genres = json.loads(
            con.execute(
                "SELECT genres FROM candidates WHERE id=?",
                (candidate_id,),
            ).fetchone()[0]
        )
        assert stored_genres == ["Science Fiction"]
        queued_score = con.execute(
            "SELECT id FROM jobs WHERE kind='score' AND status='queued'"
        ).fetchall()
        assert len(queued_score) == 1

    # Second pass is a fixed point (0 rows rewritten).
    assert asyncio.run(refresh_missing_candidate_metadata()) == 0


def test_score_all_refreshes_interaction_candidate_vectors_when_unread_pool_is_empty(
    database,
):
    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE is_default=1 LIMIT 1"
        ).fetchone()[0]
        saved_id = con.execute(
            "INSERT INTO candidates(title,author,genres,description,status,source_id,normalized_key) "
            "VALUES('Saved Only Candidate','Solo Author',?,'Updated synopsis','saved',?,?)",
            (json.dumps(["Mystery"]), source_id, "saved only candidate solo author"),
        ).lastrowid
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',metadata_confidence=1 "
            "WHERE candidate_id=?",
            (saved_id,),
        )
        record_event_in_connection(
            con,
            event_key="saved-only-1",
            candidate_id=saved_id,
            event_type="save",
            occurred_at="2026-10-02T10:00:00+00:00",
        )

    embedder = _StubEmbedder("local", "hashing-768")
    scored = asyncio.run(score_all(embedder=embedder))
    assert scored == 0

    with connect() as con:
        cached = con.execute(
            "SELECT content_hash, dimensions FROM embeddings "
            "WHERE entity_type='candidate' AND entity_id=? AND backend='local' AND model='hashing-768'",
            (saved_id,),
        ).fetchone()
        assert cached is not None
        expected_doc = document(
            {
                "title": "Saved Only Candidate",
                "author": "Solo Author",
                "genres": json.dumps(["Mystery"]),
                "description": "Updated synopsis",
            }
        )
        assert cached["content_hash"] == content_hash(expected_doc)
        assert int(cached["dimensions"]) == 4


def test_same_model_fallback_vectors_preserve_e12_and_e16_while_logging_cache_mismatch(
    database,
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
        # Create 3 recommended candidates + 10 interacted candidates (5 saved, 5 rejected so E12 _SEMANTIC_MIN_OBSERVATIONS=10 activates):
        # 1 & 2 are near-duplicates in vector space (cosine = 0.99 > 0.75 E16 threshold) and match saved events (E12 boost).
        # 3 is orthogonal in vector space so E16 swaps #2 out for #3 in a 2-slot slate!
        specs: list[tuple[str, str, str, float, list[float]]] = [
            ("Starship Alpha", "Author A", "recommended", 80.0, [1.0, 0.0, 0.0, 0.0]),
            ("Starship Beta", "Author B", "recommended", 79.0, [0.99, 0.14, 0.0, 0.0]),
            ("Garden Almanac", "Author C", "recommended", 78.5, [0.0, 0.0, 1.0, 0.0]),
        ]
        for s_idx in range(5):
            specs.append(
                (f"Starship Saved {s_idx}", f"Saved Author {s_idx}", "saved", 0.0, [1.0, 0.0, 0.0, 0.0])
            )
        for r_idx in range(5):
            specs.append(
                (f"Boring Manual {r_idx}", f"Reject Author {r_idx}", "rejected", 0.0, [0.0, 1.0, 0.0, 0.0])
            )
        ids: list[int] = []
        prior_hashes: dict[int, str] = {}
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
            prior_hashes[cid] = initial_hash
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

        # Simulate mid-sync scan_source / metadata update editing descriptions before score_all runs
        # on both recommended candidates and interacted candidates.
        for cid in (*ids[:2], ids[3]):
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

    assert [int(item["id"]) for item in served] == [ids[0], ids[2]]
    assert run_id

    with connect() as con:
        loaded = load_decision_evidence(con, run_id)
        assert loaded is not None
        assert loaded["capture_status"] == "complete"
        ranking_diag = loaded["decision"]["policy"]["ranking"]
        slate_diag = loaded["decision"]["policy"]["discovery_slate"]
        assert ranking_diag["semantic_adjusted_candidates"] >= 2
        assert slate_diag["similarity_swaps"] >= 1
        assert float(served[0]["score"]) > 80.0
        vectors_by_entity = {
            int(v["entity_id"]): v
            for v in loaded["decision"]["vectors"]
            if v["entity_type"] == "candidate"
        }
        assert vectors_by_entity[ids[0]]["source_hash_status"] == "cache_mismatch"
        assert (
            vectors_by_entity[ids[0]]["stored_cache_content_hash"]
            == prior_hashes[ids[0]]
        )
        assert vectors_by_entity[ids[2]]["source_hash_status"] == "cache_match"


def test_load_cached_candidate_vectors_excludes_dimension_mismatched_or_corrupt_fallbacks(
    database,
):
    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE is_default=1 LIMIT 1"
        ).fetchone()[0]
        fresh_id = con.execute(
            "INSERT INTO candidates(title,author,genres,description,status,source_id,normalized_key) "
            "VALUES('Fresh Book','Author One','[]','Desc one','recommended',?,'fresh book')",
            (source_id,),
        ).lastrowid
        wrong_dim_id = con.execute(
            "INSERT INTO candidates(title,author,genres,description,status,source_id,normalized_key) "
            "VALUES('Wrong Dim Book','Author Two','[]','New desc','recommended',?,'wrong dim book')",
            (source_id,),
        ).lastrowid
        zero_vec_id = con.execute(
            "INSERT INTO candidates(title,author,genres,description,status,source_id,normalized_key) "
            "VALUES('Zero Vec Book','Author Three','[]','New desc','recommended',?,'zero vec book')",
            (source_id,),
        ).lastrowid
        fresh_item = {
            "id": fresh_id,
            "title": "Fresh Book",
            "author": "Author One",
            "genres": "[]",
            "description": "Desc one",
        }
        con.execute(
            "INSERT INTO embeddings(entity_type,entity_id,backend,model,vector,dimensions,content_hash) "
            "VALUES('candidate',?,'local','hashing-768',?,4,?)",
            (fresh_id, vector_blob([1.0, 0.0, 0.0, 0.0]), content_hash(document(fresh_item))),
        )
        con.execute(
            "INSERT INTO embeddings(entity_type,entity_id,backend,model,vector,dimensions,content_hash) "
            "VALUES('candidate',?,'local','hashing-768',?,2,'old-hash-wrong-dim')",
            (wrong_dim_id, vector_blob([1.0, 0.0])),
        )
        con.execute(
            "INSERT INTO embeddings(entity_type,entity_id,backend,model,vector,dimensions,content_hash) "
            "VALUES('candidate',?,'local','hashing-768',?,4,'old-hash-zero')",
            (zero_vec_id, vector_blob([0.0, 0.0, 0.0, 0.0])),
        )

    items = [
        fresh_item,
        {
            "id": wrong_dim_id,
            "title": "Wrong Dim Book",
            "author": "Author Two",
            "genres": "[]",
            "description": "New desc",
        },
        {
            "id": zero_vec_id,
            "title": "Zero Vec Book",
            "author": "Author Three",
            "genres": "[]",
            "description": "New desc",
        },
    ]
    with connect() as con:
        loaded = load_cached_candidate_vectors(items, connection=con)
    assert set(loaded.keys()) == {fresh_id}
