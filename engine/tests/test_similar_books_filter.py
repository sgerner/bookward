import asyncio
import json

import numpy as np
import pytest
from fastapi.testclient import TestClient

from auth_helpers import authenticated_headers

from afterword_engine import embeddings, main, scoring
from afterword_engine.database import initialize, normalize_key, rows, transaction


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
) -> int:
    cur = con.execute(
        "INSERT INTO candidates(title, author, description, source_id, genres, score, status, normalized_key) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            title,
            author,
            description,
            source_id,
            json.dumps(genres or []),
            score,
            status,
            normalize_key(title, author) + f"::{source_id}::{score}",
        ),
    )
    cid = int(cur.lastrowid)
    con.execute(
        "UPDATE candidate_quality SET quality_status='accepted' WHERE candidate_id=?",
        (cid,),
    )
    return cid


def _insert_read(con, *, title: str, author: str, rating: float | None = 5.0) -> int:
    cur = con.execute(
        "INSERT INTO reads(title, author, rating, source) VALUES (?, ?, ?, 'manual')",
        (title, author, rating),
    )
    return int(cur.lastrowid)


def _insert_embedding(
    con,
    *,
    entity_type: str,
    entity_id: int,
    vector: list[float],
    backend: str | None = None,
    model: str | None = None,
) -> None:
    # Synthetic directions exercise the model-vector path. As in serving,
    # a cached vector is valid only for the exact text used to produce it.
    target = dict(con.execute("SELECT key,value FROM settings WHERE key IN ('embedding_backend','embedding_model')"))
    backend = backend or target["embedding_backend"]
    model = model or target["embedding_model"]
    table = "reads" if entity_type == "read" else "candidates"
    item = dict(con.execute(f"SELECT * FROM {table} WHERE id=?", (entity_id,)).fetchone())
    digest = embeddings.content_hash(scoring.document(item))
    arr = np.asarray(vector, dtype=np.float32)
    con.execute(
        "INSERT OR REPLACE INTO embeddings(entity_type, entity_id, backend, model, vector, dimensions, content_hash) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (entity_type, entity_id, backend, model, arr.tobytes(), int(arr.size), digest),
    )


def _set_embedding_target(con, *, backend: str = "local", model: str = "hashing-768") -> None:
    con.execute(
        "INSERT OR REPLACE INTO settings(key, value) VALUES ('embedding_backend', ?)",
        (backend,),
    )
    con.execute(
        "INSERT OR REPLACE INTO settings(key, value) VALUES ('embedding_model', ?)",
        (model,),
    )


def test_similar_to_read_ranks_by_cosine_similarity_with_score_tiebreaker_and_no_mutation(
    monkeypatch,
):
    initialize(seed_demo=False)
    monkeypatch.setattr(
        embeddings,
        "get_embedder",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("embedder must not be called")),
    )

    with transaction() as con:
        _set_embedding_target(con, backend="fastembed", model="BAAI/bge-small-en-v1.5")
        source_id = _insert_source(con, "Speculative Feed", "https://example.com/spec.xml")
        read_id = _insert_read(con, title="Piranesi", author="Susanna Clarke")
        _insert_embedding(con, entity_type="read", entity_id=read_id, vector=[1.0, 0.0, 0.0, 0.0])

        # Base score ordering would be: far (99) > tie_high (80) > close (50) > tie_low (40)
        # Cosine similarity ordering should be: close (1.0) > tie_high (0.707, score 80) > tie_low (0.707, score 40) > far (0.0)
        close_id = _insert_candidate(
            con,
            title="The Tide-Keeper's House",
            author="Eleanor Vance",
            source_id=source_id,
            score=50.0,
            genres=["Fantasy"],
        )
        tie_low_id = _insert_candidate(
            con,
            title="Letters from the Pale Cloister",
            author="Miriam Solis",
            source_id=source_id,
            score=40.0,
            genres=["Fantasy"],
        )
        tie_high_id = _insert_candidate(
            con,
            title="The Cartographer of Glass",
            author="Julian Thorne",
            source_id=source_id,
            score=80.0,
            genres=["Literary Fiction"],
        )
        far_id = _insert_candidate(
            con,
            title="Orbital Mechanics Primer",
            author="A. Scientist",
            source_id=source_id,
            score=99.0,
            genres=["Science"],
        )
        uncached_candidate_id = _insert_candidate(
            con,
            title="Uncached Unread Book",
            author="Someone New",
            source_id=source_id,
            score=95.0,
            genres=["Fantasy"],
        )
        _insert_embedding(con, entity_type="candidate", entity_id=close_id, vector=[2.0, 0.0, 0.0, 0.0])
        _insert_embedding(con, entity_type="candidate", entity_id=tie_low_id, vector=[1.0, 1.0, 0.0, 0.0])
        _insert_embedding(con, entity_type="candidate", entity_id=tie_high_id, vector=[1.0, 1.0, 0.0, 0.0])
        _insert_embedding(con, entity_type="candidate", entity_id=far_id, vector=[0.0, 1.0, 0.0, 0.0])

    with TestClient(main.app) as client:
        headers = authenticated_headers()
        # Base ordering unaffected
        base_res = client.get("/api/recommendations?status=recommended&limit=10", headers=headers)
        assert base_res.status_code == 200
        assert "X-Bookward-Similar-Anchor" not in base_res.headers
        assert [item["id"] for item in base_res.json()][:5] == [
            far_id,
            uncached_candidate_id,
            tie_high_id,
            close_id,
            tie_low_id,
        ]

        # Similarity ordering
        res = client.get(
            f"/api/recommendations?status=recommended&similar_to_read={read_id}&limit=10",
            headers=headers,
        )
        assert res.status_code == 200
        assert res.headers["X-Bookward-Has-More"] == "false"
        anchor = json.loads(res.headers["X-Bookward-Similar-Anchor"])
        assert anchor == {
            "entity_type": "read",
            "entity_id": read_id,
            "title": "Piranesi",
            "author": "Susanna Clarke",
            "cache_status": "cached",
        }
        items = res.json()
        assert [item["id"] for item in items] == [close_id, tie_high_id, tie_low_id, far_id]
        # Persisted scores are preserved and not overwritten
        assert [item["score"] for item in items] == [50.0, 80.0, 40.0, 99.0]

        # Pagination works cleanly
        page1 = client.get(
            f"/api/recommendations?status=recommended&similar_to_read={read_id}&limit=2&offset=0",
            headers=headers,
        )
        assert page1.status_code == 200
        assert page1.headers["X-Bookward-Has-More"] == "true"
        assert [item["id"] for item in page1.json()] == [close_id, tie_high_id]

        page2 = client.get(
            f"/api/recommendations?status=recommended&similar_to_read={read_id}&limit=2&offset=2",
            headers=headers,
        )
        assert page2.status_code == 200
        assert page2.headers["X-Bookward-Has-More"] == "false"
        assert [item["id"] for item in page2.json()] == [tie_low_id, far_id]


