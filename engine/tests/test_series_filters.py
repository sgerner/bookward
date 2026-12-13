import hashlib
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from auth_helpers import authenticated_headers
from afterword_engine import profiles
from afterword_engine.config import settings
from afterword_engine.database import initialize, normalize_key, transaction
from afterword_engine.main import app


@pytest.fixture()
def database(tmp_path: Path):
    settings.db = str(tmp_path / "test_series_filters.db")
    initialize()
    profiles.initialize_auth()
    return settings.db


def _seed_candidate(
    con,
    *,
    title: str,
    author: str,
    score: float,
    genres: list[str],
    status: str = "recommended",
    source_id: int = 1,
) -> int:
    key = normalize_key(title, author)
    work_num = int.from_bytes(hashlib.sha256(key.encode("utf-8")).digest()[:6], "big") + 100000
    cursor = con.execute(
        """
        INSERT INTO candidates (
            source_id, normalized_key, title, author, description, cover_url,
            release_date, date_kind, genres, source_url, score, explanation, status
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            source_id,
            key,
            title,
            author,
            "A speculative novel.",
            "https://covers.openlibrary.org/b/id/8228691-L.jpg",
            "2026-10-01",
            "day",
            json.dumps(genres),
            f"https://openlibrary.org/works/OL{work_num}W",
            score,
            json.dumps(["Strong thematic alignment"]),
            status,
        ),
    )
    candidate_id = int(cursor.lastrowid)
    con.execute(
        """
        INSERT OR REPLACE INTO candidate_quality (
            candidate_id, quality_status, quality_score, metadata_confidence, audited_at
        ) VALUES (?, 'accepted', 0.95, 0.9, CURRENT_TIMESTAMP)
        """,
        (candidate_id,),
    )
    return candidate_id


def test_recommendations_series_mode_filters_and_hydrates_structured_fields(database):
    with transaction() as con:
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM candidate_quality")
        con.execute("DELETE FROM reads")
        con.execute(
            "INSERT INTO reads(title, author, rating, source) VALUES (?, ?, 5, 'goodreads_csv')",
            ("Dune", "Frank Herbert"),
        )
        con.execute(
            "INSERT INTO reads(title, author, rating, source) VALUES (?, ?, 5, 'goodreads_csv')",
            ("All Systems Red (The Murderbot Diaries, #1)", "Martha Wells"),
        )

        # Already-read book should stay excluded even under started_series.
        _seed_candidate(
            con,
            title="All Systems Red (The Murderbot Diaries, #1)",
            author="Martha Wells",
            score=99.0,
            genres=["Science Fiction"],
        )
        # Started-series continuations.
        _seed_candidate(
            con,
            title="Dune Messiah (Dune, #2)",
            author="Frank Herbert",
            score=96.0,
            genres=["Science Fiction"],
        )
        _seed_candidate(
            con,
            title="Artificial Condition (The Murderbot Diaries, #2)",
            author="Martha Wells",
            score=94.0,
            genres=["Science Fiction"],
        )
        # Single-word series false positive (different author).
        _seed_candidate(
            con,
            title="Desert Mirage (Dune, #2)",
            author="Unrelated Author",
            score=92.0,
            genres=["Fantasy"],
        )
        # Unstarted series.
        _seed_candidate(
            con,
            title="Caliban's War (The Expanse, #2)",
            author="James S. A. Corey",
            score=90.0,
            genres=["Science Fiction"],
        )
        # Standalone novel.
        _seed_candidate(
            con,
            title="Piranesi",
            author="Susanna Clarke",
            score=88.0,
            genres=["Fantasy"],
        )
        # Saved (Shortlist) items for status=saved filtering.
        _seed_candidate(
            con,
            title="Children of Dune (Dune, #3)",
            author="Frank Herbert",
            score=87.0,
            genres=["Science Fiction"],
            status="saved",
        )
        _seed_candidate(
            con,
            title="Station Eleven",
            author="Emily St. John Mandel",
            score=86.0,
            genres=["Literary Fiction"],
            status="saved",
        )

    with TestClient(app, headers=authenticated_headers()) as client:
        started_resp = client.get(
            "/api/recommendations",
            params={"status": "recommended", "series_mode": "started_series", "limit": 24},
        )
        assert started_resp.status_code == 200
        started_items = started_resp.json()
        assert [item["title"] for item in started_items] == [
            "Dune Messiah (Dune, #2)",
            "Artificial Condition (The Murderbot Diaries, #2)",
        ]
        dune_item, murderbot_item = started_items
        assert dune_item["series_label"] == "Dune #2"
        assert dune_item["series_name"] == "Dune"
        assert dune_item["series_volume"] == "2"
        assert dune_item["is_standalone"] is False
        assert dune_item["series_continuation"] is True
        assert dune_item["series_context"] == "Continues Dune"

        assert murderbot_item["series_name"] == "The Murderbot Diaries"
        assert murderbot_item["series_volume"] == "2"
        assert murderbot_item["series_continuation"] is True
        assert murderbot_item["series_context"] == "Continues The Murderbot Diaries (read #1)"

        standalone_resp = client.get(
            "/api/recommendations",
            params={"status": "recommended", "series_mode": "standalone", "limit": 24},
        )
        assert standalone_resp.status_code == 200
        standalone_items = standalone_resp.json()
        assert [item["title"] for item in standalone_items] == ["Piranesi"]
        assert standalone_items[0]["is_standalone"] is True
        assert standalone_items[0]["series_label"] is None
        assert standalone_items[0]["series_name"] is None
        assert standalone_items[0]["series_volume"] is None
        assert standalone_items[0]["series_continuation"] is False
        assert standalone_items[0]["series_context"] is None

        all_resp = client.get(
            "/api/recommendations",
            params={"status": "recommended", "series_mode": "all", "limit": 24},
        )
        assert all_resp.status_code == 200
        all_titles = {item["title"] for item in all_resp.json()}
        assert all_titles == {
            "Dune Messiah (Dune, #2)",
            "Artificial Condition (The Murderbot Diaries, #2)",
            "Desert Mirage (Dune, #2)",
            "Caliban's War (The Expanse, #2)",
            "Piranesi",
        }

        # Shortlist (status=saved) supports both series_mode filters and hydrates continuity metadata.
        saved_started = client.get(
            "/api/recommendations",
            params={"status": "saved", "series_mode": "started_series", "limit": 24},
        )
        assert saved_started.status_code == 200
        saved_started_items = saved_started.json()
        assert [item["title"] for item in saved_started_items] == ["Children of Dune (Dune, #3)"]
        assert saved_started_items[0]["series_continuation"] is True
        assert saved_started_items[0]["series_context"] == "Continues Dune"

        saved_standalone = client.get(
            "/api/recommendations",
            params={"status": "saved", "series_mode": "standalone", "limit": 24},
        )
        assert saved_standalone.status_code == 200
        assert [item["title"] for item in saved_standalone.json()] == ["Station Eleven"]

        invalid_resp = client.get(
            "/api/recommendations",
            params={"status": "recommended", "series_mode": "invalid"},
        )
        assert invalid_resp.status_code == 422
