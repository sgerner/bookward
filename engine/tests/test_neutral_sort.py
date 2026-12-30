"""Unit and API tests for Discover neutral (taste-free) sorting."""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from afterword_engine import database, main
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