def test_similar_to_candidate_excludes_anchor_and_duplicates_and_combines_filters():
    initialize(seed_demo=False)
    with transaction() as con:
        _set_embedding_target(con, backend="fastembed", model="BAAI/bge-small-en-v1.5")
        source_a = _insert_source(con, "Feed A", "https://example.com/a.xml")
        source_b = _insert_source(con, "Feed B", "https://example.com/b.xml")

        anchor_id = _insert_candidate(
            con,
            title="The Starless Sea",
            author="Erin Morgenstern",
            source_id=source_a,
            score=90.0,
            status="recommended",
            genres=["Fantasy"],
        )
        # Duplicate work edition (subtitle/edition variant) that should be excluded by work identity
        dup_id = _insert_candidate(
            con,
            title="The Starless Sea: A Novel",
            author="Erin Morgenstern",
            source_id=source_b,
            score=85.0,
            status="recommended",
            genres=["Fantasy"],
        )
        match_a = _insert_candidate(
            con,
            title="The Night Circus",
            author="Erin Morgenstern",
            source_id=source_a,
            score=70.0,
            genres=["Fantasy"],
        )
        match_b = _insert_candidate(
            con,
            title="The Ten Thousand Doors of January",
            author="Alix E. Harrow",
            source_id=source_b,
            score=75.0,
            genres=["Historical Fantasy"],
        )
        _insert_embedding(con, entity_type="candidate", entity_id=anchor_id, vector=[1.0, 0.0, 0.0])
        _insert_embedding(con, entity_type="candidate", entity_id=dup_id, vector=[1.0, 0.0, 0.0])
        _insert_embedding(con, entity_type="candidate", entity_id=match_a, vector=[0.9, 0.1, 0.0])
        _insert_embedding(con, entity_type="candidate", entity_id=match_b, vector=[0.8, 0.2, 0.0])

    with TestClient(main.app) as client:
        headers = authenticated_headers()
        res = client.get(
            f"/api/recommendations?status=recommended&similar_to_candidate={anchor_id}&limit=10",
            headers=headers,
        )
        assert res.status_code == 200
        ids = [item["id"] for item in res.json()]
        assert anchor_id not in ids
        assert dup_id not in ids
        assert ids == [match_a, match_b]

        # Combine with source_id filter
        res_src = client.get(
            f"/api/recommendations?status=recommended&similar_to_candidate={anchor_id}&source_id={source_b}",
            headers=headers,
        )
        assert res_src.status_code == 200
        assert [item["id"] for item in res_src.json()] == [match_b]

        # Combine with search and genre
        res_search = client.get(
            f"/api/recommendations?status=recommended&similar_to_candidate={anchor_id}&search=January&genre=Historical+Fantasy",
            headers=headers,
        )
        assert res_search.status_code == 200
        assert [item["id"] for item in res_search.json()] == [match_b]


def test_similar_filter_rejects_both_params_with_400_and_handles_uncached_anchor():
    initialize(seed_demo=False)
    with transaction() as con:
        _set_embedding_target(con, backend="local", model="hashing-768")
        source_id = _insert_source(con, "Feed", "https://example.com/feed.xml")
        read_id = _insert_read(con, title="Brand New Read", author="New Author")
        cand_id = _insert_candidate(
            con,
            title="Cached Candidate",
            author="Author B",
            source_id=source_id,
            score=80.0,
        )
        _insert_embedding(con, entity_type="candidate", entity_id=cand_id, vector=[1.0, 0.0])
        # Store vector for read_id under a DIFFERENT model so active model is uncached
        _insert_embedding(
            con,
            entity_type="read",
            entity_id=read_id,
            vector=[1.0, 0.0],
            backend="local",
            model="different-model",
        )

    with TestClient(main.app) as client:
        headers = authenticated_headers()
        bad = client.get(
            f"/api/recommendations?status=recommended&similar_to_read={read_id}&similar_to_list=1",
            headers=headers,
        )
        assert bad.status_code == 400

        uncached = client.get(
            f"/api/recommendations?status=recommended&similar_to_read={read_id}",
            headers=headers,
        )
        assert uncached.status_code == 200
        assert uncached.json() == []
        assert uncached.headers["X-Bookward-Has-More"] == "false"
        anchor = json.loads(uncached.headers["X-Bookward-Similar-Anchor"])
        assert anchor == {
            "entity_type": "read",
            "entity_id": read_id,
            "title": "Brand New Read",
            "author": "New Author",
            "cache_status": "uncached",
        }

        missing = client.get(
            "/api/recommendations?status=recommended&similar_to_read=999999",
            headers=headers,
        )
        assert missing.status_code == 200
        assert missing.json() == []
        missing_anchor = json.loads(missing.headers["X-Bookward-Similar-Anchor"])
        assert missing_anchor["cache_status"] == "not_found"


