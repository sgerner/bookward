"""Unit and API tests for Discover outside-your-comfort-zone contrast sorting."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from afterword_engine import database, main
from afterword_engine.contrast import rank_contrast_recommendations
from afterword_engine.ranking import format_negative_read_explanation
from auth_helpers import authenticated_headers


def _make_read(
    *,
    read_id: int = 1,
    title: str = "Comfort Read",
    author: str = "Comfort Author",
    rating: float | None = 5.0,
    genres: list[str] | None = None,
    release_date: str = "2023-05-01",
    moods: list[str] | None = None,
    pace: str | None = "fast",
    original_language: str | None = "English",
    country: str | None = "United States",
    exclude_from_recommendations: int = 0,
) -> dict:
    return {
        "id": read_id,
        "title": title,
        "author": author,
        "rating": rating,
        "rm_genres": json.dumps(genres if genres is not None else ["Science Fiction"]),
        "rm_release_date": release_date,
        "moods": json.dumps(moods if moods is not None else ["adventurous", "tense"]),
        "pace": pace,
        "original_language": original_language,
        "country": country,
        "exclude_from_recommendations": exclude_from_recommendations,
    }


def _make_candidate(
    *,
    cid: int,
    title: str,
    author: str = "Author",
    score: float = 72.0,
    genres: list[str] | None = None,
    published_on: str = "2023-01-01",
    moods: list[str] | None = None,
    pace: str | None = "fast",
    original_language: str | None = "English",
    country: str | None = "United States",
    source_id: int = 1,
    series_name: str | None = None,
    explanation: list[str] | None = None,
    metadata_confidence: float | None = 0.9,
) -> dict:
    return {
        "id": cid,
        "title": title,
        "author": author,
        "score": score,
        "status": "recommended",
        "genres": genres if genres is not None else ["Science Fiction"],
        "published_on": published_on,
        "moods": moods if moods is not None else ["adventurous"],
        "pace": pace,
        "original_language": original_language,
        "country": country,
        "source_id": source_id,
        "series_name": series_name,
        "explanation": list(explanation) if explanation is not None else [],
        "metadata_confidence": metadata_confidence,
    }


def test_contrast_outranks_comfort_zone_across_facets() -> None:
    reads = [
        _make_read(read_id=1, title="Space Opera 1", author="US SciFi A"),
        _make_read(read_id=2, title="Space Opera 2", author="US SciFi B"),
        _make_read(read_id=3, title="Space Opera 3", author="US SciFi C"),
    ]
    comfort = _make_candidate(
        cid=1,
        title="Yet Another US Space Opera",
        author="US SciFi A",
        score=88.0,
        genres=["Science Fiction"],
        published_on="2024-03-01",
        moods=["adventurous", "tense"],
        pace="fast",
        original_language="English",
        country="United States",
    )
    stretch = _make_candidate(
        cid=2,
        title="The Woman in the Dunes",
        author="Kobo Abe",
        score=70.0,
        genres=["Historical Fiction", "Literary Fiction"],
        published_on="1962-01-01",
        moods=["reflective", "mysterious"],
        pace="slow",
        original_language="Japanese",
        country="Japan",
    )

    ranked = rank_contrast_recommendations([comfort, stretch], reads)
    assert [item["id"] for item in ranked] == [2, 1]
    assert 1 <= len(ranked[0]["explanation"]) <= 3
    joined = " | ".join(ranked[0]["explanation"])
    assert any(
        token in joined
        for token in (
            "Unexplored genre:",
            "New region for you: Asia",
            "Earlier era: 1960s",
            "Different mood:",
            "Different pace: Slow",
        )
    )


def test_contrast_enforces_quality_and_non_disliked_floor() -> None:
    reads = [
        _make_read(read_id=1, title="Comfort 1", author="Fav Author", rating=5.0),
        _make_read(
            read_id=2,
            title="Hated Book",
            author="Disliked Author",
            rating=1.0,
            genres=["Science Fiction"],
        ),
    ]
    good_stretch = _make_candidate(
        cid=10,
        title="Strong Unfamiliar Book",
        author="Fresh Author",
        score=68.0,
        genres=["Historical Fiction"],
        published_on="1975-01-01",
        moods=["reflective"],
        pace="slow",
        original_language="Italian",
        country="Italy",
    )
    low_score_novel = _make_candidate(
        cid=11,
        title="Low Score Novel Book",
        author="Unknown Author",
        score=28.0,
        genres=["Poetry"],
        published_on="1950-01-01",
        moods=["sad"],
        pace="slow",
        original_language="Japanese",
        country="Japan",
    )
    disliked_author_novel = _make_candidate(
        cid=12,
        title="Disliked Author Pivot",
        author="Disliked Author",
        score=75.0,
        genres=["Poetry"],
        published_on="1955-01-01",
        moods=["sad"],
        pace="slow",
        original_language="Japanese",
        country="Japan",
    )
    negative_explanation_novel = _make_candidate(
        cid=13,
        title="Matches Disliked Read",
        author="Another Author",
        score=72.0,
        genres=["Poetry"],
        published_on="1955-01-01",
        moods=["sad"],
        pace="slow",
        original_language="Japanese",
        country="Japan",
        explanation=[format_negative_read_explanation(1.0, "Hated Book")],
    )

    ranked = rank_contrast_recommendations(
        [low_score_novel, disliked_author_novel, negative_explanation_novel, good_stretch],
        reads,
    )
    assert ranked[0]["id"] == 10


def test_contrast_preserves_anti_redundancy_diversity_on_top_slate() -> None:
    reads = [_make_read(read_id=1)]
    candidates = [
        _make_candidate(
            cid=idx,
            title=f"Same Author Book {idx}",
            author="Repeated Novel Author",
            score=78.0 - idx,
            genres=["Historical Fiction"],
            published_on="1965-01-01",
            moods=["reflective"],
            pace="slow",
            original_language="Japanese",
            country="Japan",
            source_id=1,
            series_name="Long Saga" if idx <= 2 else None,
        )
        for idx in range(1, 5)
    ]
    candidates.append(
        _make_candidate(
            cid=99,
            title="Distinct Author & Source",
            author="Second Novel Author",
            score=70.0,
            genres=["Literary Fiction"],
            published_on="1972-01-01",
            moods=["reflective"],
            pace="slow",
            original_language="Italian",
            country="Italy",
            source_id=2,
        )
    )

    ranked = rank_contrast_recommendations(candidates, reads)
    top_two_ids = [item["id"] for item in ranked[:2]]
    # Series repeat at index 1 should be displaced by a non-series / distinct item.
    assert 2 not in top_two_ids
    # Distinct author/source should appear in the top 3 rather than being crowded out.
    assert 99 in [item["id"] for item in ranked[:3]]


def test_contrast_sparse_history_and_missing_metadata_degrade_cleanly() -> None:
    candidates = [
        {
            "id": 101,
            "title": "Common Genre Book A",
            "author": "Author A",
            "score": 65.0,
            "status": "recommended",
            "genres": ["Fantasy"],
            "published_on": "2024-01-01",
            "explanation": [],
        },
        {
            "id": 102,
            "title": "Common Genre Book B",
            "author": "Author B",
            "score": 65.0,
            "status": "recommended",
            "genres": ["Fantasy"],
            "published_on": "2024-01-01",
            "explanation": [],
        },
        {
            "id": 103,
            "title": "Rare Historical Novel",
            "author": "Author C",
            "score": 65.0,
            "status": "recommended",
            "genres": ["Historical Fiction"],
            "published_on": "1968-01-01",
            "explanation": [],
        },
        {
            "id": 104,
            "title": "Sparse Metadata Book",
            "author": "Author D",
            "score": 65.0,
            "status": "recommended",
            "genres": [],
            "published_on": None,
            "explanation": [],
        },
    ]

    ranked = rank_contrast_recommendations(candidates, [])
    assert len(ranked) == 4
    assert ranked[0]["id"] == 103
    for item in ranked:
        assert isinstance(item["explanation"], list)
        assert len(item["explanation"]) >= 1
        assert all(isinstance(line, str) and line.strip() for line in item["explanation"])


def _seed_contrast_api_db() -> dict[str, int]:
    database.initialize(seed_demo=False)
    with database.connect() as con:
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM reads")
        source_id = con.execute(
            "INSERT INTO sources(name,url,enabled,kind,is_default) VALUES(?,?,1,'rss',0)",
            ("Catalog Feed", "https://example.com/catalog.xml"),
        ).lastrowid
        assert source_id is not None

        # Seed comfort-zone read history: contemporary English US Science Fiction
        read_ids: list[int] = []
        for idx in range(3):
            rid = con.execute(
                """
                INSERT INTO reads(
                    title, author, rating, read_at, source,
                    moods, pace, original_language, country
                ) VALUES (?, ?, 5.0, '2025-01-01', 'manual', ?, 'fast', 'English', 'United States')
                """,
                (f"Comfort Sci-Fi {idx}", f"SciFi Author {idx}", json.dumps(["adventurous"])),
            ).lastrowid
            assert rid is not None
            read_ids.append(int(rid))
            con.execute(
                """
                INSERT INTO read_metadata(
                    read_id, verified_work_id, identity_hash, genres, release_date
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    rid,
                    f"ol:work-{rid}",
                    f"hash-{rid}",
                    json.dumps(["Science Fiction"]),
                    "2023-06-01",
                ),
            )

        counter = 0

        def insert_candidate(
            title: str,
            author: str,
            score: float,
            genres: list[str],
            release_date: str,
            moods: list[str],
            pace: str | None,
            original_language: str | None,
            country: str | None,
            page_count: int = 260,
            description: str = "A well-reviewed novel.",
            content_warnings: str | None = None,
        ) -> int:
            nonlocal counter
            counter += 1
            cid = con.execute(
                """
                INSERT INTO candidates(
                    source_id, normalized_key, title, author, description, genres, release_date, date_kind,
                    score, status, explanation, moods, pace, original_language, country,
                    page_count, content_warnings
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'day', ?, 'recommended', '[]', ?, ?, ?, ?, ?, ?)
                """,
                (
                    source_id,
                    f"contrast-cand-{counter}",
                    title,
                    author,
                    description,
                    json.dumps(genres),
                    release_date,
                    score,
                    json.dumps(moods),
                    pace,
                    original_language,
                    country,
                    page_count,
                    content_warnings,
                ),
            ).lastrowid
            assert cid is not None
            con.execute(
                "INSERT OR REPLACE INTO candidate_quality(candidate_id, quality_status, metadata_confidence) VALUES (?, 'accepted', 0.9)",
                (cid,),
            )
            con.execute(
                "INSERT OR IGNORE INTO candidate_sources(candidate_id, source_id) VALUES (?, ?)",
                (cid, source_id),
            )
            return int(cid)

        comfort_id = insert_candidate(
            "Comfort Zone Sequel",
            "SciFi Author 0",
            92.0,
            ["Science Fiction"],
            "2024-04-01",
            ["adventurous"],
            "fast",
            "English",
            "United States",
            page_count=420,
        )
        stretch_id = insert_candidate(
            "The Woman in the Dunes",
            "Kobo Abe",
            74.0,
            ["Literary Fiction"],
            "1962-06-01",
            ["reflective", "mysterious"],
            "slow",
            "Japanese",
            "Japan",
            page_count=241,
        )
        flagged_stretch_id = insert_candidate(
            "Pachinko",
            "Min Jin Lee",
            72.0,
            ["Historical Fiction"],
            "2017-02-07",
            ["emotional"],
            "slow",
            "English",
            "South Korea",
            page_count=490,
            description="A sweeping saga touching on war and displacement.",
            content_warnings="war",
        )
        muted_author_id = insert_candidate(
            "Muted Author Stretch",
            "Muted Writer",
            85.0,
            ["Poetry"],
            "1955-01-01",
            ["sad"],
            "slow",
            "French",
            "France",
            page_count=180,
        )
        muted_genre_id = insert_candidate(
            "Muted Genre Stretch",
            "Other Writer",
            84.0,
            ["Horror"],
            "1958-01-01",
            ["dark"],
            "slow",
            "German",
            "Germany",
            page_count=210,
        )
        hidden_cw_id = insert_candidate(
            "Hidden Warning Stretch",
            "Warning Writer",
            83.0,
            ["Historical Fiction"],
            "1952-01-01",
            ["dark"],
            "slow",
            "Russian",
            "Russia",
            page_count=220,
            description="Contains graphic gore throughout.",
            content_warnings="gore",
        )

        # Configure muted author, muted genre, and content warnings
        database.mute_author("Muted Writer", connection=con)
        database.mute_genre("Horror", connection=con)
        database.add_content_warning_term("gore", connection=con)
        database.set_content_warning_mode("hide", connection=con)
        con.commit()

        return {
            "read_id": read_ids[0],
            "comfort_id": comfort_id,
            "stretch_id": stretch_id,
            "flagged_stretch_id": flagged_stretch_id,
            "muted_author_id": muted_author_id,
            "muted_genre_id": muted_genre_id,
            "hidden_cw_id": hidden_cw_id,
        }


