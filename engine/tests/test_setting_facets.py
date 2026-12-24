import asyncio
import json
import sqlite3

from fastapi.testclient import TestClient
import httpx
import pytest

from auth_helpers import authenticated_headers
from afterword_engine.config import settings
from afterword_engine.covers import (
    METADATA_SETTING_MAX_LENGTH,
    METADATA_SETTING_PERIOD_LIMIT,
    METADATA_SETTING_PLACE_LIMIT,
    normalize_setting_facets,
    resolve_book_metadata,
    resolve_openlibrary_work_metadata,
)
from afterword_engine.database import (
    SETTING_FACETS_MIGRATION_VERSION,
    initialize,
    normalize_key,
    row,
    transaction,
)
from afterword_engine.identity import read_metadata_identity_hash
from afterword_engine.main import app
from afterword_engine.reading_history_duplicates import merge_reading_history_entries
from afterword_engine.recommendation_filters import _matches_recommendation_filter


def _provider_client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def _table_columns(db_path, table_name: str) -> set[str]:
    conn = sqlite3.connect(db_path)
    try:
        return {r[1] for r in conn.execute(f"PRAGMA table_info({table_name})").fetchall()}
    finally:
        conn.close()


def test_migration_v79_adds_setting_columns_exclusively_to_enrichment_caches(tmp_path, monkeypatch):
    db_path = tmp_path / "setting-facets.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize()

    conn = sqlite3.connect(db_path)
    try:
        version = conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0]
    finally:
        conn.close()
    assert version >= SETTING_FACETS_MIGRATION_VERSION

    read_meta_cols = _table_columns(db_path, "read_metadata")
    candidate_quality_cols = _table_columns(db_path, "candidate_quality")
    reads_cols = _table_columns(db_path, "reads")
    candidates_cols = _table_columns(db_path, "candidates")

    assert {"setting_places", "setting_periods"} <= read_meta_cols
    assert {"setting_places", "setting_periods"} <= candidate_quality_cols
    assert "setting_places" not in reads_cols
    assert "setting_periods" not in reads_cols
    assert "setting_places" not in candidates_cols
    assert "setting_periods" not in candidates_cols

    # Verify default '[]' and CHECK(json_valid(...)) constraint on both cache tables
    with transaction() as conn:
        read_id = int(
            conn.execute(
                "INSERT INTO reads (title, author, rating, source) VALUES ('Book One', 'Author One', 4.0, 'manual')"
            ).lastrowid
        )
        conn.execute(
            """
            INSERT INTO read_metadata (read_id, verified_work_id, identity_hash)
            VALUES (?, 'ol:/works/OL1W', ?)
            """,
            (read_id, read_metadata_identity_hash({"title": "Book One", "author": "Author One", "isbn": ""})),
        )
        src_id = int(
            conn.execute(
                "INSERT INTO sources (name, kind, url, enabled) VALUES ('Feed', 'rss', 'https://example.com/feed', 1)"
            ).lastrowid
        )
        cand_id = int(
            conn.execute(
                """
                INSERT INTO candidates (title, author, normalized_key, source_id, status, score)
                VALUES ('Candidate One', 'Author One', ?, ?, 'recommended', 85.0)
                """,
                (normalize_key("Candidate One", "Author One"), src_id),
            ).lastrowid
        )
    rm = row("SELECT setting_places, setting_periods FROM read_metadata WHERE read_id = ?", (read_id,))
    cq = row(
        "SELECT setting_places, setting_periods FROM candidate_quality WHERE candidate_id = ?",
        (cand_id,),
    )
    assert rm is not None and rm["setting_places"] == "[]" and rm["setting_periods"] == "[]"
    assert cq is not None and cq["setting_places"] == "[]" and cq["setting_periods"] == "[]"

    with pytest.raises(sqlite3.IntegrityError):
        with transaction() as conn:
            conn.execute(
                "UPDATE read_metadata SET setting_places = 'not-json' WHERE read_id = ?",
                (read_id,),
            )
    with pytest.raises(sqlite3.IntegrityError):
        with transaction() as conn:
            conn.execute(
                "UPDATE candidate_quality SET setting_periods = '{bad' WHERE candidate_id = ?",
                (cand_id,),
            )


