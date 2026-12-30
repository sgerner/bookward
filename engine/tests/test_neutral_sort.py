"""Unit and API tests for Discover neutral (taste-free) sorting."""

from __future__ import annotations

import json
from typing import Any

import numpy as np
from fastapi.testclient import TestClient

from afterword_engine import database, embeddings, main, scoring
from afterword_engine.recommendation_filters import rank_neutral_recommendations
from auth_helpers import authenticated_headers


def _seed_neutral_sort_candidates() -> int:
    database.initialize(seed_demo=False)
    with database.connect() as con:
        con.execute("DELETE FROM candidates")
        source_id = con.execute(
            "INSERT INTO sources(name,url,enabled,kind,is_default) VALUES(?,?,1,'rss',0)",
            ("Neutral Catalog Feed", "https://example.com/neutral.xml"),
        ).lastrowid
        assert source_id is not None

        candidates = [
            # (title, author, description, genres, release_date, date_kind, score, status, confidence)
            (
                "High Taste Older Book",
                "Favorite Author",
                "A story about lantern signals.",
                '["Science Fiction"]',
                "2023-03-01",
                "day",
                98.0,
                "recommended",
                0.9,
            ),
            (
                "Low Taste Newer Book",
                "Unknown Author",
                "A quiet mystery in an alpine village.",
                '["Mystery"]',
                "2026-08-15",
                "day",
                32.0,
                "recommended",
                0.8,
            ),
            (
                "Lantern",
                "Clara Moss",
                "Short essays on coastal lighthouses.",
                '["Nonfiction"]',
                "2024-05-10",
                "day",
                40.0,
                "recommended",
                0.7,
            ),
            (
                "Lanterns of the North",
                "D. Patel",
                "Historical travelogue.",
                '["History"]',
                "2024-05-10",
                "day",
                45.0,
                "recommended",
                0.7,
            ),
            (
                "Mid Taste Mid Year",
                "Lantern Press",
                "Collected folk tales.",
                '["Folklore"]',
                "2025-01-12",
                "day",
                70.0,
                "recommended",
                0.85,
            ),
        ]

        for idx, (
            title,
            author,
            description,
            genres,
            release_date,
            date_kind,
            score,
            status,
            confidence,
        ) in enumerate(candidates, start=1):
            cid = con.execute(
                """
                INSERT INTO candidates(
                    source_id, normalized_key, title, author, description, genres,
                    release_date, date_kind, score, status
                )
                VALUES(?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    source_id,
                    f"neutral-sort-{idx}",
                    title,
                    author,
                    description,
                    genres,
                    release_date,
                    date_kind,
                    score,
                    status,
                ),
            ).lastrowid
            assert cid is not None
            con.execute(
                """
                INSERT OR REPLACE INTO candidate_quality(candidate_id, quality_status, metadata_confidence)
                VALUES(?, 'accepted', ?)
                """,
                (cid, confidence),
            )
            con.execute(
                "INSERT OR IGNORE INTO candidate_sources(candidate_id, source_id) VALUES(?, ?)",
                (cid, source_id),
            )
        con.commit()
    return int(source_id)


def test_rank_neutral_recommendations_ignores_personal_score() -> None:
    items: list[dict[str, Any]] = [
        {
            "id": 1,
            "title": "High Score Older",
            "author": "A",
            "score": 99.0,
            "release_date": "2022-01-01",
            "date_kind": "day",
            "metadata_confidence": 0.9,
        },
        {
            "id": 2,
            "title": "Low Score Newer",
            "author": "B",
            "score": 15.0,
            "release_date": "2026-06-01",
            "date_kind": "day",
            "metadata_confidence": 0.6,
        },
        {
            "id": 3,
            "title": "Alpha Same Date",
            "author": "C",
            "score": 20.0,
            "release_date": "2025-05-01",
            "date_kind": "day",
            "metadata_confidence": 0.8,
        },
        {
            "id": 4,
            "title": "Beta Same Date Higher Score",
            "author": "D",
            "score": 95.0,
            "release_date": "2025-05-01",
            "date_kind": "day",
            "metadata_confidence": 0.8,
        },
    ]

    ranked = rank_neutral_recommendations(items)
    assert [item["title"] for item in ranked] == [
        "Low Score Newer",
        "Alpha Same Date",
        "Beta Same Date Higher Score",
        "High Score Older",
    ]


def test_rank_neutral_recommendations_orders_literal_query_relevance_without_taste() -> None:
    items: list[dict[str, Any]] = [
        {
            "id": 1,
            "title": "Unrelated Title",
            "author": "Other",
            "description": "Mentions compass in the blurb.",
            "score": 99.0,
            "release_date": "2026-10-01",
            "date_kind": "day",
        },
        {
            "id": 2,
            "title": "Stories",
            "author": "Compass Author",
            "description": "Anthology.",
            "score": 90.0,
            "release_date": "2026-10-01",
            "date_kind": "day",
        },
        {
            "id": 3,
            "title": "The Broken Compass",
            "author": "Someone",
            "description": "Adventure.",
            "score": 40.0,
            "release_date": "2021-01-01",
            "date_kind": "day",
        },
        {
            "id": 4,
            "title": "Compass Rose",
            "author": "Someone Else",
            "description": "Sea voyage.",
            "score": 25.0,
            "release_date": "2020-01-01",
            "date_kind": "day",
        },
        {
            "id": 5,
            "title": "Compass",
            "author": "Third Author",
            "description": "Minimalist novel.",
            "score": 10.0,
            "release_date": "2019-01-01",
            "date_kind": "day",
        },
    ]

    ranked = rank_neutral_recommendations(items, search="compass")
    assert [item["title"] for item in ranked] == [
        "Compass",
        "Compass Rose",
        "The Broken Compass",
        "Stories",
        "Unrelated Title",
    ]


def test_rank_neutral_recommendations_uses_soft_mood_relevance_without_taste_blending() -> None:
    items: list[dict[str, Any]] = [
        {
            "id": 1,
            "title": "High Taste Partial Mood",
            "score": 99.0,
            "moods": ["hopeful"],
            "pace": "fast",
            "release_date": "2026-06-01",
            "date_kind": "day",
        },
        {
            "id": 2,
            "title": "Low Taste Exact Mood And Pace",
            "score": 12.0,
            "moods": ["hopeful", "reflective"],
            "pace": "slow",
            "release_date": "2020-01-01",
            "date_kind": "day",
        },
    ]

    ranked = rank_neutral_recommendations(
        items,
        selected_moods=["hopeful", "reflective"],
        selected_pace="slow",
        mood_strictness="relaxed",
        soft_mood_ranking_active=True,
    )
    assert [item["title"] for item in ranked] == [
        "Low Taste Exact Mood And Pace",
        "High Taste Partial Mood",
    ]


def test_api_recommendations_neutral_sort_skips_personalization_fatigue_and_llm(
    monkeypatch,
) -> None:
    _seed_neutral_sort_candidates()
    calls = {"personalize": 0, "fatigue": 0, "llm_cfg": 0}

    orig_personalize = main.personalize_recommendations
    orig_fatigue = main.apply_impression_fatigue
    orig_llm_cfg = main.effective_llm_rerank_settings

    def spy_personalize(*args, **kwargs):
        calls["personalize"] += 1
        return orig_personalize(*args, **kwargs)

    def spy_fatigue(*args, **kwargs):
        calls["fatigue"] += 1
        return orig_fatigue(*args, **kwargs)

    def spy_llm_cfg(*args, **kwargs):
        calls["llm_cfg"] += 1
        return orig_llm_cfg(*args, **kwargs)

    monkeypatch.setattr(main, "personalize_recommendations", spy_personalize)
    monkeypatch.setattr(main, "apply_impression_fatigue", spy_fatigue)
    monkeypatch.setattr(main, "effective_llm_rerank_settings", spy_llm_cfg)

    with TestClient(main.app) as client:
        headers = authenticated_headers()

        neutral_resp = client.get(
            "/api/recommendations?status=recommended&sort=neutral",
            headers=headers,
        )
        assert neutral_resp.status_code == 200
        neutral_titles = [item["title"] for item in neutral_resp.json()]
        assert neutral_titles[0] == "Low Taste Newer Book"
        assert neutral_titles[-1] == "High Taste Older Book"
        assert calls == {"personalize": 0, "fatigue": 0, "llm_cfg": 0}

        # Literal query relevance still ranks exact title match first under neutral sort
        search_resp = client.get(
            "/api/recommendations?status=recommended&sort=neutral&search=lantern",
            headers=headers,
        )
        assert search_resp.status_code == 200
        search_titles = [item["title"] for item in search_resp.json()]
        assert search_titles == [
            "Lantern",
            "Lanterns of the North",
            "Mid Taste Mid Year",
            "High Taste Older Book",
        ]
        assert calls == {"personalize": 0, "fatigue": 0, "llm_cfg": 0}

        # Default score sort still runs personalization and ranks by personal taste score
        score_resp = client.get(
            "/api/recommendations?status=recommended&sort=score",
            headers=headers,
        )
        assert score_resp.status_code == 200
        score_titles = [item["title"] for item in score_resp.json()]
        assert score_titles[0] == "High Taste Older Book"
        assert calls["personalize"] >= 1


def test_api_recommendations_invalid_sort_lists_neutral() -> None:
    database.initialize(seed_demo=False)
    with TestClient(main.app) as client:
        headers = authenticated_headers()
        resp = client.get(
            "/api/recommendations?status=recommended&sort=invalid_order",
            headers=headers,
        )
        assert resp.status_code == 400
        detail = resp.json()["detail"]
        assert "neutral" in detail
        assert "score" in detail
        assert "release_asc" in detail
        assert "contrast" in detail


def _insert_test_candidate(
    con,
    *,
    source_id: int,
    key: str,
    title: str,
    author: str,
    description: str,
    genres: list[str],
    release_date: str,
    score: float,
    confidence: float = 0.8,
) -> int:
    cid = con.execute(
        """
        INSERT INTO candidates(
            source_id, normalized_key, title, author, description, genres,
            release_date, date_kind, score, status
        )
        VALUES(?,?,?,?,?,?,?,?,?,'recommended')
        """,
        (
            source_id,
            key,
            title,
            author,
            description,
            json.dumps(genres),
            release_date,
            "day",
            score,
        ),
    ).lastrowid
    assert cid is not None
    con.execute(
        """
        INSERT OR REPLACE INTO candidate_quality(candidate_id, quality_status, metadata_confidence)
        VALUES(?, 'accepted', ?)
        """,
        (cid, confidence),
    )
    con.execute(
        "INSERT OR IGNORE INTO candidate_sources(candidate_id, source_id) VALUES(?, ?)",
        (cid, source_id),
    )
    return int(cid)


def _insert_test_embedding(
    con,
    *,
    candidate_id: int,
    vector: list[float],
    backend: str,
    model: str,
) -> None:
    row = dict(con.execute("SELECT * FROM candidates WHERE id=?", (candidate_id,)).fetchone())
    digest = embeddings.content_hash(scoring.document(row))
    arr = np.asarray(vector, dtype=np.float32)
    con.execute(
        """
        INSERT OR REPLACE INTO embeddings(
            entity_type, entity_id, backend, model, vector, dimensions, content_hash
        )
        VALUES('candidate', ?, ?, ?, ?, ?, ?)
        """,
        (candidate_id, backend, model, arr.tobytes(), int(arr.size), digest),
    )


def _set_test_embedding_target(con, *, backend: str, model: str) -> None:
    con.execute(
        "INSERT OR REPLACE INTO settings(key, value) VALUES('embedding_backend', ?)",
        (backend,),
    )
    con.execute(
        "INSERT OR REPLACE INTO settings(key, value) VALUES('embedding_model', ?)",
        (model,),
    )
    con.execute(
        "INSERT OR REPLACE INTO settings(key, value) VALUES('embedding_url', '')",
    )
    con.execute(
        "INSERT OR REPLACE INTO settings(key, value) VALUES('embedding_target_generation', '0')",
    )


def test_api_neutral_local_similarity_bypasses_adjust_for_fit_and_score_ties() -> None:
    database.initialize(seed_demo=False)
    backend = "local"
    model = "hashing-768"
    with database.connect() as con:
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM embeddings")
        _set_test_embedding_target(con, backend=backend, model=model)
        source_id = con.execute(
            "INSERT INTO sources(name,url,enabled,kind,is_default) VALUES(?,?,1,'rss',0)",
            ("Local Similarity Feed", "https://example.com/local-sim.xml"),
        ).lastrowid
        assert source_id is not None

        anchor_id = _insert_test_candidate(
            con,
            source_id=int(source_id),
            key="local-sim-anchor",
            title="Clockwork Observatory",
            author="Anchor Author",
            description="Brass astrolabe chronometer observatory astronomy cartography.",
            genres=["Steampunk"],
            release_date="2024-01-01",
            score=60.0,
        )
        # Stronger lexical match than weaker_high_taste_id, but low personal score so
        # adjust_for_fit boosts weaker_high_taste_id above it under sort=score.
        stronger_low_taste_id = _insert_test_candidate(
            con,
            source_id=int(source_id),
            key="local-sim-strong",
            title="Astrolabe Chronicles",
            author="Author Strong",
            description="Brass astrolabe chronometer observatory astronomy cartography.",
            genres=["Steampunk"],
            release_date="2022-03-01",
            score=20.0,
        )
        weaker_high_taste_id = _insert_test_candidate(
            con,
            source_id=int(source_id),
            key="local-sim-weak",
            title="Brass Skies",
            author="Author Weak",
            description="Brass astrolabe chronometer observatory.",
            genres=["Steampunk"],
            release_date="2022-03-01",
            score=95.0,
        )
        # Two candidates with identical lexical similarity to anchor, differing in
        # release_date and personal score so tie-breaking diverges between neutral and score.
        tie_newer_low_taste_id = _insert_test_candidate(
            con,
            source_id=int(source_id),
            key="local-sim-tie-newer",
            title="Cartography Notes",
            author="Author Tie A",
            description="Cartography atlas.",
            genres=["History"],
            release_date="2026-07-01",
            score=18.0,
        )
        tie_older_high_taste_id = _insert_test_candidate(
            con,
            source_id=int(source_id),
            key="local-sim-tie-older",
            title="Cartography Notes",
            author="Author Tie B",
            description="Cartography atlas.",
            genres=["History"],
            release_date="2021-02-01",
            score=92.0,
        )
        for cid in (
            anchor_id,
            stronger_low_taste_id,
            weaker_high_taste_id,
            tie_newer_low_taste_id,
            tie_older_high_taste_id,
        ):
            _insert_test_embedding(
                con,
                candidate_id=cid,
                vector=[1.0, 0.0, 0.0, 0.0],
                backend=backend,
                model=model,
            )
        con.commit()

    with TestClient(main.app) as client:
        headers = authenticated_headers()
        url_base = f"/api/recommendations?status=recommended&similar_to_candidate={anchor_id}"

        neutral_before = client.get(f"{url_base}&sort=neutral", headers=headers)
        assert neutral_before.status_code == 200
        neutral_ids_before = [item["id"] for item in neutral_before.json()]
        # Pure lexical strength first, then deterministic catalog tie-breaker (newer release first).
        assert neutral_ids_before == [
            stronger_low_taste_id,
            weaker_high_taste_id,
            tie_newer_low_taste_id,
            tie_older_high_taste_id,
        ]

        best_before = client.get(f"{url_base}&sort=score", headers=headers)
        assert best_before.status_code == 200
        best_ids_before = [item["id"] for item in best_before.json()]
        # Best match keeps adjust_for_fit and personal score tie-breaking.
        assert best_ids_before[0] == weaker_high_taste_id
        assert best_ids_before.index(tie_older_high_taste_id) < best_ids_before.index(
            tie_newer_low_taste_id
        )

        # Swap personal scores across both pairs.
        with database.connect() as con:
            con.execute(
                "UPDATE candidates SET score = ? WHERE id = ?",
                (95.0, stronger_low_taste_id),
            )
            con.execute(
                "UPDATE candidates SET score = ? WHERE id = ?",
                (20.0, weaker_high_taste_id),
            )
            con.execute(
                "UPDATE candidates SET score = ? WHERE id = ?",
                (92.0, tie_newer_low_taste_id),
            )
            con.execute(
                "UPDATE candidates SET score = ? WHERE id = ?",
                (18.0, tie_older_high_taste_id),
            )
            con.commit()

        neutral_after = client.get(f"{url_base}&sort=neutral", headers=headers)
        assert neutral_after.status_code == 200
        assert [item["id"] for item in neutral_after.json()] == neutral_ids_before

        best_after = client.get(f"{url_base}&sort=score", headers=headers)
        assert best_after.status_code == 200
        best_ids_after = [item["id"] for item in best_after.json()]
        assert best_ids_after[0] == stronger_low_taste_id
        assert best_ids_after.index(tie_newer_low_taste_id) < best_ids_after.index(
            tie_older_high_taste_id
        )
        assert best_ids_after != best_ids_before


def test_api_neutral_dense_similarity_uses_catalog_tie_breaker_and_ignores_score_swaps() -> None:
    database.initialize(seed_demo=False)
    backend = "fastembed"
    model = "BAAI/bge-small-en-v1.5"
    with database.connect() as con:
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM embeddings")
        _set_test_embedding_target(con, backend=backend, model=model)
        source_id = con.execute(
            "INSERT INTO sources(name,url,enabled,kind,is_default) VALUES(?,?,1,'rss',0)",
            ("Dense Similarity Feed", "https://example.com/dense-sim.xml"),
        ).lastrowid
        assert source_id is not None

        anchor_id = _insert_test_candidate(
            con,
            source_id=int(source_id),
            key="dense-sim-anchor",
            title="Anchor Dense Book",
            author="Anchor Author",
            description="Deep space archaeology.",
            genres=["Science Fiction"],
            release_date="2024-01-01",
            score=60.0,
        )
        tie_newer_low_taste_id = _insert_test_candidate(
            con,
            source_id=int(source_id),
            key="dense-sim-tie-newer",
            title="Orbital Relics",
            author="Author A",
            description="Relics in orbit.",
            genres=["Science Fiction"],
            release_date="2026-09-01",
            score=15.0,
        )
        tie_older_high_taste_id = _insert_test_candidate(
            con,
            source_id=int(source_id),
            key="dense-sim-tie-older",
            title="Ancient Signals",
            author="Author B",
            description="Signals from afar.",
            genres=["Science Fiction"],
            release_date="2020-04-01",
            score=96.0,
        )
        lower_sim_id = _insert_test_candidate(
            con,
            source_id=int(source_id),
            key="dense-sim-lower",
            title="Distant Echoes",
            author="Author C",
            description="Further away.",
            genres=["Science Fiction"],
            release_date="2026-12-01",
            score=99.0,
        )
        _insert_test_embedding(
            con, candidate_id=anchor_id, vector=[1.0, 0.0, 0.0, 0.0], backend=backend, model=model
        )
        _insert_test_embedding(
            con,
            candidate_id=tie_newer_low_taste_id,
            vector=[1.0, 0.0, 0.0, 0.0],
            backend=backend,
            model=model,
        )
        _insert_test_embedding(
            con,
            candidate_id=tie_older_high_taste_id,
            vector=[1.0, 0.0, 0.0, 0.0],
            backend=backend,
            model=model,
        )
        _insert_test_embedding(
            con,
            candidate_id=lower_sim_id,
            vector=[0.6, 0.8, 0.0, 0.0],
            backend=backend,
            model=model,
        )
        con.commit()

    with TestClient(main.app) as client:
        headers = authenticated_headers()
        url_base = f"/api/recommendations?status=recommended&similar_to_candidate={anchor_id}"

        neutral_before = client.get(f"{url_base}&sort=neutral", headers=headers)
        assert neutral_before.status_code == 200
        neutral_ids_before = [item["id"] for item in neutral_before.json()]
        assert neutral_ids_before == [
            tie_newer_low_taste_id,
            tie_older_high_taste_id,
            lower_sim_id,
        ]

        best_before = client.get(f"{url_base}&sort=score", headers=headers)
        assert best_before.status_code == 200
        best_ids_before = [item["id"] for item in best_before.json()]
        assert best_ids_before == [
            tie_older_high_taste_id,
            tie_newer_low_taste_id,
            lower_sim_id,
        ]

        # Swap personal scores on the tied dense-similarity hits.
        with database.connect() as con:
            con.execute(
                "UPDATE candidates SET score = ? WHERE id = ?",
                (96.0, tie_newer_low_taste_id),
            )
            con.execute(
                "UPDATE candidates SET score = ? WHERE id = ?",
                (15.0, tie_older_high_taste_id),
            )
            con.commit()

        neutral_after = client.get(f"{url_base}&sort=neutral", headers=headers)
        assert neutral_after.status_code == 200
        assert [item["id"] for item in neutral_after.json()] == neutral_ids_before

        best_after = client.get(f"{url_base}&sort=score", headers=headers)
        assert best_after.status_code == 200
        assert [item["id"] for item in best_after.json()] == [
            tie_newer_low_taste_id,
            tie_older_high_taste_id,
            lower_sim_id,
        ]


def test_api_neutral_semantic_search_uses_catalog_tie_breaker_and_ignores_score_swaps(
    monkeypatch,
) -> None:
    embeddings.clear_semantic_query_vector_cache()
    database.initialize(seed_demo=False)
    backend = "fastembed"
    model = "BAAI/bge-small-en-v1.5"

    class _StubSemanticEmbedder(embeddings.Embedder):
        name = backend

        async def embed(self, texts: list[str]) -> list[list[float]]:
            return [[1.0, 0.0, 0.0, 0.0] for _ in texts]

    monkeypatch.setattr(main, "get_embedder", lambda *args, **kwargs: _StubSemanticEmbedder())

    with database.connect() as con:
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM embeddings")
        _set_test_embedding_target(con, backend=backend, model=model)
        source_id = con.execute(
            "INSERT INTO sources(name,url,enabled,kind,is_default) VALUES(?,?,1,'rss',0)",
            ("Semantic Feed", "https://example.com/semantic.xml"),
        ).lastrowid
        assert source_id is not None

        sem_tie_newer_low_taste_id = _insert_test_candidate(
            con,
            source_id=int(source_id),
            key="sem-tie-newer",
            title="Sea Chart",
            author="Author A",
            description="Ocean expedition.",
            genres=["Adventure"],
            release_date="2026-08-01",
            score=14.0,
        )
        sem_tie_older_high_taste_id = _insert_test_candidate(
            con,
            source_id=int(source_id),
            key="sem-tie-older",
            title="Harbor Log",
            author="Author B",
            description="Ocean expedition.",
            genres=["Adventure"],
            release_date="2021-05-01",
            score=97.0,
        )
        sem_lower_id = _insert_test_candidate(
            con,
            source_id=int(source_id),
            key="sem-lower",
            title="Coastal Wind",
            author="Author C",
            description="Gentle breeze.",
            genres=["Adventure"],
            release_date="2026-11-01",
            score=99.0,
        )
        # Unindexed literal fallback hits ("pending" in semantic search)
        pending_newer_low_taste_id = _insert_test_candidate(
            con,
            source_id=int(source_id),
            key="sem-pending-newer",
            title="Voyage East",
            author="Author D",
            description="Unindexed voyage tale.",
            genres=["Adventure"],
            release_date="2026-06-01",
            score=11.0,
        )
        pending_older_high_taste_id = _insert_test_candidate(
            con,
            source_id=int(source_id),
            key="sem-pending-older",
            title="Voyage West",
            author="Author E",
            description="Unindexed voyage tale.",
            genres=["Adventure"],
            release_date="2020-01-01",
            score=93.0,
        )

        _insert_test_embedding(
            con,
            candidate_id=sem_tie_newer_low_taste_id,
            vector=[1.0, 0.0, 0.0, 0.0],
            backend=backend,
            model=model,
        )
        _insert_test_embedding(
            con,
            candidate_id=sem_tie_older_high_taste_id,
            vector=[1.0, 0.0, 0.0, 0.0],
            backend=backend,
            model=model,
        )
        _insert_test_embedding(
            con,
            candidate_id=sem_lower_id,
            vector=[0.7, 0.7141428, 0.0, 0.0],
            backend=backend,
            model=model,
        )
        con.commit()

    try:
        with TestClient(main.app) as client:
            headers = authenticated_headers()
            url_base = (
                "/api/recommendations?status=recommended&search=voyage&search_mode=semantic"
            )

            neutral_before = client.get(f"{url_base}&sort=neutral", headers=headers)
            assert neutral_before.status_code == 200
            neutral_ids_before = [item["id"] for item in neutral_before.json()]
            assert neutral_ids_before == [
                sem_tie_newer_low_taste_id,
                sem_tie_older_high_taste_id,
                sem_lower_id,
                pending_newer_low_taste_id,
                pending_older_high_taste_id,
            ]

            best_before = client.get(f"{url_base}&sort=score", headers=headers)
            assert best_before.status_code == 200
            best_ids_before = [item["id"] for item in best_before.json()]
            assert best_ids_before == [
                sem_tie_older_high_taste_id,
                sem_tie_newer_low_taste_id,
                sem_lower_id,
                pending_older_high_taste_id,
                pending_newer_low_taste_id,
            ]

            # Swap personal scores on both tied semantic hits and pending literal hits.
            with database.connect() as con:
                con.execute(
                    "UPDATE candidates SET score = ? WHERE id = ?",
                    (97.0, sem_tie_newer_low_taste_id),
                )
                con.execute(
                    "UPDATE candidates SET score = ? WHERE id = ?",
                    (14.0, sem_tie_older_high_taste_id),
                )
                con.execute(
                    "UPDATE candidates SET score = ? WHERE id = ?",
                    (93.0, pending_newer_low_taste_id),
                )
                con.execute(
                    "UPDATE candidates SET score = ? WHERE id = ?",
                    (11.0, pending_older_high_taste_id),
                )
                con.commit()

            neutral_after = client.get(f"{url_base}&sort=neutral", headers=headers)
            assert neutral_after.status_code == 200
            assert [item["id"] for item in neutral_after.json()] == neutral_ids_before

            best_after = client.get(f"{url_base}&sort=score", headers=headers)
            assert best_after.status_code == 200
            assert [item["id"] for item in best_after.json()] == [
                sem_tie_newer_low_taste_id,
                sem_tie_older_high_taste_id,
                sem_lower_id,
                pending_newer_low_taste_id,
                pending_older_high_taste_id,
            ]
    finally:
        embeddings.clear_semantic_query_vector_cache()