def test_score_all_caches_unrated_read_embeddings_without_changing_taste_scores():
    initialize(seed_demo=False)
    with transaction() as con:
        _set_embedding_target(con, backend="local", model="hashing-768")
        source_id = _insert_source(con, "Speculative Feed", "https://example.com/spec.xml")
        rated_id = _insert_read(
            con,
            title="Piranesi",
            author="Susanna Clarke",
            rating=5.0,
        )
        cand_ocean_id = _insert_candidate(
            con,
            title="Deep Sea Cartography",
            author="Nora Calder",
            source_id=source_id,
            score=0.0,
            status="new",
            genres=["Oceanography", "History"],
            description="Deep sea cartography expeditions and maritime charts by Nora Calder.",
        )
        cand_botany_id = _insert_candidate(
            con,
            title="Botanical Glasshouses",
            author="Hector Vance",
            source_id=source_id,
            score=0.0,
            status="new",
            genres=["Botany", "Architecture"],
            description="Botanical glasshouses and conservatory floras by Hector Vance.",
        )
        cand_labyrinth_id = _insert_candidate(
            con,
            title="The House of Tides",
            author="Susanna Clarke",
            source_id=source_id,
            score=0.0,
            status="new",
            genres=["Fantasy"],
            description="Labyrinthine halls and statues echoing Piranesi.",
        )

    assert asyncio.run(scoring.score_all()) == 3
    rated_only_scores = {
        int(row["id"]): (float(row["score"]), row["explanation"])
        for row in rows("SELECT id, score, explanation FROM candidates ORDER BY id")
    }

    with transaction() as con:
        unrated_none_id = _insert_read(
            con,
            title="Deep Sea Cartography Notes",
            author="Nora Calder",
            rating=None,
        )
        unrated_zero_id = _insert_read(
            con,
            title="Botanical Glasshouses Field Guide",
            author="Hector Vance",
            rating=0,
        )

    assert asyncio.run(scoring.score_all()) == 3
    with_unrated_scores = {
        int(row["id"]): (float(row["score"]), row["explanation"])
        for row in rows("SELECT id, score, explanation FROM candidates ORDER BY id")
    }
    assert with_unrated_scores == rated_only_scores

    with TestClient(main.app) as client:
        headers = authenticated_headers()

        res_none = client.get(
            f"/api/recommendations?status=recommended&similar_to_read={unrated_none_id}&limit=10",
            headers=headers,
        )
        assert res_none.status_code == 200
        anchor_none = json.loads(res_none.headers["X-Bookward-Similar-Anchor"])
        assert anchor_none == {
            "entity_type": "read",
            "entity_id": unrated_none_id,
            "title": "Deep Sea Cartography Notes",
            "author": "Nora Calder",
            "cache_status": "cached",
        }
        items_none = res_none.json()
        assert [item["id"] for item in items_none] == [cand_ocean_id]

        res_zero = client.get(
            f"/api/recommendations?status=recommended&similar_to_read={unrated_zero_id}&limit=10",
            headers=headers,
        )
        assert res_zero.status_code == 200
        anchor_zero = json.loads(res_zero.headers["X-Bookward-Similar-Anchor"])
        assert anchor_zero == {
            "entity_type": "read",
            "entity_id": unrated_zero_id,
            "title": "Botanical Glasshouses Field Guide",
            "author": "Hector Vance",
            "cache_status": "cached",
        }
        items_zero = res_zero.json()
        assert [item["id"] for item in items_zero] == [cand_botany_id]

        res_rated = client.get(
            f"/api/recommendations?status=recommended&similar_to_read={rated_id}&limit=10",
            headers=headers,
        )
        assert res_rated.status_code == 200
        anchor_rated = json.loads(res_rated.headers["X-Bookward-Similar-Anchor"])
        assert anchor_rated["cache_status"] == "cached"
        assert res_rated.json()[0]["id"] == cand_labyrinth_id


def test_score_all_caches_embeddings_when_all_reads_are_unrated():
    initialize(seed_demo=False)
    with transaction() as con:
        _set_embedding_target(con, backend="local", model="hashing-768")
        source_id = _insert_source(con, "Unrated Feed", "https://example.com/unrated.xml")
        unrated_none_id = _insert_read(
            con,
            title="Glacier Fieldwork",
            author="Astrid Lind",
            rating=None,
        )
        unrated_zero_id = _insert_read(
            con,
            title="Clockwork Navigation",
            author="Tomasz Kowalski",
            rating=0,
        )
        cand_glacier_id = _insert_candidate(
            con,
            title="Glacier Fieldwork Atlas",
            author="Astrid Lind",
            source_id=source_id,
            score=0.0,
            status="new",
            genres=["Earth Science"],
            description="Glacier fieldwork and polar ice expeditions by Astrid Lind.",
        )
        cand_clockwork_id = _insert_candidate(
            con,
            title="Clockwork Navigation Tables",
            author="Tomasz Kowalski",
            source_id=source_id,
            score=0.0,
            status="new",
            genres=["History"],
            description="Clockwork navigation instruments and marine chronometers by Tomasz Kowalski.",
        )

    assert asyncio.run(scoring.score_all()) == 2

    cached_reads = {
        int(row["entity_id"]): int(row["dimensions"])
        for row in rows(
            "SELECT entity_id, dimensions FROM embeddings "
            "WHERE entity_type='read' AND backend='local' AND model='hashing-768'"
        )
    }
    assert cached_reads == {unrated_none_id: 768, unrated_zero_id: 768}

    with TestClient(main.app) as client:
        headers = authenticated_headers()

        res_none = client.get(
            f"/api/recommendations?status=recommended&similar_to_read={unrated_none_id}&limit=10",
            headers=headers,
        )
        assert res_none.status_code == 200
        assert json.loads(res_none.headers["X-Bookward-Similar-Anchor"])["cache_status"] == "cached"
        assert [item["id"] for item in res_none.json()] == [cand_glacier_id]

        res_zero = client.get(
            f"/api/recommendations?status=recommended&similar_to_read={unrated_zero_id}&limit=10",
            headers=headers,
        )
        assert res_zero.status_code == 200
        assert json.loads(res_zero.headers["X-Bookward-Similar-Anchor"])["cache_status"] == "cached"
        assert [item["id"] for item in res_zero.json()] == [cand_clockwork_id]