def test_normalize_setting_facets_trims_deduplicates_and_caps():
    raw = [
        "  London (England)  ",
        "london (england)",
        "",
        "   ",
        "Paris",
        {"name": "Vienna"},
        "X" * (METADATA_SETTING_MAX_LENGTH + 25),
        *[f"Place {idx}" for idx in range(20)],
    ]
    normalized = normalize_setting_facets(raw, limit=METADATA_SETTING_PLACE_LIMIT)
    assert len(normalized) == METADATA_SETTING_PLACE_LIMIT
    assert normalized[0] == "London (England)"
    assert normalized[1] == "Paris"
    assert len(normalized[2]) == METADATA_SETTING_MAX_LENGTH


def test_resolve_openlibrary_work_metadata_extracts_settings_with_zero_extra_requests():
    requests_seen: list[str] = []

    def handler(request):
        requests_seen.append(f"{request.url.host}{request.url.path}")
        if request.url.host == "openlibrary.org" and request.url.path == "/works/OL42W.json":
            return httpx.Response(
                200,
                json={
                    "key": "/works/OL42W",
                    "title": "The City & The City",
                    "description": {"value": "A detective story in twin cities."},
                    "subjects": ["Mystery", "Speculative Fiction"],
                    "subject_places": [
                        "  London (England) ",
                        "london (england)",
                        "Beszel",
                        "Ul Qoma",
                        "",
                        *[f"Extra Place {idx}" for idx in range(12)],
                    ],
                    "subject_times": [
                        "21st century",
                        "21ST CENTURY",
                        "1990s",
                        *[f"Era {idx}" for idx in range(12)],
                    ],
                },
            )
        raise AssertionError(f"Unexpected HTTP request: {request.url}")

    async def run():
        async with _provider_client(handler) as client:
            return await resolve_openlibrary_work_metadata(
                "/works/OL42W",
                title="The City & The City",
                author="China Mieville",
                client=client,
            )

    payload = asyncio.run(run())
    assert requests_seen == ["openlibrary.org/works/OL42W.json"]
    assert len(payload["setting_places"]) == METADATA_SETTING_PLACE_LIMIT
    assert payload["setting_places"][:3] == ["London (England)", "Beszel", "Ul Qoma"]
    assert len(payload["setting_periods"]) == METADATA_SETTING_PERIOD_LIMIT
    assert payload["setting_periods"][:2] == ["21st century", "1990s"]

    fields_prov = payload["metadata_provenance"]["fields"]
    assert fields_prov["setting_places"]["provider"] == "openlibrary"
    assert fields_prov["setting_places"]["provider_id"] == "/works/OL42W"
    assert fields_prov["setting_places"]["source_field"] == "subject_places"
    assert fields_prov["setting_periods"]["provider"] == "openlibrary"
    assert fields_prov["setting_periods"]["provider_id"] == "/works/OL42W"
    assert fields_prov["setting_periods"]["source_field"] == "subject_times"


