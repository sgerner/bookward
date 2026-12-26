from __future__ import annotations

import csv
import io
import json
import sqlite3
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from auth_helpers import authenticated_headers

from afterword_engine import profiles
from afterword_engine.config import settings
from afterword_engine.database import (
    MOOD_PACE_MIGRATION_VERSION,
    connect,
    initialize,
    transaction,
)
from afterword_engine.ingestion import import_csv, preview_csv
from afterword_engine.library_export import LIBRARY_CSV_HEADERS
from afterword_engine.main import app
from afterword_engine.mood_pace import (
    DEFAULT_MOOD_STRICTNESS,
    VALID_MOODS,
    VALID_MOOD_STRICTNESS,
    VALID_PACES,
    merge_moods,
    normalize_moods,
    normalize_pace,
    parse_csv_moods,
    parse_csv_pace,
    parse_stored_moods,
    rank_items_by_mood_pace_length,
    score_mood_pace_length,
    serialize_moods_for_storage,
    validate_mood_strictness_input,
    validate_moods_input,
    validate_pace_input,
)


@pytest.fixture()
def database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "mood-pace.db"))
    monkeypatch.setattr(settings, "backup_dir", str(tmp_path / "backups"))
    initialize(seed_demo=False)
    profiles.initialize_auth()
    return settings.db


def test_mood_pace_normalization_and_strict_validation() -> None:
    assert len(VALID_MOODS) == 14
    assert VALID_PACES == ("slow", "medium", "fast")

    # Lenient normalization
    assert normalize_pace("  FAST ") == "fast"
    assert normalize_pace("medium-paced") == "medium"
    assert normalize_pace("warp-speed") is None
    assert normalize_pace("") is None
    assert normalize_pace(None) is None

    assert parse_csv_moods({"Moods": "Tense, dark; Mysterious, UNKNOWN, dark"}) == [
        "dark",
        "mysterious",
        "tense",
    ]
    assert parse_csv_pace({"Pace": "Slow"}) == "slow"
    assert normalize_moods(["Reflective", "adventurous", "reflective", "bogus"]) == [
        "adventurous",
        "reflective",
    ]
    assert normalize_moods(None) == []
    assert normalize_moods("") == []

    # Storage helpers
    assert serialize_moods_for_storage(["tense", "dark"]) == '["dark", "tense"]'
    assert serialize_moods_for_storage([]) is None
    assert parse_stored_moods('["tense", "dark", "invalid"]') == ["dark", "tense"]
    assert parse_stored_moods(None) == []

    # Merge helper preserves deterministic canonical ordering
    assert merge_moods(["tense", "dark"], ["adventurous", "dark"]) == [
        "adventurous",
        "dark",
        "tense",
    ]

    # Strict API validators
    assert validate_pace_input("Slow") == "slow"
    assert validate_pace_input("") is None
    assert validate_pace_input(None) is None
    with pytest.raises(ValueError):
        validate_pace_input("ludicrous")

    assert validate_moods_input(["Tense", "dark", "tense"]) == ["dark", "tense"]
    assert validate_moods_input([]) == []
    assert validate_moods_input(None) == []
    with pytest.raises(ValueError):
        validate_moods_input(["dark", "not-a-mood"])
    with pytest.raises(ValueError):
        validate_moods_input(["dark", 123])