def test_similar_to_list_centroid_ranks_candidates_excludes_members_and_paginates(
    monkeypatch,
):
    initialize(seed_demo=False)
    monkeypatch.setattr(
        embeddings,
        "get_embedder",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("embedder must not be called")),
    )

    with transaction() as con:
        _set_embedding_target(con, backend="fastembed", model="BAAI/bge-small-en-v1.5")
        source_a = _insert_source(con, "Feed A", "https://example.com/a.xml")
        source_b = _insert_source(con, "Feed B", "https://example.com/b.xml")

        # List members: one read along +X and one candidate along +Y -> unit centroid along (1, 1, 0, 0) / sqrt(2)
        list_read_id = _insert_read(con, title="Wayfarers", author="Becky Chambers")
        list_cand_id = _insert_candidate(
            con,
            title="Station Eternity",
            author="Mur Lafferty",
            source_id=source_a,
            score=92.0,
            status="saved",
            genres=["Science Fiction"],
        )
        # Duplicate edition of list candidate (recommended) must be excluded via WorkIdentityIndex
        dup_cand_id = _insert_candidate(
            con,
            title="Station Eternity: A Novel",
            author="Mur Lafferty",
            source_id=source_b,
            score=95.0,
            status="recommended",
            genres=["Science Fiction"],
        )
        # Duplicate edition of list read must also be excluded via WorkIdentityIndex
        dup_read_cand_id = _insert_candidate(
            con,
            title="Wayfarers: Deluxe Edition",
            author="Becky Chambers",
            source_id=source_b,
            score=96.0,
            status="recommended",
            genres=["Science Fiction"],
        )
        # Uncached list item to test partial seed_count < total_seed_count
        uncached_list_read_id = _insert_read(con, title="Uncached Cozy", author="A. Writer")

        # Candidates to rank:
        # centroid_best along (1, 1, 0, 0) -> cosine 1.0
        # tie_high and tie_low along (1, 0, 0, 0) -> cosine 0.707, broken by score (85 > 45)
        # far along (0, 0, 1, 0) -> cosine 0.0
        centroid_best_id = _insert_candidate(
            con,
            title="Cozy Orbital Tea",
            author="Nora Bright",
            source_id=source_a,
            score=40.0,
            genres=["Science Fiction"],
        )
        tie_low_id = _insert_candidate(
            con,
            title="Quiet Nebula",
            author="Liam Frost",
            source_id=source_a,
            score=45.0,
            genres=["Science Fiction"],
        )
        tie_high_id = _insert_candidate(
            con,
            title="Starlight Diner",
            author="Maya Chen",
            source_id=source_b,
            score=85.0,
            genres=["Science Fiction"],
        )
        far_id = _insert_candidate(
            con,
            title="Tax Accounting Manual",
            author="R. Ledger",
            source_id=source_a,
            score=99.0,
            genres=["Business"],
        )

        # Non-unit raw magnitudes to verify row-normalization before pooling
        _insert_embedding(con, entity_type="read", entity_id=list_read_id, vector=[10.0, 0.0, 0.0, 0.0])
        _insert_embedding(con, entity_type="candidate", entity_id=list_cand_id, vector=[0.0, 2.0, 0.0, 0.0])
        _insert_embedding(con, entity_type="candidate", entity_id=dup_cand_id, vector=[1.0, 1.0, 0.0, 0.0])
        _insert_embedding(con, entity_type="candidate", entity_id=dup_read_cand_id, vector=[1.0, 1.0, 0.0, 0.0])
        _insert_embedding(con, entity_type="candidate", entity_id=centroid_best_id, vector=[1.0, 1.0, 0.0, 0.0])
        _insert_embedding(con, entity_type="candidate", entity_id=tie_low_id, vector=[1.0, 0.0, 0.0, 0.0])
        _insert_embedding(con, entity_type="candidate", entity_id=tie_high_id, vector=[1.0, 0.0, 0.0, 0.0])
        _insert_embedding(con, entity_type="candidate", entity_id=far_id, vector=[0.0, 0.0, 1.0, 0.0])

        cur = con.execute(
            "INSERT INTO custom_lists(name, description) VALUES (?, ?)",
            ("Cozy Space Opera", "Found family in space"),
        )
        list_id = int(cur.lastrowid)
        con.execute(
            "INSERT INTO custom_list_items(list_id, read_id, position) VALUES (?, ?, 1)",
            (list_id, list_read_id),
        )
        con.execute(
            "INSERT INTO custom_list_items(list_id, candidate_id, position) VALUES (?, ?, 2)",
            (list_id, list_cand_id),
        )
        con.execute(
            "INSERT INTO custom_list_items(list_id, read_id, position) VALUES (?, ?, 3)",
            (list_id, uncached_list_read_id),
        )

        # Also create an empty list and an uncached list
        empty_list_id = int(
            con.execute(
                "INSERT INTO custom_lists(name, description) VALUES (?, ?)",
                ("Empty Shelf", ""),
            ).lastrowid
        )
        uncached_list_id = int(
            con.execute(
                "INSERT INTO custom_lists(name, description) VALUES (?, ?)",
                ("Fresh Uncached List", ""),
            ).lastrowid
        )
        con.execute(
            "INSERT INTO custom_list_items(list_id, read_id, position) VALUES (?, ?, 1)",
            (uncached_list_id, uncached_list_read_id),
        )

    with TestClient(main.app) as client:
        headers = authenticated_headers()
        res = client.get(
            f"/api/recommendations?status=recommended&similar_to_list={list_id}&limit=10",
            headers=headers,
        )
        assert res.status_code == 200
        assert res.headers["X-Bookward-Has-More"] == "false"
        anchor = json.loads(res.headers["X-Bookward-Similar-Anchor"])
        assert anchor == {
            "entity_type": "list",
            "entity_id": list_id,
            "title": "Cozy Space Opera",
            "author": "",
            "cache_status": "cached",
            "seed_count": 2,
            "total_seed_count": 3,
        }
        ids = [item["id"] for item in res.json()]
        assert dup_cand_id not in ids
        assert dup_read_cand_id not in ids
        assert list_cand_id not in ids
        assert ids == [centroid_best_id, tie_high_id, tie_low_id, far_id]

        # Pagination stability
        page1 = client.get(
            f"/api/recommendations?status=recommended&similar_to_list={list_id}&limit=2&offset=0",
            headers=headers,
        )
        page2 = client.get(
            f"/api/recommendations?status=recommended&similar_to_list={list_id}&limit=2&offset=2",
            headers=headers,
        )
        assert page1.status_code == 200 and page1.headers["X-Bookward-Has-More"] == "true"
        assert page2.status_code == 200 and page2.headers["X-Bookward-Has-More"] == "false"
        assert [item["id"] for item in page1.json()] == [centroid_best_id, tie_high_id]
        assert [item["id"] for item in page2.json()] == [tie_low_id, far_id]

        # Empty list returns uncached with 0/0 counts
        empty_res = client.get(
            f"/api/recommendations?status=recommended&similar_to_list={empty_list_id}",
            headers=headers,
        )
        assert empty_res.status_code == 200
        assert empty_res.json() == []
        assert json.loads(empty_res.headers["X-Bookward-Similar-Anchor"]) == {
            "entity_type": "list",
            "entity_id": empty_list_id,
            "title": "Empty Shelf",
            "author": "",
            "cache_status": "uncached",
            "seed_count": 0,
            "total_seed_count": 0,
        }

        # Uncached list returns uncached with 0/1 counts
        uncached_res = client.get(
            f"/api/recommendations?status=recommended&similar_to_list={uncached_list_id}",
            headers=headers,
        )
        assert uncached_res.status_code == 200
        assert uncached_res.json() == []
        assert json.loads(uncached_res.headers["X-Bookward-Similar-Anchor"]) == {
            "entity_type": "list",
            "entity_id": uncached_list_id,
            "title": "Fresh Uncached List",
            "author": "",
            "cache_status": "uncached",
            "seed_count": 0,
            "total_seed_count": 1,
        }

        # Missing list returns not_found
        missing_res = client.get(
            "/api/recommendations?status=recommended&similar_to_list=999999",
            headers=headers,
        )
        assert missing_res.status_code == 200
        assert missing_res.json() == []
        assert json.loads(missing_res.headers["X-Bookward-Similar-Anchor"]) == {
            "entity_type": "list",
            "entity_id": 999999,
            "title": "",
            "author": "",
            "cache_status": "not_found",
            "seed_count": 0,
            "total_seed_count": 0,
        }

        # Mutual exclusion returns HTTP 400
        for bad_query in (
            f"status=recommended&similar_to_list={list_id}&similar_to_read={list_read_id}",
            f"status=recommended&similar_to_list={list_id}&similar_to_candidate={list_cand_id}",
            f"status=recommended&similar_to_list={list_id}&search=cozy&search_mode=semantic",
        ):
            bad_res = client.get(f"/api/recommendations?{bad_query}", headers=headers)
            assert bad_res.status_code == 400