def test_resolve_book_metadata_extracts_openlibrary_search_settings_without_extra_requests():
    requests_seen: list[str] = []

    def handler(request):
        requests_seen.append(f"{request.url.host}{request.url.path}")
        if request.url.host == "openlibrary.org" and request.url.path == "/search.json":
            assert "place" in (request.url.params.get("fields") or "")
            assert "time" in (request.url.params.get("fields") or "")
            return httpx.Response(
                200,
                json={
                    "docs": [
                        {
                            "key": "/works/OL777W",
                            "title": "Wolf Hall",
                            "author_name": ["Hilary Mantel"],
                            "description": "Thomas Cromwell rises in Tudor England.",
                            "subject": ["Historical fiction"],
                            "place": ["England", "London", "england"],
                            "time": ["16th century", "Tudor period, 1485-1603"],
                        }
                    ]
                },
            )
        if request.url.host == "www.googleapis.com":
            return httpx.Response(200, json={"items": []})
        raise AssertionError(f"Unexpected HTTP request: {request.url}")

    async def run():
        async with _provider_client(handler) as client:
            return await resolve_book_metadata("Wolf Hall", "Hilary Mantel", client=client)

    payload = asyncio.run(run())
    assert requests_seen.count("openlibrary.org/search.json") == 1
    assert not any(path.startswith("openlibrary.org/works/") for path in requests_seen)
    assert payload["setting_places"] == ["England", "London"]
    assert payload["setting_periods"] == ["16th century", "Tudor period, 1485-1603"]
    assert payload["metadata_provenance"]["fields"]["setting_places"]["source_field"] == "place"
    assert payload["metadata_provenance"]["fields"]["setting_periods"]["source_field"] == "time"


def test_read_metadata_refresh_and_reading_history_expose_setting_facets(tmp_path, monkeypatch):
    db_path = tmp_path / "reading-history-settings.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize()

    with transaction() as conn:
        wolf_id = int(
            conn.execute(
                "INSERT INTO reads (title, author, rating, source) VALUES (?, ?, ?, ?)",
                ("Wolf Hall", "Hilary Mantel", 5.0, "manual"),
            ).lastrowid
        )
        conn.execute(
            "INSERT INTO reads (title, author, rating, source) VALUES (?, ?, ?, ?)",
            ("Plain Book", "Unknown Author", 4.0, "manual"),
        )
        # Seed verified_work_id for Wolf Hall so refresh_read_metadata persists setting facets
        conn.execute(
            """
            INSERT INTO read_metadata (read_id, verified_work_id, identity_hash, genres, setting_places, setting_periods)
            VALUES (?, 'ol:/works/OL777W', ?, ?, ?, ?)
            """,
            (
                wolf_id,
                read_metadata_identity_hash({"title": "Wolf Hall", "author": "Hilary Mantel", "isbn": ""}),
                json.dumps(["Historical fiction"]),
                json.dumps(["England", "London"]),
                json.dumps(["16th century"]),
            ),
        )

    with TestClient(app) as client:
        headers = authenticated_headers()
        resp = client.get("/api/reading-history", headers=headers)
        assert resp.status_code == 200
        by_title = {item["title"]: item for item in resp.json()}
        assert by_title["Wolf Hall"]["setting_places"] == ["England", "London"]
        assert by_title["Wolf Hall"]["setting_periods"] == ["16th century"]
        assert by_title["Plain Book"]["setting_places"] == []
        assert by_title["Plain Book"]["setting_periods"] == []


