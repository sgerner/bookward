import asyncio
import json
import threading
import time

import numpy as np
import pytest
from fastapi.testclient import TestClient

from auth_helpers import authenticated_headers

from afterword_engine import embeddings, main, profiles
from afterword_engine.database import initialize, normalize_key, transaction


def _insert_source(con, name: str, url: str) -> int:
    cur = con.execute(
        "INSERT INTO sources(name, url, enabled, kind, is_default) VALUES (?, ?, 1, 'rss', 0)",
        (name, url),
    )
    return int(cur.lastrowid)


def _insert_candidate(
    con,
    *,
    title: str,
    author: str,
    source_id: int,
    score: float,
    status: str = "recommended",
    genres: list[str] | None = None,
    description: str = "",
    page_count: int | None = None,
    release_date: str | None = None,
    date_kind: str = "day",
) -> int:
    cur = con.execute(
        "INSERT INTO candidates("
        "title, author, description, source_id, genres, score, status, page_count, release_date, date_kind, normalized_key"
        ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            title,
            author,
            description,
            source_id,
            json.dumps(genres or []),
            score,
            status,
            page_count,
            release_date,
            date_kind,
            normalize_key(title, author) + f"::{source_id}::{score}",
        ),
    )
    cid = int(cur.lastrowid)
    con.execute(
        "UPDATE candidate_quality SET quality_status='accepted' WHERE candidate_id=?",
        (cid,),
    )
    return cid


def _insert_embedding(
    con,
    *,
    entity_type: str,
    entity_id: int,
    vector: list[float],
    backend: str = "fastembed",
    model: str = "BAAI/bge-small-en-v1.5",
) -> None:
    arr = np.asarray(vector, dtype=np.float32)
    assert entity_type == "candidate"
    item = dict(con.execute("SELECT * FROM candidates WHERE id=?", (entity_id,)).fetchone())
    con.execute(
        "INSERT OR REPLACE INTO embeddings(entity_type, entity_id, backend, model, vector, dimensions, content_hash) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            entity_type, entity_id, backend, model, arr.tobytes(), int(arr.size),
            embeddings.content_hash(main.document(item)),
        ),
    )


def _set_embedding_target(
    con,
    *,
    backend: str = "fastembed",
    model: str = "BAAI/bge-small-en-v1.5",
    url: str = "",
    generation: int = 0,
) -> None:
    con.execute(
        "INSERT OR REPLACE INTO settings(key, value) VALUES ('embedding_backend', ?)",
        (backend,),
    )
    con.execute(
        "INSERT OR REPLACE INTO settings(key, value) VALUES ('embedding_model', ?)",
        (model,),
    )
    con.execute(
        "INSERT OR REPLACE INTO settings(key, value) VALUES ('embedding_url', ?)",
        (url,),
    )
    con.execute(
        "INSERT OR REPLACE INTO settings(key, value) VALUES ('embedding_target_generation', ?)",
        (str(generation),),
    )