def _cache_local_vectors(con, entity_type, ids):
    table = "reads" if entity_type == "read" else "candidates"
    docs = [
        scoring.document(dict(con.execute(f"SELECT * FROM {table} WHERE id=?", (key,)).fetchone()))
        for key in ids
    ]
    vectors = embeddings.LocalHashingEmbedder()._embed_sync(docs)
    for key, vector in zip(ids, vectors, strict=True):
        _insert_embedding(con, entity_type=entity_type, entity_id=key, vector=vector)
    return vectors


def test_find_similar_local_ignores_collisions_and_rejects_stale_vectors_without_writes():
    initialize(seed_demo=False)
    with transaction() as con:
        _set_embedding_target(con)
        sid = _insert_source(con, "Local", "https://example.com/local.xml")
        read_id = _insert_read(con, title="Lighthouse", author="L", rating=None)
        collision = _insert_candidate(con, title="Phoenix", author="P", source_id=sid, score=85)
        match = _insert_candidate(con, title="Lighthouse Keeper", author="K", source_id=sid, score=20)
        [anchor_vector] = _cache_local_vectors(con, "read", [read_id])
        candidates = _cache_local_vectors(con, "candidate", [collision, match])
        np.testing.assert_array_equal(anchor_vector, candidates[0])
        before = list(con.execute("SELECT * FROM embeddings ORDER BY rowid"))
    with TestClient(main.app, headers=authenticated_headers()) as client:
        url = f"/api/recommendations?status=recommended&similar_to_read={read_id}"
        result = client.get(url)
        assert result.status_code == 200
        assert [item["id"] for item in result.json()] == [match]
        assert client.get(url + "&limit=1").headers["X-Bookward-Has-More"] == "false"
        with transaction() as con:
            con.execute("UPDATE candidates SET title='Something Else' WHERE id=?", (match,))
        empty = client.get(url)
        assert empty.json() == []
        assert json.loads(empty.headers["X-Bookward-Similar-Anchor"])["cache_status"] == "cached"
        with transaction() as con:
            con.execute("UPDATE reads SET author='Updated Credit' WHERE id=?", (read_id,))
        stale = client.get(url)
        assert stale.json() == []
        assert json.loads(stale.headers["X-Bookward-Similar-Anchor"])["cache_status"] == "uncached"
    with transaction() as con:
        assert list(con.execute("SELECT * FROM embeddings ORDER BY rowid")) == before