def test_recommendations_expose_and_filter_by_setting_facets(tmp_path, monkeypatch):
    db_path = tmp_path / "candidate-settings.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize()

    with transaction() as conn:
        src_id = int(
            conn.execute(
                "INSERT INTO sources (name, kind, url, enabled) VALUES ('Feed', 'rss', 'https://example.com/feed', 1)"
            ).lastrowid
        )
        for idx, (title, author, places, periods) in enumerate(
            [
                ("Pachinko", "Min Jin Lee", ["Korea", "Japan"], ["20th century"]),
                ("The Overstory", "Richard Powers", [], []),
            ],
            start=1,
        ):
            cand_id = int(
                conn.execute(
                    """
                    INSERT INTO candidates (
                        title, author, normalized_key, source_id, status, score, description, genres, release_date
                    ) VALUES (?, ?, ?, ?, 'recommended', ?, ?, ?, ?)
                    """,
                    (
                        title,
                        author,
                        normalize_key(title, author),
                        src_id,
                        90.0 - idx,
                        f"Description {idx}",
                        json.dumps(["Fiction"]),
                        "2018-01-01",
                    ),
                ).lastrowid
            )
            conn.execute(
                """
                UPDATE candidate_quality
                SET quality_status = 'accepted', quality_score = 0.95,
                    setting_places = ?, setting_periods = ?
                WHERE candidate_id = ?
                """,
                (json.dumps(places), json.dumps(periods), cand_id),
            )

    # Unit check on _matches_recommendation_filter
    assert _matches_recommendation_filter(
        {
            "title": "Pachinko",
            "author": "Min Jin Lee",
            "setting_places": ["Korea", "Japan"],
            "setting_periods": ["20th century"],
        },
        setting_place="korea",
    )
    assert not _matches_recommendation_filter(
        {
            "title": "Pachinko",
            "author": "Min Jin Lee",
            "setting_places": ["Korea", "Japan"],
            "setting_periods": ["20th century"],
        },
        setting_place="England",
    )
    assert _matches_recommendation_filter(
        {
            "title": "Pachinko",
            "author": "Min Jin Lee",
            "setting_places": ["Korea", "Japan"],
            "setting_periods": ["20th century"],
        },
        setting_period="20TH CENTURY",
    )

    with TestClient(app) as client:
        headers = authenticated_headers()
        all_resp = client.get("/api/recommendations", headers=headers)
        assert all_resp.status_code == 200
        items = all_resp.json()
        by_title = {item["title"]: item for item in items}
        assert by_title["Pachinko"]["setting_places"] == ["Korea", "Japan"]
        assert by_title["Pachinko"]["setting_periods"] == ["20th century"]
        assert by_title["The Overstory"]["setting_places"] == []
        assert by_title["The Overstory"]["setting_periods"] == []

        place_resp = client.get("/api/recommendations", params={"setting_place": "japan"}, headers=headers)
        assert place_resp.status_code == 200
        assert [item["title"] for item in place_resp.json()] == ["Pachinko"]

        period_resp = client.get(
            "/api/recommendations", params={"setting_period": "20th century"}, headers=headers
        )
        assert period_resp.status_code == 200
        assert [item["title"] for item in period_resp.json()] == ["Pachinko"]

        none_resp = client.get(
            "/api/recommendations", params={"setting_place": "Antarctica"}, headers=headers
        )
        assert none_resp.status_code == 200
        assert none_resp.json() == []


def test_duplicate_read_merge_preserves_setting_facets(tmp_path, monkeypatch):
    db_path = tmp_path / "dup-merge-settings.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize()

    with transaction() as conn:
        keep_id = int(
            conn.execute(
                "INSERT INTO reads (title, author, rating, source) VALUES (?, ?, ?, ?)",
                ("Dune", "Frank Herbert", 5.0, "manual"),
            ).lastrowid
        )
        drop_id = int(
            conn.execute(
                "INSERT INTO reads (title, author, rating, source) VALUES (?, ?, ?, ?)",
                ("Dune (Unabridged)", "Frank Herbert", 5.0, "manual"),
            ).lastrowid
        )
        conn.execute(
            """
            INSERT INTO read_metadata (
                read_id, verified_work_id, identity_hash, setting_places, setting_periods
            ) VALUES (?, 'ol:/works/OL893415W', ?, ?, ?)
            """,
            (
                drop_id,
                read_metadata_identity_hash({"title": "Dune (Unabridged)", "author": "Frank Herbert", "isbn": ""}),
                json.dumps(["Arrakis"]),
                json.dumps(["Far future"]),
            ),
        )
        merge_reading_history_entries(conn, keeper_id=keep_id, absorbed_ids=[drop_id])

    merged_meta = row(
        "SELECT setting_places, setting_periods FROM read_metadata WHERE read_id = ?",
        (keep_id,),
    )
    assert merged_meta is not None
    assert json.loads(merged_meta["setting_places"]) == ["Arrakis"]
    assert json.loads(merged_meta["setting_periods"]) == ["Far future"]