def test_api_contrast_sort_guards_pagination_and_400_validation() -> None:
    ids = _seed_contrast_api_db()
    headers = authenticated_headers()
    client = TestClient(main.app)

    # 1. Contrast sort returns HTTP 200, surfaces stretch books ahead of comfort zone,
    #    and excludes muted author, muted genre, and hidden content warnings.
    resp = client.get("/api/recommendations?status=recommended&sort=contrast", headers=headers)
    assert resp.status_code == 200
    items = resp.json()
    returned_ids = [item["id"] for item in items]
    assert ids["muted_author_id"] not in returned_ids
    assert ids["muted_genre_id"] not in returned_ids
    assert ids["hidden_cw_id"] not in returned_ids
    assert returned_ids[0] == ids["stretch_id"]
    assert returned_ids.index(ids["stretch_id"]) < returned_ids.index(ids["comfort_id"])
    for item in items:
        assert item.get("explanation"), f"Missing contrast explanation on {item['title']}"

    # 2. Deterministic pagination (limit & offset)
    page1 = client.get(
        "/api/recommendations?status=recommended&sort=contrast&limit=1&offset=0",
        headers=headers,
    )
    page2 = client.get(
        "/api/recommendations?status=recommended&sort=contrast&limit=1&offset=1",
        headers=headers,
    )
    assert page1.status_code == 200
    assert page2.status_code == 200
    assert [page1.json()[0]["id"], page2.json()[0]["id"]] == returned_ids[:2]

    # 3. Combines with manual Discover filters (e.g. length=short < 300 pages)
    short_resp = client.get(
        "/api/recommendations?status=recommended&sort=contrast&length=short",
        headers=headers,
    )
    assert short_resp.status_code == 200
    assert [item["id"] for item in short_resp.json()] == [ids["stretch_id"]]

    # 4. Flagged content warning mode keeps the book with its content_warnings intact
    with database.connect() as con:
        database.add_content_warning_term("war", connection=con)
        database.set_content_warning_mode("flag", connection=con)
        con.commit()
    flag_resp = client.get(
        "/api/recommendations?status=recommended&sort=contrast",
        headers=headers,
    )
    assert flag_resp.status_code == 200
    flagged_items = [
        item for item in flag_resp.json() if item["id"] == ids["flagged_stretch_id"]
    ]
    assert len(flagged_items) == 1
    assert flagged_items[0].get("content_warnings") == "war"

    # 5. Default sort=score remains unchanged (comfort book stays ranked #1 by score)
    score_resp = client.get(
        "/api/recommendations?status=recommended&sort=score",
        headers=headers,
    )
    assert score_resp.status_code == 200
    assert score_resp.json()[0]["id"] == ids["comfort_id"]

    # 6. Rejects sort=contrast combined with similarity anchors with HTTP 400
    for param in (
        f"similar_to_read={ids['read_id']}",
        f"similar_to_candidate={ids['comfort_id']}",
        "similar_to_list=1",
    ):
        bad = client.get(
            f"/api/recommendations?status=recommended&sort=contrast&{param}",
            headers=headers,
        )
        assert bad.status_code == 400, f"Expected 400 for {param}, got {bad.status_code}"
        assert "contrast" in bad.json()["detail"].lower()


def test_filter_preset_accepts_contrast_for_discover_and_rejects_for_shortlist() -> None:
    discover_preset = database.validate_saved_filter_preset(
        {
            "id": "stretch-reads",
            "name": "Stretch reads",
            "view": "discover",
            "filters": {"sort": "contrast", "length": "short"},
        },
        index=0,
    )
    assert discover_preset["filters"]["sort"] == "contrast"

    try:
        database.validate_saved_filter_preset(
            {
                "id": "bad-shortlist",
                "name": "Bad shortlist",
                "view": "saved",
                "filters": {"sort": "contrast"},
            },
            index=0,
        )
    except ValueError as exc:
        assert "shortlist" in str(exc).lower()
    else:
        raise AssertionError("Expected ValueError for Shortlist preset with sort=contrast")