def test_migration_68_upgrades_v67_database_idempotently(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "upgrade-v67.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    monkeypatch.setattr(settings, "backup_dir", str(tmp_path / "backups"))

    initialize(seed_demo=False)

    # Simulate a pre-68 database by recreating reads & candidates without moods/pace
    # and setting schema_migrations back to 67.
    with sqlite3.connect(db_path) as raw:
        read_cols = {
            row[1] for row in raw.execute("PRAGMA table_info(reads)").fetchall()
        }
        cand_cols = {
            row[1] for row in raw.execute("PRAGMA table_info(candidates)").fetchall()
        }
        assert {"moods", "pace"}.issubset(read_cols)
        assert {"moods", "pace"}.issubset(cand_cols)

        raw.execute("ALTER TABLE reads DROP COLUMN moods")
        raw.execute("ALTER TABLE reads DROP COLUMN pace")
        raw.execute("ALTER TABLE candidates DROP COLUMN moods")
        raw.execute("ALTER TABLE candidates DROP COLUMN pace")
        raw.execute(
            "DELETE FROM schema_migrations WHERE version >= ?",
            (MOOD_PACE_MIGRATION_VERSION,),
        )
        raw.execute(
            "INSERT INTO reads (title, author, rating, source) VALUES (?, ?, ?, ?)",
            ("Legacy Read", "Old Author", 4.5, "manual"),
        )
        raw.commit()

    # Re-run initialize: migration 68 must add the columns cleanly and preserve rows
    initialize(seed_demo=False)
    # Re-run again to verify idempotence
    initialize(seed_demo=False)

    with connect() as con:
        read_cols = {
            row["name"] for row in con.execute("PRAGMA table_info(reads)").fetchall()
        }
        cand_cols = {
            row["name"]
            for row in con.execute("PRAGMA table_info(candidates)").fetchall()
        }
        assert {"moods", "pace"}.issubset(read_cols)
        assert {"moods", "pace"}.issubset(cand_cols)
        row = con.execute(
            "SELECT title, moods, pace FROM reads WHERE title = 'Legacy Read'"
        ).fetchone()
        assert row is not None
        assert row["moods"] is None
        assert row["pace"] is None


def test_storygraph_csv_import_and_reimport_moods_and_pace(database) -> None:
    storygraph_csv = (
        "Title,Authors,Contributors,ISBN/UID,Format,Read Status,Date Added,"
        "Last Date Read,Dates Read,Read Count,Moods,Pace,Character- or Plot-Driven?,"
        "Strong Character Development?,Loveable Characters?,Diverse Characters?,"
        "Flawed Characters?,Star Rating,Review,Content Warnings,"
        "Content Warning Description,Tags,Owned?\n"
        "Piranesi,Susanna Clarke,,9781635575637,hardcover,read,2025/01/01,"
        "2025/01/20,2025/01/20,1,\"mysterious, Reflective, bogus-mood\",Slow,"
        ",,,,,,5.0,A labyrinth of statues.,,,\"fantasy\",Yes\n"
        "Gideon the Ninth,Tamsyn Muir,,9781250313195,paperback,to-read,2025/02/01,"
        ",,0,\"dark, funny, Tense\",Fast,,,,,,,\"\",,,,\"sci-fi\",No\n"
    ).encode("utf-8")

    preview = preview_csv(storygraph_csv)
    assert preview["source"] == "storygraph_csv"
    assert preview["ready_to_import"] == 1
    assert preview["items"][0]["moods"] == ["mysterious", "reflective"]
    assert preview["items"][0]["pace"] == "slow"

    with transaction() as con:
        source_id = int(con.execute("SELECT id FROM sources LIMIT 1").fetchone()["id"])
        con.execute(
            "INSERT INTO candidates "
            "(title, author, description, source_url, source_id, status, normalized_key) "
            "VALUES (?, ?, '', 'https://example.test/gideon', ?, 'saved', ?)",
            (
                "Gideon the Ninth",
                "Tamsyn Muir",
                source_id,
                "gideon the ninth::tamsyn muir",
            ),
        )

    result = import_csv(storygraph_csv, include_shelves=True)
    assert result["imported"] == 1

    with connect() as con:
        read_row = con.execute(
            "SELECT moods, pace FROM reads WHERE title = 'Piranesi'"
        ).fetchone()
        assert read_row is not None
        assert parse_stored_moods(read_row["moods"]) == ["mysterious", "reflective"]
        assert read_row["pace"] == "slow"

        cand_row = con.execute(
            "SELECT status, moods, pace FROM candidates WHERE title = 'Gideon the Ninth'"
        ).fetchone()
        assert cand_row is not None
        assert cand_row["status"] in ("imported", "saved")
        assert parse_stored_moods(cand_row["moods"]) == ["dark", "funny", "tense"]
        assert cand_row["pace"] == "fast"

    # Re-import with an empty pace and additional mood: existing pace is preserved, moods unioned
    reimport_csv = (
        "Title,Authors,Contributors,ISBN/UID,Format,Read Status,Date Added,"
        "Last Date Read,Dates Read,Read Count,Moods,Pace,Star Rating,Tags,Owned?\n"
        "Piranesi,Susanna Clarke,,9781635575637,hardcover,read,2025/01/01,"
        "2025/01/20,2025/01/20,1,\"hopeful\",,5.0,\"fantasy\",Yes\n"
        "Gideon the Ninth,Tamsyn Muir,,9781250313195,paperback,read,2025/02/01,"
        "2025/03/01,2025/03/01,1,\"adventurous\",,4.5,\"sci-fi\",No\n"
    ).encode("utf-8")

    reimport_result = import_csv(reimport_csv, include_shelves=True)
    assert reimport_result["imported"] >= 1

    with connect() as con:
        piranesi = con.execute(
            "SELECT moods, pace FROM reads WHERE title = 'Piranesi'"
        ).fetchone()
        assert parse_stored_moods(piranesi["moods"]) == [
            "hopeful",
            "mysterious",
            "reflective",
        ]
        assert piranesi["pace"] == "slow"

        # Gideon transitioned from shortlist candidate to read: carried candidate moods & pace!
        gideon = con.execute(
            "SELECT moods, pace FROM reads WHERE title = 'Gideon the Ninth'"
        ).fetchone()
        assert gideon is not None
        assert parse_stored_moods(gideon["moods"]) == [
            "adventurous",
            "dark",
            "funny",
            "tense",
        ]
        assert gideon["pace"] == "fast"


def test_api_metadata_updates_mark_read_merge_and_score_invariance(database) -> None:
    headers = authenticated_headers()
    with transaction() as con:
        source_id = int(con.execute("SELECT id FROM sources LIMIT 1").fetchone()["id"])
        cand_id = int(
            con.execute(
                "INSERT INTO candidates "
                "(title, author, description, source_url, source_id, status, "
                "score, normalized_key, updated_at) "
                "VALUES (?, ?, ?, ?, ?, 'saved', 84.5, ?, '2026-01-01 10:00:00')",
                (
                    "The Memory Police",
                    "Yoko Ogawa",
                    "Disappearing objects on an island.",
                    "https://example.test/memory-police",
                    source_id,
                    "the memory police::yoko ogawa",
                ),
            ).lastrowid
        )
        con.execute(
            "INSERT OR REPLACE INTO candidate_quality(candidate_id, quality_status, metadata_confidence) "
            "VALUES(?, 'accepted', 0.9)",
            (cand_id,),
        )
        read_a = int(
            con.execute(
                "INSERT INTO reads (title, author, rating, read_at, source, moods, pace) "
                "VALUES (?, ?, 4.5, '2025-05-01', 'manual', ?, ?)",
                (
                    "Dune",
                    "Frank Herbert",
                    json.dumps(["adventurous", "dark"]),
                    "slow",
                ),
            ).lastrowid
        )
        read_b = int(
            con.execute(
                "INSERT INTO reads (title, author, rating, read_at, source, moods, pace) "
                "VALUES (?, ?, 5.0, '2026-01-01', 'manual', ?, ?)",
                (
                    "Dune (Deluxe Edition)",
                    "Frank Herbert",
                    json.dumps(["tense", "dark"]),
                    "fast",
                ),
            ).lastrowid
        )

    with TestClient(app) as client:
        # 1. Invalid pace/moods rejected with 400 on candidate metadata
        bad_pace = client.put(
            f"/api/recommendations/{cand_id}/metadata",
            json={"pace": "warp-speed"},
            headers=headers,
        )
        assert bad_pace.status_code == 400

        bad_mood = client.put(
            f"/api/recommendations/{cand_id}/metadata",
            json={"moods": ["mysterious", "not-canonical"]},
            headers=headers,
        )
        assert bad_mood.status_code == 400

        # 2. Valid candidate metadata update persists normalized moods/pace, does NOT rescore
        ok_cand = client.put(
            f"/api/recommendations/{cand_id}/metadata",
            json={"moods": ["Reflective", "mysterious", "reflective"], "pace": "Slow"},
            headers=headers,
        )
        assert ok_cand.status_code == 200, ok_cand.text
        cand_body = ok_cand.json()
        assert cand_body["moods"] == ["mysterious", "reflective"]
        assert cand_body["pace"] == "slow"
        assert cand_body["job_id"] is None

        with connect() as con:
            score = con.execute(
                "SELECT score FROM candidates WHERE id = ?", (cand_id,)
            ).fetchone()["score"]
            assert score == pytest.approx(84.5)

        # 3. Reading history partial update validates and preserves job_id=None
        bad_rh = client.put(
            f"/api/reading-history/{read_a}",
            json={"moods": ["bogus"]},
            headers=headers,
        )
        assert bad_rh.status_code == 400

        ok_rh = client.put(
            f"/api/reading-history/{read_a}",
            json={"moods": ["Challenging", "adventurous"], "pace": "Medium"},
            headers=headers,
        )
        assert ok_rh.status_code == 200, ok_rh.text
        rh_body = ok_rh.json()
        assert rh_body["moods"] == ["adventurous", "challenging"]
        assert rh_body["pace"] == "medium"
        assert rh_body["job_id"] is None

        # 4. Duplicate read merge unions moods & preserves keeper's non-null pace
        merge_res = client.post(
            "/api/reading-history/merge",
            json={"keeper_id": read_a, "absorbed_ids": [read_b]},
            headers=headers,
        )
        assert merge_res.status_code == 200, merge_res.text
        merged = merge_res.json()["merged"]
        assert merged["moods"] == ["adventurous", "challenging", "dark", "tense"]
        assert merged["pace"] == "medium"

        # 5. Marking shortlist candidate as read carries moods and pace onto the new read row
        mark_res = client.post(
            f"/api/recommendations/{cand_id}/read",
            json={"rating": 4.5, "read_at": "2026-04-01"},
            headers=headers,
        )
        assert mark_res.status_code == 200, mark_res.text

        history_res = client.get("/api/reading-history", headers=headers)
        assert history_res.status_code == 200
        by_title = {item["title"]: item for item in history_res.json()}
        assert by_title["The Memory Police"]["moods"] == ["mysterious", "reflective"]
        assert by_title["The Memory Police"]["pace"] == "slow"

        # 6. Export CSV & JSON include Moods and Pace and round-trip cleanly
        csv_res = client.get("/api/export/library?format=csv", headers=headers)
        assert csv_res.status_code == 200
        assert "Moods" in LIBRARY_CSV_HEADERS
        assert "Pace" in LIBRARY_CSV_HEADERS
        csv_by_title = {
            row["Title"]: row for row in csv.DictReader(io.StringIO(csv_res.text))
        }
        assert csv_by_title["The Memory Police"]["Moods"] == "mysterious, reflective"
        assert csv_by_title["The Memory Police"]["Pace"] == "slow"
        assert (
            csv_by_title["Dune"]["Moods"] == "adventurous, challenging, dark, tense"
        )
        assert csv_by_title["Dune"]["Pace"] == "medium"

        json_res = client.get("/api/export/library?format=json", headers=headers)
        assert json_res.status_code == 200
        json_reads = {item["title"]: item for item in json_res.json()["reads"]}
        assert json_reads["The Memory Police"]["moods"] == ["mysterious", "reflective"]
        assert json_reads["The Memory Police"]["pace"] == "slow"


def test_soft_mood_pace_length_scoring_parity_vectors() -> None:
    assert VALID_MOOD_STRICTNESS == ("flexible", "balanced", "exact")
    assert DEFAULT_MOOD_STRICTNESS == "flexible"
    assert validate_mood_strictness_input("Balanced") == "balanced"
    assert validate_mood_strictness_input("") is None
    with pytest.raises(ValueError):
        validate_mood_strictness_input("fuzzy")

    # No active criteria -> neutral score 1.0
    neutral = score_mood_pace_length({"moods": [], "pace": None, "page_count": None})
    assert neutral.score == pytest.approx(1.0, abs=1e-12)
    assert neutral.passes_balanced is True
    assert neutral.exact_match is True

    # Full match across mood + pace + length
    full = score_mood_pace_length(
        {"moods": ["dark", "mysterious", "tense"], "pace": "slow", "page_count": 250},
        selected_moods=["dark", "tense"],
        selected_pace="slow",
        selected_length="short",
    )
    assert full.score == pytest.approx(1.0, abs=1e-12)
    assert full.matched_moods == ("dark", "tense")
    assert full.passes_balanced is True
    assert full.exact_match is True

    # Partial mood overlap (1 of 2), adjacent pace (slow vs medium = 0.5), near-boundary length (305 vs short = 100/106)
    partial = score_mood_pace_length(
        {"moods": ["dark"], "pace": "medium", "page_count": 305},
        selected_moods=["dark", "tense"],
        selected_pace="slow",
        selected_length="short",
    )
    expected_length = 100.0 / 106.0
    expected_partial = 0.50 * 0.5 + 0.25 * 0.5 + 0.25 * expected_length
    assert partial.score == pytest.approx(expected_partial, abs=1e-12)
    assert partial.matched_moods == ("dark",)
    assert partial.pace_score == pytest.approx(0.5, abs=1e-12)
    assert partial.length_score == pytest.approx(expected_length, abs=1e-12)
    assert partial.passes_balanced is True
    assert partial.exact_match is False

    # Distant length (600 pages for short) scores much lower than 305 pages
    near_short = score_mood_pace_length(
        {"moods": [], "pace": None, "page_count": 305}, selected_length="short"
    )
    far_short = score_mood_pace_length(
        {"moods": [], "pace": None, "page_count": 600}, selected_length="short"
    )
    assert near_short.score == pytest.approx(100.0 / 106.0, abs=1e-12)
    assert far_short.score == pytest.approx(100.0 / 401.0, abs=1e-12)
    assert near_short.score > far_short.score
    assert near_short.passes_balanced is True
    assert far_short.passes_balanced is False

    # Opposite pace (slow vs fast = 0.0) with no mood match fails balanced
    mismatch = score_mood_pace_length(
        {"moods": ["funny"], "pace": "fast", "page_count": 620},
        selected_moods=["dark", "tense"],
        selected_pace="slow",
        selected_length="short",
    )
    assert mismatch.mood_score == pytest.approx(0.0, abs=1e-12)
    assert mismatch.pace_score == pytest.approx(0.0, abs=1e-12)
    assert mismatch.passes_balanced is False
    assert mismatch.exact_match is False

    # Missing pace / page_count -> 0.0 for those dimensions
    missing = score_mood_pace_length(
        {"moods": ["dark"], "pace": None, "page_count": None},
        selected_moods=["dark"],
        selected_pace="medium",
        selected_length="medium",
    )
    assert missing.score == pytest.approx(0.50, abs=1e-12)
    assert missing.passes_balanced is True
    assert missing.exact_match is False

    # Deterministic ranking order
    ranked = rank_items_by_mood_pace_length(
        [
            {"id": 1, "title": "Miss", "score": 95.0, "moods": ["funny"], "pace": "fast", "page_count": 600},
            {"id": 2, "title": "Partial", "score": 80.0, "moods": ["dark"], "pace": "medium", "page_count": 305},
            {"id": 3, "title": "Exact", "score": 75.0, "moods": ["dark", "tense"], "pace": "slow", "page_count": 240},
        ],
        selected_moods=["dark", "tense"],
        selected_pace="slow",
        selected_length="short",
        strictness="flexible",
    )
    assert [item["title"] for item in ranked] == ["Exact", "Partial", "Miss"]


def test_recommendations_api_soft_mood_pace_length_and_strictness(database) -> None:
    headers = authenticated_headers()
    with transaction() as con:
        source_id = int(con.execute("SELECT id FROM sources LIMIT 1").fetchone()["id"])
        candidates = [
            (
                "Exact Match Book",
                "Author A",
                72.0,
                json.dumps(["dark", "tense"]),
                "slow",
                260,
            ),
            (
                "Near Short Partial",
                "Author B",
                78.0,
                json.dumps(["dark"]),
                "medium",
                305,
            ),
            (
                "Distant Long Mismatch",
                "Author C",
                90.0,
                json.dumps(["funny"]),
                "fast",
                600,
            ),
        ]
        for idx, (title, author, score, moods_json, pace, pages) in enumerate(
            candidates, start=1
        ):
            cand_id = int(
                con.execute(
                    "INSERT INTO candidates "
                    "(title, author, description, source_url, source_id, status, "
                    "score, normalized_key, moods, pace, page_count, updated_at) "
                    "VALUES (?, ?, 'Desc', ?, ?, 'recommended', ?, ?, ?, ?, ?, '2026-01-01 10:00:00')",
                    (
                        title,
                        author,
                        f"https://example.test/book-{idx}",
                        source_id,
                        score,
                        f"{title.lower()}::{author.lower()}",
                        moods_json,
                        pace,
                        pages,
                    ),
                ).lastrowid
            )
            con.execute(
                "INSERT OR REPLACE INTO candidate_quality(candidate_id, quality_status, metadata_confidence) "
                "VALUES(?, 'accepted', 0.9)",
                (cand_id,),
            )

    with TestClient(app) as client:
        # Invalid query parameters return HTTP 400
        assert (
            client.get(
                "/api/recommendations?status=recommended&mood=bogus", headers=headers
            ).status_code
            == 400
        )
        assert (
            client.get(
                "/api/recommendations?status=recommended&pace=warp", headers=headers
            ).status_code
            == 400
        )
        assert (
            client.get(
                "/api/recommendations?status=recommended&mood=dark&mood_strictness=fuzzy",
                headers=headers,
            ).status_code
            == 400
        )

        # Flexible mode: keeps all candidates and ranks Exact > Partial > Mismatch deterministically
        flex_res = client.get(
            "/api/recommendations?status=recommended&mood=dark&mood=tense&pace=slow&length=short&mood_strictness=flexible",
            headers=headers,
        )
        assert flex_res.status_code == 200, flex_res.text
        flex_titles = [item["title"] for item in flex_res.json()]
        assert flex_titles == [
            "Exact Match Book",
            "Near Short Partial",
            "Distant Long Mismatch",
        ]

        # Balanced mode: keeps Exact and Partial, drops Mismatch
        bal_res = client.get(
            "/api/recommendations?status=recommended&mood=dark&mood=tense&pace=slow&length=short&mood_strictness=balanced",
            headers=headers,
        )
        assert bal_res.status_code == 200, bal_res.text
        assert [item["title"] for item in bal_res.json()] == [
            "Exact Match Book",
            "Near Short Partial",
        ]

        # Exact mode: keeps only Exact Match Book
        exact_res = client.get(
            "/api/recommendations?status=recommended&mood=dark&mood=tense&pace=slow&length=short&mood_strictness=exact",
            headers=headers,
        )
        assert exact_res.status_code == 200, exact_res.text
        assert [item["title"] for item in exact_res.json()] == ["Exact Match Book"]

        # Soft length scoring in flexible mode ranks 305-page book above 600-page book instead of dropping it
        soft_len_res = client.get(
            "/api/recommendations?status=recommended&length=short&mood_strictness=flexible",
            headers=headers,
        )
        assert soft_len_res.status_code == 200, soft_len_res.text
        soft_len_titles = [item["title"] for item in soft_len_res.json()]
        assert soft_len_titles.index("Near Short Partial") < soft_len_titles.index(
            "Distant Long Mismatch"
        )
        assert "Near Short Partial" in soft_len_titles

        # Legacy length=short without mood, pace, or mood_strictness preserves hard bucket filtering
        legacy_len_res = client.get(
            "/api/recommendations?status=recommended&length=short",
            headers=headers,
        )
        assert legacy_len_res.status_code == 200, legacy_len_res.text
        assert [item["title"] for item in legacy_len_res.json()] == ["Exact Match Book"]