class _StubDenseEmbedder(embeddings.Embedder):
    def __init__(
        self,
        *,
        backend: str = "fastembed",
        model: str = "BAAI/bge-small-en-v1.5",
        vectors_by_query: dict[str, list[float]] | None = None,
        default_vector: list[float] | None = None,
        error: Exception | None = None,
        delay_seconds: float = 0.0,
    ) -> None:
        self.name = backend
        self.model = model
        self.vectors_by_query = vectors_by_query or {}
        self.default_vector = default_vector if default_vector is not None else [1.0, 0.0, 0.0, 0.0]
        self.error = error
        self.delay_seconds = delay_seconds
        self.calls: list[list[str]] = []

    async def embed(self, texts: list[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        if self.delay_seconds > 0:
            await asyncio.sleep(self.delay_seconds)
        if self.error is not None:
            raise self.error
        return [
            self.vectors_by_query.get(text, self.default_vector)
            for text in texts
        ]


@pytest.fixture(autouse=True)
def _clear_semantic_cache():
    embeddings.clear_semantic_query_vector_cache()
    yield
    embeddings.clear_semantic_query_vector_cache()


def test_semantic_search_discover_ranks_by_cosine_preserves_filters_and_cuts_off_unrelated(
    monkeypatch,
):
    initialize(seed_demo=False)
    stub = _StubDenseEmbedder(default_vector=[1.0, 0.0, 0.0, 0.0])
    monkeypatch.setattr(main, "get_embedder", lambda *args, **kwargs: stub)

    with transaction() as con:
        _set_embedding_target(con, backend="fastembed", model="BAAI/bge-small-en-v1.5")
        source_id = _insert_source(con, "Speculative Feed", "https://example.com/spec.xml")

        # None of these titles/descriptions contain the literal phrase "cozy space fantasy"
        best_id = _insert_candidate(
            con,
            title="Tea Among the Asteroids",
            author="Nora Finch",
            source_id=source_id,
            score=45.0,
            genres=["Fantasy"],
            page_count=340,
            description="A warm starship bakery story.",
        )
        mid_id = _insert_candidate(
            con,
            title="Lanterns in Orbit",
            author="Owen Hale",
            source_id=source_id,
            score=85.0,
            genres=["Fantasy"],
            page_count=380,
            description="Gentle travelers drifting between moons.",
        )
        # High similarity but excluded by length=medium (short is <=299)
        wrong_length_id = _insert_candidate(
            con,
            title="Pocket Nebula",
            author="Tessa Wren",
            source_id=source_id,
            score=96.0,
            genres=["Fantasy"],
            page_count=180,
        )
        # High similarity but excluded by series_mode=standalone
        wrong_series_id = _insert_candidate(
            con,
            title="Starlight Hearth (Galactic Cozy #2)",
            author="Mina Park",
            source_id=source_id,
            score=95.0,
            genres=["Fantasy"],
            page_count=350,
        )
        wrong_genre_id = _insert_candidate(
            con,
            title="Orbital Recipes",
            author="Eli Cruz",
            source_id=source_id,
            score=92.0,
            genres=["Nonfiction"],
            page_count=350,
        )
        # Orthogonal vector (similarity 0.0 < min threshold) should be excluded
        unrelated_id = _insert_candidate(
            con,
            title="Iron Dreadnought",
            author="Victor Kane",
            source_id=source_id,
            score=99.0,
            genres=["Fantasy"],
            page_count=390,
        )

        _insert_embedding(con, entity_type="candidate", entity_id=best_id, vector=[1.0, 0.0, 0.0, 0.0])
        _insert_embedding(con, entity_type="candidate", entity_id=mid_id, vector=[0.7, 0.7, 0.0, 0.0])
        _insert_embedding(con, entity_type="candidate", entity_id=wrong_length_id, vector=[1.0, 0.0, 0.0, 0.0])
        _insert_embedding(con, entity_type="candidate", entity_id=wrong_series_id, vector=[1.0, 0.0, 0.0, 0.0])
        _insert_embedding(con, entity_type="candidate", entity_id=wrong_genre_id, vector=[1.0, 0.0, 0.0, 0.0])
        _insert_embedding(con, entity_type="candidate", entity_id=unrelated_id, vector=[0.0, 1.0, 0.0, 0.0])

    with TestClient(main.app) as client:
        headers = authenticated_headers()
        res = client.get(
            "/api/recommendations",
            params={
                "status": "recommended",
                "search": "cozy space fantasy",
                "search_mode": "semantic",
                "genre": "Fantasy",
                "length": "medium",
                "series_mode": "standalone",
            },
            headers=headers,
        )
        assert res.status_code == 200
        items = res.json()
        assert [item["id"] for item in items] == [best_id, mid_id]
        meta = json.loads(res.headers["X-Bookward-Semantic-Search"])
        assert meta == {
            "requested_mode": "semantic",
            "effective_mode": "semantic",
            "status": "active",
            "reason": None,
            "backend": "fastembed",
            "model": "BAAI/bge-small-en-v1.5",
            "cached": False,
        }
        assert len(stub.calls) == 1

        # Literal default still requires exact substring match (0 matches for this phrase)
        literal_res = client.get(
            "/api/recommendations",
            params={
                "status": "recommended",
                "search": "cozy space fantasy",
            },
            headers=headers,
        )
        assert literal_res.status_code == 200
        assert literal_res.json() == []
        assert "X-Bookward-Semantic-Search" not in literal_res.headers


@pytest.mark.parametrize("status", ["recommended", "saved"])
def test_semantic_search_keeps_current_neighbors_and_checks_pending_books_by_text(monkeypatch, status):
    initialize(seed_demo=False)
    stub = _StubDenseEmbedder()
    monkeypatch.setattr(main, "get_embedder", lambda *args, **kwargs: stub)
    with transaction() as con:
        _set_embedding_target(con)
        source_id = _insert_source(con, "Coast", "https://example.com/coast.xml")

        def book(title, score, vector=None, genre="Fantasy"):
            cid = _insert_candidate(
                con, title=title, author=f"Writer {title}", source_id=source_id,
                score=score, status=status, genres=[genre], description="Exploring a distant island.",
            )
            if vector is not None:
                _insert_embedding(con, entity_type="candidate", entity_id=cid, vector=vector)
            return cid

        near = [1, 0, 0, 0]
        far = [0, 1, 0, 0]
        semantic = book("An Ocean Away", 35, near)
        stale = book("Silent Mountains", 94, near)
        corrected = book("Lanterns at Dusk", 89, far)
        pending = book("Tideglass Village", 82)
        book("Tideglass Atlas", 91, genre="Nonfiction")
        book("Tideglass Valley", 99, far)  # A valid, below-threshold vector stays out.
        con.execute("UPDATE candidates SET genres='[\"Fantasy\",\"Hiking\"]' WHERE id=?", (stale,))
        con.execute("UPDATE candidates SET description='A tideglass chronicle.' WHERE id=?", (corrected,))

    params = dict(status=status, search_mode="semantic", search="tideglass", genre="Fantasy")
    with TestClient(main.app) as client:
        headers = authenticated_headers()

        def page(**extra):
            response = client.get("/api/recommendations", params={**params, **extra}, headers=headers)
            assert response.status_code == 200
            meta = json.loads(response.headers["X-Bookward-Semantic-Search"])
            assert meta["effective_mode"] == "semantic"
            assert meta["status"] == "active"
            return [item["id"] for item in response.json()], meta

        ids, meta = page()
        assert ids == [semantic, corrected, pending]
        assert meta["literal_candidates"] == 3
        assert page(limit=2, offset=0)[0] == ids[:2]
        later, later_meta = page(limit=2, offset=2)
        assert later == ids[2:]
        assert later_meta["literal_candidates"] == 3
        assert later_meta["cached"] is True

        with transaction() as con:
            for cid in (stale, corrected, pending):
                _insert_embedding(con, entity_type="candidate", entity_id=cid, vector=far)
        fresh, fresh_meta = page()
        assert fresh == [semantic]
        assert "literal_candidates" not in fresh_meta
        assert len(stub.calls) == 1


@pytest.mark.parametrize("problem", ["edited", "zero", "invalid"])
def test_semantic_search_falls_back_when_no_current_vector_is_usable(monkeypatch, problem):
    initialize(seed_demo=False)
    stub = _StubDenseEmbedder()
    monkeypatch.setattr(main, "get_embedder", lambda *args, **kwargs: stub)
    with transaction() as con:
        _set_embedding_target(con)
        source_id = _insert_source(con, "Coast", "https://example.com/coast.xml")
        cid = _insert_candidate(con, title="Lighthouse", author="Iris Vale", source_id=source_id, score=80)
        vector = [0, 1, 0, 0] if problem == "edited" else [0, 0, 0, 0]
        _insert_embedding(con, entity_type="candidate", entity_id=cid, vector=vector)
        if problem == "edited":
            con.execute("UPDATE candidates SET author='Wren Bell' WHERE id=?", (cid,))
        if problem == "invalid":
            con.execute("UPDATE embeddings SET vector=X'01' WHERE entity_type='candidate' AND entity_id=?", (cid,))

    with TestClient(main.app) as client:
        response = client.get(
            "/api/recommendations",
            params=dict(status="recommended", search_mode="semantic", search="lighthouse"),
            headers=authenticated_headers(),
        )
    assert response.status_code == 200
    assert [item["id"] for item in response.json()] == [cid]
    meta = json.loads(response.headers["X-Bookward-Semantic-Search"])
    assert meta["effective_mode"] == "literal"
    assert meta["reason"] == "missing_embeddings"
    assert "literal_candidates" not in meta


def test_semantic_search_checks_content_across_sql_batches_and_separates_pending_from_nonmatches():
    initialize(seed_demo=False)
    items = [dict(id=i, title=f"Sea {i}", author="Writer") for i in range(1, 504)]
    with transaction() as con:
        _set_embedding_target(con, backend="ollama", model="fixture")
        # Use the first and last rows of each SQL batch. The last book has
        # a valid embedding below the threshold and should stay out of both lists.
        con.executemany(
            "INSERT INTO embeddings(entity_type,entity_id,backend,model,vector,dimensions,content_hash) "
            "VALUES ('candidate',?,'ollama','fixture',?,2,?)",
            [
                (
                    item["id"], np.array(vector, dtype=np.float32).tobytes(),
                    embeddings.content_hash(main.document(item)),
                )
                for item, vector in [
                    (items[0], [0.9, 0.1]), (items[499], [1, 0]), (items[500], [1, 0]),
                    (items[501], [1, 0]), (items[502], [0, 1]),
                ]
            ],
        )
        items[499]["title"] = "Updated"
        items[500]["author"] = "Different"
        matched, pending = main._apply_semantic_search(
            con, items, query_unit=np.array([1.0, 0.0]), min_similarity=0.5,
        )
    assert matched == [items[501], items[0]]
    assert pending == items[1:501]


def test_semantic_search_shortlist_ranks_saved_candidates_by_cosine(monkeypatch):
    initialize(seed_demo=False)
    stub = _StubDenseEmbedder(default_vector=[0.0, 1.0, 0.0, 0.0])
    monkeypatch.setattr(main, "get_embedder", lambda *args, **kwargs: stub)

    with transaction() as con:
        _set_embedding_target(con, backend="fastembed", model="BAAI/bge-small-en-v1.5")
        source_id = _insert_source(con, "Mystery Feed", "https://example.com/mystery.xml")

        saved_close = _insert_candidate(
            con,
            title="Fog Over Moorhouse",
            author="Clara Bell",
            source_id=source_id,
            score=52.0,
            status="saved",
            genres=["Mystery"],
        )
        saved_mid = _insert_candidate(
            con,
            title="The Quiet Pier",
            author="Jules Mercer",
            source_id=source_id,
            score=91.0,
            status="saved",
            genres=["Mystery"],
        )
        saved_unrelated = _insert_candidate(
            con,
            title="Turbo Kitchen",
            author="Sam Lin",
            source_id=source_id,
            score=98.0,
            status="saved",
            genres=["Cooking"],
        )

        _insert_embedding(con, entity_type="candidate", entity_id=saved_close, vector=[0.0, 1.0, 0.0, 0.0])
        _insert_embedding(con, entity_type="candidate", entity_id=saved_mid, vector=[0.6, 0.8, 0.0, 0.0])
        _insert_embedding(con, entity_type="candidate", entity_id=saved_unrelated, vector=[1.0, 0.0, 0.0, 0.0])

    with TestClient(main.app) as client:
        headers = authenticated_headers()
        res = client.get(
            "/api/recommendations",
            params={
                "status": "saved",
                "search": "slow-burn atmospheric mystery",
                "search_mode": "semantic",
            },
            headers=headers,
        )
        assert res.status_code == 200
        assert [item["id"] for item in res.json()] == [saved_close, saved_mid]
        meta = json.loads(res.headers["X-Bookward-Semantic-Search"])
        assert meta["status"] == "active"
        assert meta["effective_mode"] == "semantic"


def test_semantic_search_pagination_reuses_lru_cache_and_fence_change_invalidates(
    monkeypatch,
):
    initialize(seed_demo=False)
    stub = _StubDenseEmbedder(default_vector=[1.0, 0.0, 0.0, 0.0])
    monkeypatch.setattr(main, "get_embedder", lambda *args, **kwargs: stub)

    with transaction() as con:
        _set_embedding_target(con, backend="fastembed", model="BAAI/bge-small-en-v1.5", generation=1)
        source_id = _insert_source(con, "Feed", "https://example.com/feed.xml")
        c1 = _insert_candidate(con, title="First", author="A", source_id=source_id, score=50.0)
        c2 = _insert_candidate(con, title="Second", author="B", source_id=source_id, score=60.0)
        _insert_embedding(con, entity_type="candidate", entity_id=c1, vector=[1.0, 0.0, 0.0, 0.0])
        _insert_embedding(con, entity_type="candidate", entity_id=c2, vector=[0.8, 0.6, 0.0, 0.0])

    with TestClient(main.app) as client:
        headers = authenticated_headers()
        page1 = client.get(
            "/api/recommendations",
            params={
                "status": "recommended",
                "search": "  Cozy   Space Fantasy  ",
                "search_mode": "semantic",
                "limit": 1,
                "offset": 0,
            },
            headers=headers,
        )
        assert page1.status_code == 200
        assert [item["id"] for item in page1.json()] == [c1]
        assert page1.headers["X-Bookward-Has-More"] == "true"
        assert json.loads(page1.headers["X-Bookward-Semantic-Search"])["cached"] is False
        assert len(stub.calls) == 1

        # Second page with different spacing/casing hits the LRU cache
        page2 = client.get(
            "/api/recommendations",
            params={
                "status": "recommended",
                "search": "cozy space fantasy",
                "search_mode": "semantic",
                "limit": 1,
                "offset": 1,
            },
            headers=headers,
        )
        assert page2.status_code == 200
        assert [item["id"] for item in page2.json()] == [c2]
        assert page2.headers["X-Bookward-Has-More"] == "false"
        assert json.loads(page2.headers["X-Bookward-Semantic-Search"])["cached"] is True
        assert len(stub.calls) == 1

        # Bump embedding_target_generation -> cache bypassed, embedder called again
        with transaction() as con:
            _set_embedding_target(con, backend="fastembed", model="BAAI/bge-small-en-v1.5", generation=2)

        page3 = client.get(
            "/api/recommendations",
            params={
                "status": "recommended",
                "search": "cozy space fantasy",
                "search_mode": "semantic",
                "limit": 2,
                "offset": 0,
            },
            headers=headers,
        )
        assert page3.status_code == 200
        assert json.loads(page3.headers["X-Bookward-Semantic-Search"])["cached"] is False
        assert len(stub.calls) == 2


def test_semantic_search_falls_back_cleanly_for_local_backend_provider_error_and_timeout(
    monkeypatch,
):
    initialize(seed_demo=False)
    with transaction() as con:
        _set_embedding_target(con, backend="local", model="hashing-768")
        source_id = _insert_source(con, "Feed", "https://example.com/feed.xml")
        lit_id = _insert_candidate(
            con,
            title="Cozy Space Fantasy Tales",
            author="Lina Roe",
            source_id=source_id,
            score=70.0,
        )
        _insert_candidate(
            con,
            title="Unrelated Manual",
            author="Dan Poe",
            source_id=source_id,
            score=90.0,
        )

    with TestClient(main.app) as client:
        headers = authenticated_headers()
        # 1. Local hashing backend -> fallback to literal without calling get_embedder
        monkeypatch.setattr(
            main,
            "get_embedder",
            lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("should not embed on local")),
        )
        res_local = client.get(
            "/api/recommendations",
            params={
                "status": "recommended",
                "search": "cozy space",
                "search_mode": "semantic",
            },
            headers=headers,
        )
        assert res_local.status_code == 200
        assert [item["id"] for item in res_local.json()] == [lit_id]
        meta_local = json.loads(res_local.headers["X-Bookward-Semantic-Search"])
        assert meta_local["status"] == "fallback"
        assert meta_local["effective_mode"] == "literal"
        assert meta_local["reason"] == "unsupported_backend"

        # 2. Provider error (with secret key in exception text) -> fallback to literal, no key leak
        secret_key = "sk-test-super-secret-value-12345"
        with transaction() as con:
            _set_embedding_target(
                con,
                backend="openai-compatible",
                model="text-embedding-3-small",
                url="https://api.example.com",
            )
            con.execute(
                "INSERT OR REPLACE INTO settings(key, value, secret) VALUES ('embedding_api_key', ?, 0)",
                (secret_key,),
            )
        err_stub = _StubDenseEmbedder(
            backend="openai-compatible",
            model="text-embedding-3-small",
            error=RuntimeError(f"upstream failed with Bearer {secret_key}"),
        )
        monkeypatch.setattr(main, "get_embedder", lambda *args, **kwargs: err_stub)
        res_err = client.get(
            "/api/recommendations",
            params={
                "status": "recommended",
                "search": "cozy space",
                "search_mode": "semantic",
            },
            headers=headers,
        )
        assert res_err.status_code == 200
        assert [item["id"] for item in res_err.json()] == [lit_id]
        assert secret_key not in res_err.text
        assert secret_key not in res_err.headers.get("X-Bookward-Semantic-Search", "")
        meta_err = json.loads(res_err.headers["X-Bookward-Semantic-Search"])
        assert meta_err["status"] == "fallback"
        assert meta_err["reason"] == "provider_error"

        # 3. Timeout -> fallback to literal with reason="timeout"
        monkeypatch.setattr(main, "SEMANTIC_QUERY_TIMEOUT_SECONDS", 0.05)
        slow_stub = _StubDenseEmbedder(
            backend="openai-compatible",
            model="text-embedding-3-small",
            delay_seconds=0.5,
        )
        monkeypatch.setattr(main, "get_embedder", lambda *args, **kwargs: slow_stub)
        res_timeout = client.get(
            "/api/recommendations",
            params={
                "status": "recommended",
                "search": "cozy space",
                "search_mode": "semantic",
            },
            headers=headers,
        )
        assert res_timeout.status_code == 200
        assert [item["id"] for item in res_timeout.json()] == [lit_id]
        meta_timeout = json.loads(res_timeout.headers["X-Bookward-Semantic-Search"])
        assert meta_timeout["status"] == "fallback"
        assert meta_timeout["reason"] == "timeout"

        # 4. Zero/invalid vector -> fallback to literal with reason="invalid_vector"
        monkeypatch.setattr(main, "SEMANTIC_QUERY_TIMEOUT_SECONDS", 15.0)
        zero_stub = _StubDenseEmbedder(
            backend="openai-compatible",
            model="text-embedding-3-small",
            default_vector=[0.0, 0.0, 0.0, 0.0],
        )
        monkeypatch.setattr(main, "get_embedder", lambda *args, **kwargs: zero_stub)
        res_zero = client.get(
            "/api/recommendations",
            params={
                "status": "recommended",
                "search": "cozy space",
                "search_mode": "semantic",
            },
            headers=headers,
        )
        assert res_zero.status_code == 200
        assert [item["id"] for item in res_zero.json()] == [lit_id]
        meta_zero = json.loads(res_zero.headers["X-Bookward-Semantic-Search"])
        assert meta_zero["status"] == "fallback"
        assert meta_zero["reason"] == "invalid_vector"


def test_semantic_search_rejects_similar_anchor_conflict_and_works_on_v1(monkeypatch):
    initialize(seed_demo=False)
    stub = _StubDenseEmbedder(default_vector=[1.0, 0.0, 0.0, 0.0])
    monkeypatch.setattr(main, "get_embedder", lambda *args, **kwargs: stub)

    with transaction() as con:
        _set_embedding_target(con, backend="fastembed", model="BAAI/bge-small-en-v1.5")
        source_id = _insert_source(con, "Feed", "https://example.com/feed.xml")
        c1 = _insert_candidate(con, title="Starlight Bakery", author="A", source_id=source_id, score=50.0)
        _insert_embedding(con, entity_type="candidate", entity_id=c1, vector=[1.0, 0.0, 0.0, 0.0])

    with TestClient(main.app) as client:
        headers = authenticated_headers()
        conflict = client.get(
            "/api/recommendations",
            params={
                "status": "recommended",
                "search": "cozy space",
                "search_mode": "semantic",
                "similar_to_read": 1,
            },
            headers=headers,
        )
        assert conflict.status_code == 400

        token = profiles.create_profile_api_token("legacy", "semantic-v1")["token"]
        v1_res = client.get(
            "/api/v1/recommendations",
            params={
                "status": "recommended",
                "search": "cozy space",
                "search_mode": "semantic",
            },
            headers={"Authorization": f"Bearer {token}"},
        )
        assert v1_res.status_code == 200
        assert [item["id"] for item in v1_res.json()] == [c1]
        assert json.loads(v1_res.headers["X-Bookward-Semantic-Search"])["status"] == "active"


def test_semantic_search_with_release_asc_sort_excludes_unrelated_and_paginates_in_release_order(
    monkeypatch,
):
    initialize(seed_demo=False)
    stub = _StubDenseEmbedder(default_vector=[1.0, 0.0, 0.0, 0.0])
    monkeypatch.setattr(main, "get_embedder", lambda *args, **kwargs: stub)

    with transaction() as con:
        _set_embedding_target(con, backend="fastembed", model="BAAI/bge-small-en-v1.5", generation=3)
        source_id = _insert_source(con, "Upcoming Feed", "https://example.com/upcoming.xml")

        # Earliest release date and highest base score, but orthogonal vector (similarity 0.0 < 0.15)
        earlier_unrelated_id = _insert_candidate(
            con,
            title="Iron Ledger",
            author="Victor Kane",
            source_id=source_id,
            score=99.0,
            release_date="2027-01-10",
            date_kind="day",
        )
        # Highest semantic similarity (1.0), but releases later than earlier_match_id
        later_best_match_id = _insert_candidate(
            con,
            title="Tea Among the Asteroids",
            author="Nora Finch",
            source_id=source_id,
            score=50.0,
            release_date="2027-09-15",
            date_kind="day",
        )
        # Qualifying semantic match (0.8) with earlier release date -> should sort first under release_asc
        earlier_match_id = _insert_candidate(
            con,
            title="Lanterns in Orbit",
            author="Owen Hale",
            source_id=source_id,
            score=40.0,
            release_date="2027-04-20",
            date_kind="day",
        )

        _insert_embedding(con, entity_type="candidate", entity_id=earlier_unrelated_id, vector=[0.0, 1.0, 0.0, 0.0])
        _insert_embedding(con, entity_type="candidate", entity_id=later_best_match_id, vector=[1.0, 0.0, 0.0, 0.0])
        _insert_embedding(con, entity_type="candidate", entity_id=earlier_match_id, vector=[0.8, 0.6, 0.0, 0.0])

    with TestClient(main.app) as client:
        headers = authenticated_headers()
        page1 = client.get(
            "/api/recommendations",
            params={
                "status": "recommended",
                "search": "cozy space fantasy",
                "search_mode": "semantic",
                "sort": "release_asc",
                "limit": 1,
                "offset": 0,
            },
            headers=headers,
        )
        assert page1.status_code == 200
        assert [item["id"] for item in page1.json()] == [earlier_match_id]
        assert page1.headers["X-Bookward-Has-More"] == "true"
        meta1 = json.loads(page1.headers["X-Bookward-Semantic-Search"])
        assert meta1["status"] == "active"
        assert meta1["effective_mode"] == "semantic"
        assert meta1["cached"] is False
        assert len(stub.calls) == 1

        page2 = client.get(
            "/api/recommendations",
            params={
                "status": "recommended",
                "search": "cozy space fantasy",
                "search_mode": "semantic",
                "sort": "release_asc",
                "limit": 1,
                "offset": 1,
            },
            headers=headers,
        )
        assert page2.status_code == 200
        assert [item["id"] for item in page2.json()] == [later_best_match_id]
        assert page2.headers["X-Bookward-Has-More"] == "false"
        meta2 = json.loads(page2.headers["X-Bookward-Semantic-Search"])
        assert meta2["status"] == "active"
        assert meta2["effective_mode"] == "semantic"
        assert meta2["cached"] is True
        assert len(stub.calls) == 1

        # Verify /api/v1/recommendations preserves the same filtering and release_asc ordering
        token = profiles.create_profile_api_token("legacy", "semantic-release-sort-v1")["token"]
        v1_res = client.get(
            "/api/v1/recommendations",
            params={
                "status": "recommended",
                "search": "cozy space fantasy",
                "search_mode": "semantic",
                "sort": "release_asc",
            },
            headers={"Authorization": f"Bearer {token}"},
        )
        assert v1_res.status_code == 200
        assert [item["id"] for item in v1_res.json()] == [
            earlier_match_id,
            later_best_match_id,
        ]
        assert earlier_unrelated_id not in [item["id"] for item in v1_res.json()]
        assert json.loads(v1_res.headers["X-Bookward-Semantic-Search"])["cached"] is True


def test_semantic_search_fastembed_held_lock_times_out_promptly_and_skips_inference(
    monkeypatch,
):
    initialize(seed_demo=False)
    embeddings.clear_semantic_query_vector_cache()

    with transaction() as con:
        _set_embedding_target(con, backend="fastembed", model="BAAI/bge-small-en-v1.5")
        source_id = _insert_source(con, "Feed", "https://example.com/feed.xml")
        lit_id = _insert_candidate(
            con,
            title="Cozy Space Bakery",
            author="Author Lit",
            source_id=source_id,
            score=40.0,
        )
        sem_id = _insert_candidate(
            con,
            title="Orbital Tea House",
            author="Author Sem",
            source_id=source_id,
            score=50.0,
        )
        _insert_embedding(
            con,
            entity_type="candidate",
            entity_id=sem_id,
            vector=[1.0, 0.0, 0.0, 0.0],
        )

    embedder = embeddings.FastEmbedder("BAAI/bge-small-en-v1.5")
    embed_calls: list[list[str]] = []

    class _CountingFastEmbedClient:
        def embed(self, texts: list[str]):
            embed_calls.append(list(texts))
            return [np.asarray([1.0, 0.0, 0.0, 0.0], dtype=np.float32) for _ in texts]

    embedder._client = _CountingFastEmbedClient()
    monkeypatch.setattr(main, "get_embedder", lambda *args, **kwargs: embedder)
    monkeypatch.setattr(main, "SEMANTIC_QUERY_TIMEOUT_SECONDS", 0.08)

    lock_acquired = threading.Event()
    release_lock = threading.Event()

    def _hold_lock() -> None:
        with embedder._lock:
            lock_acquired.set()
            release_lock.wait(timeout=5.0)

    holder = threading.Thread(target=_hold_lock, daemon=True)
    holder.start()
    try:
        assert lock_acquired.wait(timeout=2.0)
        with TestClient(main.app) as client:
            headers = authenticated_headers()
            started = time.monotonic()
            res = client.get(
                "/api/recommendations",
                params={
                    "status": "recommended",
                    "search": "cozy space",
                    "search_mode": "semantic",
                },
                headers=headers,
            )
            elapsed = time.monotonic() - started
        assert res.status_code == 200
        assert [item["id"] for item in res.json()] == [lit_id]
        meta = json.loads(res.headers["X-Bookward-Semantic-Search"])
        assert meta["status"] == "fallback"
        assert meta["effective_mode"] == "literal"
        assert meta["reason"] == "timeout"
        assert elapsed < 1.0
    finally:
        release_lock.set()
        holder.join(timeout=2.0)

    # Confirm the timed-out worker did not run inference after the lock was released.
    time.sleep(0.05)
    assert embed_calls == []


def test_semantic_search_sentence_transformer_lock_and_post_init_timeouts():
    embedder = embeddings.SentenceTransformerEmbedder("BAAI/bge-small-en-v1.5")
    encode_calls: list[list[str]] = []

    class _CountingSentenceTransformerClient:
        def encode(self, texts: list[str], *, normalize_embeddings: bool = True):
            encode_calls.append(list(texts))
            return np.asarray([[1.0, 0.0, 0.0, 0.0] for _ in texts], dtype=np.float32)

    embedder._client = _CountingSentenceTransformerClient()

    # 1. Held lock causes _embed_sync(timeout=...) to abort before inference.
    lock_acquired = threading.Event()
    release_lock = threading.Event()

    def _hold_lock() -> None:
        with embedder._lock:
            lock_acquired.set()
            release_lock.wait(timeout=5.0)

    holder = threading.Thread(target=_hold_lock, daemon=True)
    holder.start()
    try:
        assert lock_acquired.wait(timeout=2.0)
        started = time.monotonic()
        with pytest.raises(TimeoutError):
            embedder._embed_sync(["cozy space"], timeout=0.06)
        assert time.monotonic() - started < 1.0
    finally:
        release_lock.set()
        holder.join(timeout=2.0)
    assert encode_calls == []

    # 2. Slow _ensure_client exceeding timeout aborts before client.encode().
    def _slow_ensure_client():
        time.sleep(0.1)
        return embedder._client

    embedder._ensure_client = _slow_ensure_client  # type: ignore[method-assign]
    with pytest.raises(TimeoutError):
        embedder._embed_sync(["cozy space"], timeout=0.04)
    assert encode_calls == []


def test_semantic_search_slow_to_thread_embedder_does_not_block_http_worker_on_shutdown(
    monkeypatch,
):
    initialize(seed_demo=False)
    embeddings.clear_semantic_query_vector_cache()

    with transaction() as con:
        _set_embedding_target(con, backend="fastembed", model="BAAI/bge-small-en-v1.5")
        source_id = _insert_source(con, "Feed", "https://example.com/feed.xml")
        lit_id = _insert_candidate(
            con,
            title="Cozy Space Bakery",
            author="Author Lit",
            source_id=source_id,
            score=40.0,
        )

    worker_started = threading.Event()
    release_worker = threading.Event()

    class _SlowThreadEmbedder(embeddings.Embedder):
        name = "fastembed"
        model = "BAAI/bge-small-en-v1.5"

        def _blocking_embed(self, texts: list[str]) -> list[list[float]]:
            worker_started.set()
            release_worker.wait(timeout=5.0)
            return [[1.0, 0.0, 0.0, 0.0] for _ in texts]

        async def embed(self, texts: list[str]) -> list[list[float]]:
            return await asyncio.to_thread(self._blocking_embed, list(texts))

    slow_embedder = _SlowThreadEmbedder()
    monkeypatch.setattr(main, "get_embedder", lambda *args, **kwargs: slow_embedder)
    monkeypatch.setattr(main, "SEMANTIC_QUERY_TIMEOUT_SECONDS", 0.08)

    try:
        with TestClient(main.app) as client:
            headers = authenticated_headers()
            started = time.monotonic()
            res = client.get(
                "/api/recommendations",
                params={
                    "status": "recommended",
                    "search": "cozy space",
                    "search_mode": "semantic",
                },
                headers=headers,
            )
            elapsed = time.monotonic() - started
        assert worker_started.is_set()
        assert res.status_code == 200
        assert [item["id"] for item in res.json()] == [lit_id]
        meta = json.loads(res.headers["X-Bookward-Semantic-Search"])
        assert meta["status"] == "fallback"
        assert meta["effective_mode"] == "literal"
        assert meta["reason"] == "timeout"
        assert elapsed < 1.0
    finally:
        release_worker.set()


def test_run_semantic_embed_sync_falls_back_to_monkeypatched_embed(monkeypatch):
    embedder = embeddings.FastEmbedder("BAAI/bge-small-en-v1.5")
    patched_calls: list[list[str]] = []

    async def _patched_embed(texts: list[str]) -> list[list[float]]:
        patched_calls.append(list(texts))
        return [[0.25, 0.5, 0.75, 0.0] for _ in texts]

    monkeypatch.setattr(embedder, "embed", _patched_embed)
    vectors = main._run_semantic_embed_sync(embedder, "cozy space", timeout=1.0)
    assert patched_calls == [["cozy space"]]
    assert vectors == [[0.25, 0.5, 0.75, 0.0]]


def test_semantic_search_falls_back_to_literal_when_candidate_embeddings_are_missing(
    monkeypatch,
):
    initialize(seed_demo=False)
    stub = _StubDenseEmbedder(
        backend="fastembed",
        model="BAAI/bge-small-en-v1.5",
        default_vector=[1.0, 0.0, 0.0, 0.0],
    )
    monkeypatch.setattr(main, "get_embedder", lambda *args, **kwargs: stub)

    with transaction() as con:
        _set_embedding_target(con, backend="fastembed", model="BAAI/bge-small-en-v1.5")
        source_id = _insert_source(con, "Feed", "https://example.com/feed.xml")

        discover_match_id = _insert_candidate(
            con,
            title="Cozy Space Harbor",
            author="Lina Roe",
            source_id=source_id,
            score=75.0,
            status="recommended",
            genres=["Fantasy"],
        )
        _insert_candidate(
            con,
            title="Cozy Space Manual",
            author="Dan Poe",
            source_id=source_id,
            score=90.0,
            status="recommended",
            genres=["Nonfiction"],
        )
        _insert_candidate(
            con,
            title="Iron Citadel",
            author="Mara Vance",
            source_id=source_id,
            score=95.0,
            status="recommended",
            genres=["Fantasy"],
        )
        saved_match_id = _insert_candidate(
            con,
            title="Cozy Space Tea House",
            author="Clara Bell",
            source_id=source_id,
            score=60.0,
            status="saved",
            genres=["Fantasy"],
        )
        _insert_candidate(
            con,
            title="Quiet Harbor",
            author="Jules Mercer",
            source_id=source_id,
            score=88.0,
            status="saved",
            genres=["Mystery"],
        )

    with TestClient(main.app) as client:
        headers = authenticated_headers()
        discover_res = client.get(
            "/api/recommendations",
            params={
                "status": "recommended",
                "search": "cozy space",
                "search_mode": "semantic",
                "genre": "Fantasy",
            },
            headers=headers,
        )
        assert discover_res.status_code == 200
        assert [item["id"] for item in discover_res.json()] == [discover_match_id]
        discover_meta = json.loads(discover_res.headers["X-Bookward-Semantic-Search"])
        assert discover_meta == {
            "requested_mode": "semantic",
            "effective_mode": "literal",
            "status": "fallback",
            "reason": "missing_embeddings",
            "backend": "fastembed",
            "model": "BAAI/bge-small-en-v1.5",
            "cached": False,
        }

        shortlist_res = client.get(
            "/api/recommendations",
            params={
                "status": "saved",
                "search": "cozy space",
                "search_mode": "semantic",
            },
            headers=headers,
        )
        assert shortlist_res.status_code == 200
        assert [item["id"] for item in shortlist_res.json()] == [saved_match_id]
        shortlist_meta = json.loads(shortlist_res.headers["X-Bookward-Semantic-Search"])
        assert shortlist_meta["status"] == "fallback"
        assert shortlist_meta["effective_mode"] == "literal"
        assert shortlist_meta["reason"] == "missing_embeddings"

        token = profiles.create_profile_api_token("legacy", "semantic-missing-v1")["token"]
        v1_res = client.get(
            "/api/v1/recommendations",
            params={
                "status": "recommended",
                "search": "cozy space",
                "search_mode": "semantic",
                "genre": "Fantasy",
            },
            headers={"Authorization": f"Bearer {token}"},
        )
        assert v1_res.status_code == 200
        assert [item["id"] for item in v1_res.json()] == [discover_match_id]
        v1_meta = json.loads(v1_res.headers["X-Bookward-Semantic-Search"])
        assert v1_meta["status"] == "fallback"
        assert v1_meta["reason"] == "missing_embeddings"

        # When non-search filters already empty visible candidates, do not emit missing_embeddings fallback
        prefiltered_empty_res = client.get(
            "/api/recommendations",
            params={
                "status": "recommended",
                "search": "cozy space",
                "search_mode": "semantic",
                "genre": "History",
            },
            headers=headers,
        )
        assert prefiltered_empty_res.status_code == 200
        assert prefiltered_empty_res.json() == []
        prefiltered_meta = json.loads(prefiltered_empty_res.headers["X-Bookward-Semantic-Search"])
        assert prefiltered_meta["status"] == "active"
        assert prefiltered_meta["effective_mode"] == "semantic"
        assert prefiltered_meta["reason"] is None


def test_semantic_search_falls_back_on_stale_model_or_mismatched_dimensions_and_honors_release_asc(
    monkeypatch,
):
    initialize(seed_demo=False)
    stub = _StubDenseEmbedder(
        backend="ollama",
        model="nomic-embed-text-v2",
        default_vector=[1.0, 0.0, 0.0, 0.0],
    )
    monkeypatch.setattr(main, "get_embedder", lambda *args, **kwargs: stub)

    with transaction() as con:
        _set_embedding_target(con, backend="ollama", model="nomic-embed-text-v2", generation=5)
        source_id = _insert_source(con, "Feed", "https://example.com/feed.xml")

        later_id = _insert_candidate(
            con,
            title="Lanterns of Glass",
            author="Nora Finch",
            source_id=source_id,
            score=95.0,
            release_date="2027-10-01",
            date_kind="day",
        )
        earlier_id = _insert_candidate(
            con,
            title="Lanterns in Mist",
            author="Owen Hale",
            source_id=source_id,
            score=40.0,
            release_date="2027-03-15",
            date_kind="day",
        )
        non_literal_id = _insert_candidate(
            con,
            title="Iron Ledger",
            author="Victor Kane",
            source_id=source_id,
            score=99.0,
            release_date="2027-01-01",
            date_kind="day",
        )

        # Stale vector from a previous model
        _insert_embedding(
            con,
            entity_type="candidate",
            entity_id=later_id,
            vector=[1.0, 0.0, 0.0, 0.0],
            backend="ollama",
            model="nomic-embed-text-v1",
        )
        # Mismatched vector dimensions for the active model (2-D vs 4-D query)
        _insert_embedding(
            con,
            entity_type="candidate",
            entity_id=earlier_id,
            vector=[1.0, 0.0],
            backend="ollama",
            model="nomic-embed-text-v2",
        )
        # Stale vector from another backend
        _insert_embedding(
            con,
            entity_type="candidate",
            entity_id=non_literal_id,
            vector=[1.0, 0.0, 0.0, 0.0],
            backend="fastembed",
            model="BAAI/bge-small-en-v1.5",
        )

    with TestClient(main.app) as client:
        headers = authenticated_headers()
        page1 = client.get(
            "/api/recommendations",
            params={
                "status": "recommended",
                "search": "lanterns",
                "search_mode": "semantic",
                "sort": "release_asc",
                "limit": 1,
                "offset": 0,
            },
            headers=headers,
        )
        assert page1.status_code == 200
        assert [item["id"] for item in page1.json()] == [earlier_id]
        assert page1.headers["X-Bookward-Has-More"] == "true"
        meta1 = json.loads(page1.headers["X-Bookward-Semantic-Search"])
        assert meta1 == {
            "requested_mode": "semantic",
            "effective_mode": "literal",
            "status": "fallback",
            "reason": "missing_embeddings",
            "backend": "ollama",
            "model": "nomic-embed-text-v2",
            "cached": False,
        }

        page2 = client.get(
            "/api/recommendations",
            params={
                "status": "recommended",
                "search": "lanterns",
                "search_mode": "semantic",
                "sort": "release_asc",
                "limit": 1,
                "offset": 1,
            },
            headers=headers,
        )
        assert page2.status_code == 200
        assert [item["id"] for item in page2.json()] == [later_id]
        assert page2.headers["X-Bookward-Has-More"] == "false"
        meta2 = json.loads(page2.headers["X-Bookward-Semantic-Search"])
        assert meta2["status"] == "fallback"
        assert meta2["effective_mode"] == "literal"
        assert meta2["reason"] == "missing_embeddings"


def test_semantic_search_keeps_active_empty_result_when_embeddings_exist_below_threshold(
    monkeypatch,
):
    initialize(seed_demo=False)
    stub = _StubDenseEmbedder(
        backend="fastembed",
        model="BAAI/bge-small-en-v1.5",
        default_vector=[1.0, 0.0, 0.0, 0.0],
    )
    monkeypatch.setattr(main, "get_embedder", lambda *args, **kwargs: stub)

    with transaction() as con:
        _set_embedding_target(con, backend="fastembed", model="BAAI/bge-small-en-v1.5")
        source_id = _insert_source(con, "Feed", "https://example.com/feed.xml")
        # Title matches literally, but stored candidate vector for active model is orthogonal (0.0 < min_similarity)
        c1 = _insert_candidate(
            con,
            title="Cozy Space Fantasy",
            author="Nora Finch",
            source_id=source_id,
            score=80.0,
        )
        _insert_embedding(
            con,
            entity_type="candidate",
            entity_id=c1,
            vector=[0.0, 1.0, 0.0, 0.0],
            backend="fastembed",
            model="BAAI/bge-small-en-v1.5",
        )

    with TestClient(main.app) as client:
        headers = authenticated_headers()
        res = client.get(
            "/api/recommendations",
            params={
                "status": "recommended",
                "search": "cozy space fantasy",
                "search_mode": "semantic",
            },
            headers=headers,
        )
        assert res.status_code == 200
        assert res.json() == []
        meta = json.loads(res.headers["X-Bookward-Semantic-Search"])
        assert meta == {
            "requested_mode": "semantic",
            "effective_mode": "semantic",
            "status": "active",
            "reason": None,
            "backend": "fastembed",
            "model": "BAAI/bge-small-en-v1.5",
            "cached": False,
        }