def test_local_list_uses_only_current_seeds_but_excludes_every_member(monkeypatch):
    initialize(seed_demo=False)
    with transaction() as con:
        _set_embedding_target(con)
        sid = _insert_source(con, "Local", "https://example.com/local.xml")
        read_id = _insert_read(con, title="Dune", author="Frank Herbert")
        seed = _insert_candidate(con, title="Summer Garden", author="Rae Eaton", source_id=sid, score=93)
        novel = _insert_candidate(
            con, title="Ender's Game", author="Orson Scott Card", source_id=sid, score=37,
        )
        other = _insert_candidate(con, title="Autumn Garden", author="Anna Wood", source_id=sid, score=82)
        _cache_local_vectors(con, "read", [read_id])
        _cache_local_vectors(con, "candidate", [seed, novel, other])
        list_id = con.execute("INSERT INTO custom_lists(name) VALUES ('Mixed favorites')").lastrowid
        con.execute("INSERT INTO custom_list_items(list_id,read_id,position) VALUES (?,?,1)", (list_id, read_id))
        con.execute("INSERT INTO custom_list_items(list_id,candidate_id,position) VALUES (?,?,2)", (list_id, seed))
    with TestClient(main.app, headers=authenticated_headers()) as client:
        url = f"/api/recommendations?status=recommended&similar_to_list={list_id}"
        both = client.get(url)
        assert json.loads(both.headers["X-Bookward-Similar-Anchor"])["seed_count"] == 2
        assert {item["id"] for item in both.json()} == {other, novel}
        with transaction() as con:
            con.execute("UPDATE candidates SET description='Updated text' WHERE id=?", (seed,))
        one = client.get(url)
        assert json.loads(one.headers["X-Bookward-Similar-Anchor"])["seed_count"] == 1
        assert [item["id"] for item in one.json()] == [novel]
        monkeypatch.setattr(main.settings, "community_ratings_enabled", False)
        # Neither book has local evidence for the single remaining seed.
        assert client.get(url).json() == []


def test_local_centroid_averages_evidence_and_fit_cannot_create_a_match():
    from afterword_engine.similar_books import adjust_for_fit, local_similarities

    seeds = [{"title": "Polar Night", "catalog_subjects": ["Antarctica"]}, {"title": "Cloud Atlas"}]
    candidates = [
        {"title": "Night Shift", "score": 1}, {"title": "Night Sky", "score": 100},
        {"title": "Glaciers", "genres": ["Antarctica"], "score": 50},
        {"title": "Cookbook", "score": 99}, {"title": "Cloud Nine"},
    ]
    raw = local_similarities(seeds, candidates, None)
    np.testing.assert_allclose(raw, np.mean([local_similarities([s], candidates, None) for s in seeds], axis=0))
    assert raw[0] == raw[1] > 0
    assert raw[2] > 0
    assert raw[3] == 0
    adjusted = adjust_for_fit(raw, candidates)
    assert adjusted[3] == 0 and adjusted[4] == raw[4]
    assert adjusted[1] > adjusted[0]
    np.testing.assert_allclose(adjusted, raw * [0.6, 1.4, 0.92, 1.4, 1.0])
    assert candidates[0]["score"] == 1


def test_only_verified_synopsis_connects_local_read_and_list_after_cache_check(monkeypatch):
    from test_coauthor_refresh_regression import _cache_synopsis

    read, text = _cache_synopsis("openlibrary_work")
    monkeypatch.setattr(main.settings, "community_ratings_enabled", False)
    with transaction() as con:
        _set_embedding_target(con)
        sid = _insert_source(con, "Local", "https://example.com/local.xml")
        found = _insert_candidate(con, title="Albatross", author="Kim Lee", source_id=sid, score=21)
        noise = _insert_candidate(con, title="Runaway", author="Steve Clark", source_id=sid, score=99)
        _cache_local_vectors(con, "read", [read["id"]])
        _cache_local_vectors(con, "candidate", [found, noise])
        list_id = con.execute("INSERT INTO custom_lists(name) VALUES ('Island travel')").lastrowid
        con.execute("INSERT INTO custom_list_items(list_id,read_id,position) VALUES (?,?,1)", (list_id, read["id"]))
        before = list(con.execute("SELECT * FROM embeddings ORDER BY rowid"))
    with TestClient(main.app, headers=authenticated_headers()) as client:
        urls = [
            f"/api/recommendations?status=recommended&similar_to_read={read['id']}",
            f"/api/recommendations?status=recommended&similar_to_list={list_id}",
        ]
        for url in urls:
            reply = client.get(url)
            assert reply.status_code == 200
            assert [item["id"] for item in reply.json()] == [found]
            assert text not in reply.text
            assert "catalog_synopsis" not in reply.headers["X-Bookward-Similar-Anchor"]
        with transaction() as con:
            con.execute("UPDATE read_metadata SET description='A different albatross' WHERE read_id=?", (read["id"],))
        for url in urls:
            reply = client.get(url)
            assert reply.json() == []
            assert json.loads(reply.headers["X-Bookward-Similar-Anchor"])["cache_status"] == "cached"
        with transaction() as con:
            assert list(con.execute("SELECT * FROM embeddings ORDER BY rowid")) == before


def test_local_candidate_filter_drops_shared_format_labels_before_paging(monkeypatch):
    initialize(seed_demo=False)
    monkeypatch.setattr(main.settings, "community_ratings_enabled", False)
    with transaction() as con:
        _set_embedding_target(con)
        sid = _insert_source(con, "Local", "https://example.com/local.xml")

        def add(title, author, genre, score):
            return _insert_candidate(
                con, title=title, author=author, source_id=sid, score=score,
                genres=["Kindle Store", "Kindle eBooks", "Literature & Fiction", genre],
            )

        anchor = add("1984 (Kindle Edition)", "Jane Woods", "Dystopia", 55)
        decoy = add("Carnival (Kindle Edition)", "Jane Field", "Gardening", 99)
        first = add("Rereading 1984", "Ezra May", "Politics", 55)
        second = add("Deserted", "Lynn Stone", "Dystopia", 44)
        _cache_local_vectors(con, "candidate", [anchor, decoy, first, second])
    with TestClient(main.app, headers=authenticated_headers()) as client:
        url = f"/api/recommendations?status=recommended&similar_to_candidate={anchor}&limit=1"
        pages = [client.get(url + f"&offset={n}") for n in range(3)]
        assert [[r["id"] for r in page.json()] for page in pages] == [[first], [second], []]
        assert [page.headers["X-Bookward-Has-More"] for page in pages] == ["true", "false", "false"]
        assert all(json.loads(p.headers["X-Bookward-Similar-Anchor"])["cache_status"] == "cached" for p in pages)


def test_local_word_blocks_normalize_after_filtering_and_reward_distinctive_words():
    from afterword_engine.similar_books import _content_weights, local_similarities

    assert _content_weights("1984") == {"1984": 1.0}
    assert _content_weights("Books 11 Paperback Kindle Edition") == {}
    assert np.linalg.norm(list(_content_weights("Albatross Birds Kindle Edition").values())) == pytest.approx(1.0)
    seed = {"title": "Voyage Albatross"}
    items = [{"title": "Albatross"}, *[{"title": "Voyage"} for _ in range(7)]]
    scores = local_similarities([seed], items, None)
    assert scores[0] > scores[1] > 0
    np.testing.assert_allclose(local_similarities([seed], items[::-1], None), scores[::-1])


def test_local_catalog_topics_require_a_match_and_cannot_override_opt_out():
    from afterword_engine.open_catalog import CatalogWork, catalog_key
    from afterword_engine.similar_books import local_similarities

    class Catalog:
        topic_codes = (0, catalog_key("travel"))

        def match(self, row, *, infer=False):
            assert not infer
            if row["title"] == "Bicycle":
                return CatalogWork(3, (1,), 0, 0)
            if row["title"] == "Journey":
                return CatalogWork(None, (), 0, 0, (catalog_key("travel"),))
            return None

    seed = [{"title": "Bicycle"}]
    choices = [{"title": "Journey"}, {"title": "Guide", "genres": ["Travel"]}, {"title": "Kitchen"}]
    assert local_similarities(seed, choices, None).tolist() == [0, 0, 0]
    scores = local_similarities(seed, choices, None, catalog=Catalog())
    assert scores[0] == scores[1] > 0 and scores[2] == 0


def test_local_similarities_contrastive_negative_seeds_lower_scores_and_clamp_non_negative():
    from afterword_engine.similar_books import local_similarities

    pos_seeds = [
        {"title": "Polar Expedition", "catalog_subjects": ["Antarctica", "Survival"]},
        {"title": "Ice Ship", "catalog_subjects": ["Antarctica", "Maritime"]},
    ]
    neg_seeds = [
        {"title": "Space Opera Romance", "catalog_subjects": ["Romance", "Space"]},
    ]
    candidates = [
        {"title": "Antarctica Survival", "genres": ["Antarctica", "Survival"]},
        {"title": "Antarctica Romance", "genres": ["Antarctica", "Romance", "Space"]},
        {"title": "Space Opera Romance", "genres": ["Romance", "Space"]},
        {"title": "Gardening Basics", "genres": ["Gardening"]},
    ]
    base_scores = local_similarities(pos_seeds, candidates, None)
    contrast_scores = local_similarities(
        pos_seeds,
        candidates,
        None,
        negative_seeds=neg_seeds,
    )
    assert np.all(np.isfinite(contrast_scores))
    assert np.all(contrast_scores >= 0.0)
    assert contrast_scores[0] == base_scores[0]
    assert contrast_scores[0] > contrast_scores[1]
    assert contrast_scores[1] < base_scores[1]
    assert contrast_scores[2] == 0.0
    assert contrast_scores[3] == 0.0


def test_less_like_cannot_create_a_match_from_an_opposing_community_vector():
    from afterword_engine.identity import book_identity
    from afterword_engine.similar_books import _community_scores, local_similarities

    class Reference:
        books = [book_identity("Anchor", "Example Author"), book_identity("Opposite", "Different Author")]
        choice = np.array([[1.0], [-1.0]])
        links = np.empty((2, 0), dtype=int)
        strengths = np.empty((2, 0))

        def match(self, work):
            return self.books.index(work) if work in self.books else None

    positive = [{"title": "Oak", "author": "Tree Person"}]
    negative = [{"title": "Anchor", "author": "Example Author"}]
    items = [{"title": "Opposite", "author": "Different Author"}]
    assert _community_scores(negative, [*negative, *items], Reference()).tolist() == [0.5, 0]
    assert local_similarities(positive, items, Reference(), negative).tolist() == [0]


def test_multi_seed_and_contrastive_embeddings_rank_and_exclude_all_anchors():
    initialize(seed_demo=False)
    with transaction() as con:
        _set_embedding_target(con, backend="openai", model="text-embedding-3-small")
        source_id = _insert_source(con, "Blend Feed", "https://example.com/blend.xml")
        pos_read_id = _insert_read(con, title="Ocean Mystery", author="Author One")
        pos_cand_id = _insert_candidate(
            con,
            title="Coastal Sleuth",
            author="Author Two",
            source_id=source_id,
            score=70.0,
        )
        neg_read_id = _insert_read(con, title="Grimdark War", author="Author Three")
        neg_cand_id = _insert_candidate(
            con,
            title="Dark Battlefield",
            author="Author Four",
            source_id=source_id,
            score=75.0,
        )
        ideal_cand_id = _insert_candidate(
            con,
            title="Harbor Detective",
            author="Author Five",
            source_id=source_id,
            score=60.0,
        )
        dark_cand_id = _insert_candidate(
            con,
            title="Ocean Battlefield",
            author="Author Six",
            source_id=source_id,
            score=95.0,
        )
        # Positive anchors point along +x; negative anchors point along +y.
        _insert_embedding(con, entity_type="read", entity_id=pos_read_id, vector=[1.0, 0.0, 0.0], backend="openai", model="text-embedding-3-small")
        _insert_embedding(con, entity_type="candidate", entity_id=pos_cand_id, vector=[0.9, 0.0, 0.4359], backend="openai", model="text-embedding-3-small")
        _insert_embedding(con, entity_type="read", entity_id=neg_read_id, vector=[0.0, 1.0, 0.0], backend="openai", model="text-embedding-3-small")
        _insert_embedding(con, entity_type="candidate", entity_id=neg_cand_id, vector=[0.0, 1.0, 0.0], backend="openai", model="text-embedding-3-small")
        # Harbor Detective is aligned with positive centroid and orthogonal to negative.
        _insert_embedding(con, entity_type="candidate", entity_id=ideal_cand_id, vector=[0.95, 0.0, 0.312], backend="openai", model="text-embedding-3-small")
        # Ocean Battlefield shares positive axis but also heavily matches negative axis.
        _insert_embedding(con, entity_type="candidate", entity_id=dark_cand_id, vector=[0.7, 0.714, 0.0], backend="openai", model="text-embedding-3-small")

    with TestClient(main.app) as client:
        headers = authenticated_headers()
        resp = client.get(
            f"/api/recommendations?status=recommended"
            f"&similar_to_read={pos_read_id}&similar_to_candidate={pos_cand_id}"
            f"&not_similar_to_read={neg_read_id}&not_similar_to_candidate={neg_cand_id}",
            headers=headers,
        )
        assert resp.status_code == 200
        items = resp.json()
        returned_ids = [item["id"] for item in items]
        assert pos_cand_id not in returned_ids
        assert neg_cand_id not in returned_ids
        assert returned_ids == [ideal_cand_id, dark_cand_id]
        anchor = json.loads(resp.headers["X-Bookward-Similar-Anchor"])
        assert anchor["entity_type"] == "blend"
        assert anchor["cache_status"] == "cached"
        assert len(anchor["positive_anchors"]) == 2
        assert len(anchor["negative_anchors"]) == 2

        token_resp = client.post(
            "/api/tokens",
            json={"name": "blend-test"},
            headers=headers,
        )
        assert token_resp.status_code in (200, 201)
        api_token = token_resp.json()["token"]
        v1_resp = client.get(
            f"/api/v1/recommendations?status=recommended"
            f"&similar_to_read={pos_read_id}&similar_to_candidate={pos_cand_id}"
            f"&not_similar_to_read={neg_read_id}",
            headers={"Authorization": f"Bearer {api_token}"},
        )
        assert v1_resp.status_code == 200
        assert [item["id"] for item in v1_resp.json()] == [ideal_cand_id, dark_cand_id, neg_cand_id]


def test_multi_seed_similarity_validation_errors():
    initialize(seed_demo=False)
    with TestClient(main.app) as client:
        headers = authenticated_headers()
        invalid_queries = [
            # Negative without positive
            "/api/recommendations?status=recommended&not_similar_to_read=1",
            "/api/recommendations?status=recommended&not_similar_to_candidate=2",
            # > 3 positive seeds
            "/api/recommendations?status=recommended&similar_to_read=1&similar_to_read=2&similar_to_candidate=3&similar_to_candidate=4",
            # > 2 negative seeds
            "/api/recommendations?status=recommended&similar_to_read=1&not_similar_to_read=2&not_similar_to_read=3&not_similar_to_candidate=4",
            # Overlap between positive and negative
            "/api/recommendations?status=recommended&similar_to_read=1&not_similar_to_read=1",
            "/api/recommendations?status=recommended&similar_to_candidate=5&not_similar_to_candidate=5",
            # Mixing similar_to_list with book seeds
            "/api/recommendations?status=recommended&similar_to_list=1&similar_to_read=2",
            "/api/recommendations?status=recommended&similar_to_list=1&not_similar_to_candidate=3",
            # Mutually exclusive with semantic search and contrast sort
            "/api/recommendations?status=recommended&search=ocean&search_mode=semantic&similar_to_read=1&similar_to_candidate=2",
            "/api/recommendations?status=recommended&sort=contrast&similar_to_read=1&not_similar_to_candidate=2",
        ]
        for query in invalid_queries:
            resp = client.get(query, headers=headers)
            assert resp.status_code == 400, f"Expected 400 for {query}, got {resp.status_code}"
