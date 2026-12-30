from __future__ import annotations

import csv
import io
import json
import zipfile

import pytest
from fastapi.testclient import TestClient

from afterword_engine import database
from afterword_engine.database import (
    LANGUAGE_COUNTRY_MIGRATION_VERSION,
    RESCORE_PREDICTIONS_MIGRATION_VERSION,
    connect,
    initialize,
)
from afterword_engine.ingestion import import_csv, preview_csv
from afterword_engine.library_export import (
    LIBRARY_CSV_HEADERS,
    export_library_csv,
    export_library_json,
    export_library_markdown_zip,
)
from afterword_engine.main import app
from afterword_engine.recommendation_filters import _matches_recommendation_filter
from afterword_engine.world_coverage import (
    WORLD_REGIONS,
    country_to_region,
    is_translated_book,
    normalize_country,
    normalize_original_language,
    parse_csv_original_language,
)
from auth_helpers import authenticated_headers


@pytest.fixture()
def isolated_db(tmp_path, monkeypatch):
    db_path = tmp_path / "afterword.db"
    monkeypatch.setenv("AFTERWORD_DB", str(db_path))
    monkeypatch.setattr(database.settings, "db", str(db_path))
    initialize(seed_demo=False)
    return db_path


def _insert_candidate(
    con,
    *,
    title: str,
    author: str,
    status: str = "recommended",
    score: float = 85.0,
    source_id: int = 10,
    translator: str | None = None,
    original_language: str | None = None,
    country: str | None = None,
    normalized_key: str | None = None,
) -> int:
    con.execute(
        "INSERT OR IGNORE INTO sources (id, name, url, kind, enabled) "
        "VALUES (?, 'Test Source', 'https://example.com/feed', 'rss', 1)",
        (source_id,),
    )
    key = normalized_key or f"{title.lower()}::{author.lower()}::{status}"
    cur = con.execute(
        """
        INSERT INTO candidates (
            title, author, description, cover_url, source_url, source_id,
            genres, score, explanation, status, normalized_key,
            translator, original_language, country
        ) VALUES (?, ?, 'A synopsis', '', '', ?, '["Fiction"]', ?, '["Match"]', ?, ?, ?, ?, ?)
        """,
        (
            title,
            author,
            source_id,
            score,
            status,
            key,
            translator,
            original_language,
            country,
        ),
    )
    candidate_id = int(cur.lastrowid)
    con.execute(
        """
        INSERT OR REPLACE INTO candidate_quality (
            candidate_id, quality_status, metadata_confidence, flags_json
        ) VALUES (?, 'accepted', 0.9, '[]')
        """,
        (candidate_id,),
    )
    con.execute(
        "INSERT OR IGNORE INTO candidate_sources (candidate_id, source_id) VALUES (?, ?)",
        (candidate_id, source_id),
    )
    return candidate_id


def test_world_coverage_normalization_and_region_helpers():
    assert normalize_original_language("ja") == "Japanese"
    assert normalize_original_language("jpn") == "Japanese"
    assert normalize_original_language("pt-BR") == "Portuguese"
    assert normalize_original_language("  spanish ") == "Spanish"
    assert normalize_original_language("Catalan") == "Catalan"
    assert normalize_original_language("   ") is None

    assert normalize_country("JP") == "Japan"
    assert normalize_country("usa") == "United States"
    assert normalize_country("UK") == "United Kingdom"
    assert normalize_country("South Korea") == "South Korea"
    assert normalize_country("KR") == "South Korea"
    assert normalize_country("DE") == "Germany"
    assert normalize_country("  ") is None

    assert country_to_region("Japan") == "Asia"
    assert country_to_region("Nigeria") == "Africa"
    assert country_to_region("Poland") == "Europe"
    assert country_to_region("Mexico") == "North America"
    assert country_to_region("Argentina") == "South America"
    assert country_to_region("New Zealand") == "Oceania"
    assert country_to_region("Atlantis") is None
    assert len(WORLD_REGIONS) == 6

    assert is_translated_book(translator="Stephen Snyder", original_language=None) is True
    assert is_translated_book(translator=None, original_language="Japanese") is True
    assert is_translated_book(translator=None, original_language="English") is False
    assert is_translated_book(translator=None, original_language=None) is False


def test_migration_78_adds_nullable_original_language_and_country_on_upgraded_dbs(
    tmp_path, monkeypatch
):
    db_path = tmp_path / "upgrade78.db"
    monkeypatch.setenv("AFTERWORD_DB", str(db_path))
    monkeypatch.setattr(database.settings, "db", str(db_path))

    monkeypatch.setattr(
        database,
        "MIGRATIONS",
        [m for m in database.MIGRATIONS if m[0] <= RESCORE_PREDICTIONS_MIGRATION_VERSION],
    )
    initialize(seed_demo=False)
    with connect() as con:
        reads_cols_before = {
            row["name"] for row in con.execute("PRAGMA table_info(reads)").fetchall()
        }
        cand_cols_before = {
            row["name"]
            for row in con.execute("PRAGMA table_info(candidates)").fetchall()
        }
        assert "original_language" not in reads_cols_before
        assert "country" not in reads_cols_before
        assert "original_language" not in cand_cols_before
        assert "country" not in cand_cols_before

        con.execute(
            "INSERT INTO reads (title, author, source) "
            "VALUES ('Legacy Read', 'A. Author', 'manual')"
        )
        con.execute(
            "INSERT INTO candidates (title, author, status, normalized_key) "
            "VALUES ('Legacy Candidate', 'B. Author', 'saved', 'legacy candidate::b author')"
        )

    monkeypatch.undo()
    monkeypatch.setenv("AFTERWORD_DB", str(db_path))
    monkeypatch.setattr(database.settings, "db", str(db_path))
    initialize(seed_demo=False)

    with connect() as con:
        applied_versions = {
            int(row["version"])
            for row in con.execute("SELECT version FROM schema_migrations").fetchall()
        }
        assert LANGUAGE_COUNTRY_MIGRATION_VERSION in applied_versions

        read_row = con.execute(
            "SELECT original_language, country FROM reads WHERE title = 'Legacy Read'"
        ).fetchone()
        assert read_row["original_language"] is None
        assert read_row["country"] is None

        cand_row = con.execute(
            "SELECT original_language, country FROM candidates WHERE title = 'Legacy Candidate'"
        ).fetchone()
        assert cand_row["original_language"] is None
        assert cand_row["country"] is None


def test_read_and_candidate_metadata_endpoints_save_normalize_and_do_not_rescore(
    isolated_db,
):
    with connect() as con:
        read_id = int(
            con.execute(
                "INSERT INTO reads (title, author, rating, read_at, source) "
                "VALUES ('The Memory Police', 'Yoko Ogawa', 5, '2026-02-14', 'manual')"
            ).lastrowid
        )
        candidate_id = _insert_candidate(
            con,
            title="Drive Your Plow Over the Bones of the Dead",
            author="Olga Tokarczuk",
            status="saved",
        )

    client = TestClient(app)
    headers = authenticated_headers()

    read_res = client.put(
        f"/api/reading-history/{read_id}",
        json={"original_language": "ja", "country": "jp"},
        headers=headers,
    )
    assert read_res.status_code == 200
    read_body = read_res.json()
    assert read_body["original_language"] == "Japanese"
    assert read_body["country"] == "Japan"
    assert read_body["job_id"] is None

    cand_res = client.put(
        f"/api/recommendations/{candidate_id}/metadata",
        json={"original_language": "pl", "country": "PL"},
        headers=headers,
    )
    assert cand_res.status_code == 200
    cand_body = cand_res.json()
    assert cand_body["original_language"] == "Polish"
    assert cand_body["country"] == "Poland"
    assert cand_body["job_id"] is None

    # Verify GET /api/reading-history returns both fields
    history_res = client.get("/api/reading-history", headers=headers)
    assert history_res.status_code == 200
    history_items = history_res.json()
    assert history_items[0]["original_language"] == "Japanese"
    assert history_items[0]["country"] == "Japan"

    # Mark candidate read and verify original_language and country carry over to reads
    mark_res = client.post(
        f"/api/recommendations/{candidate_id}/read",
        json={"rating": 5, "read_at": "2026-03-01"},
        headers=headers,
    )
    assert mark_res.status_code == 200
    mark_body = mark_res.json()
    assert mark_body["original_language"] == "Polish"
    assert mark_body["country"] == "Poland"

    # Verify clearing back to null works without rescoring
    clear_res = client.put(
        f"/api/reading-history/{read_id}",
        json={"original_language": None, "country": None},
        headers=headers,
    )
    assert clear_res.status_code == 200
    assert clear_res.json()["original_language"] is None
    assert clear_res.json()["country"] is None
    assert clear_res.json()["job_id"] is None


def test_bulk_edit_endpoints_update_language_and_country_without_rescore(isolated_db):
    with connect() as con:
        r1 = int(
            con.execute(
                "INSERT INTO reads (title, author, source) VALUES ('Read One', 'Author A', 'manual')"
            ).lastrowid
        )
        r2 = int(
            con.execute(
                "INSERT INTO reads (title, author, source) VALUES ('Read Two', 'Author B', 'manual')"
            ).lastrowid
        )

    client = TestClient(app)
    headers = authenticated_headers()

    bulk_reads = client.post(
        "/api/reading-history/bulk-edit",
        json={"ids": [r1, r2], "original_language": "ko", "country": "KR"},
        headers=headers,
    )
    assert bulk_reads.status_code == 200
    body = bulk_reads.json()
    assert body["updated"] == 2
    assert body["job_id"] is None
    assert all(item["original_language"] == "Korean" for item in body["items"])
    assert all(item["country"] == "South Korea" for item in body["items"])


def test_recommendation_filters_translated_only_original_language_and_country(
    isolated_db,
):
    with connect() as con:
        _insert_candidate(
            con,
            title="The Memory Police",
            author="Yoko Ogawa",
            translator="Stephen Snyder",
            original_language="Japanese",
            country="Japan",
        )
        _insert_candidate(
            con,
            title="Untranslated Japanese Note",
            author="Haruki Example",
            translator=None,
            original_language="Japanese",
            country="Japan",
        )
        _insert_candidate(
            con,
            title="Translator Only Book",
            author="Elena Example",
            translator="Ann Goldstein",
            original_language=None,
            country="Italy",
        )
        _insert_candidate(
            con,
            title="English Original",
            author="Jane Example",
            translator=None,
            original_language="English",
            country="United Kingdom",
        )

    assert _matches_recommendation_filter(
        {"title": "A", "author": "B", "translator": "Ann Goldstein", "original_language": None},
        translated_only=True,
    )
    assert _matches_recommendation_filter(
        {"title": "A", "author": "B", "translator": None, "original_language": "Japanese"},
        translated_only=True,
    )
    assert not _matches_recommendation_filter(
        {"title": "A", "author": "B", "translator": None, "original_language": "English"},
        translated_only=True,
    )

    client = TestClient(app)
    headers = authenticated_headers()

    translated_res = client.get(
        "/api/recommendations",
        params={"status": "recommended", "translated_only": "true"},
        headers=headers,
    )
    assert translated_res.status_code == 200
    titles = {item["title"] for item in translated_res.json()}
    assert titles == {
        "The Memory Police",
        "Untranslated Japanese Note",
        "Translator Only Book",
    }

    lang_res = client.get(
        "/api/recommendations",
        params={"status": "recommended", "original_language": "ja"},
        headers=headers,
    )
    assert lang_res.status_code == 200
    assert {item["title"] for item in lang_res.json()} == {
        "The Memory Police",
        "Untranslated Japanese Note",
    }

    country_res = client.get(
        "/api/recommendations",
        params={"status": "recommended", "country": "IT"},
        headers=headers,
    )
    assert country_res.status_code == 200
    assert {item["title"] for item in country_res.json()} == {"Translator Only Book"}


def test_csv_import_and_library_exports_round_trip_original_language_and_country(
    isolated_db,
):
    with connect() as con:
        _insert_candidate(
            con,
            title="Drive Your Plow",
            author="Olga Tokarczuk",
            status="saved",
            normalized_key="drive your plow::olga tokarczuk",
        )

    csv_payload = (
        "Title,Author,Exclusive Shelf,Date Read,My Rating,Translator,Original Language,Country\n"
        '"The Memory Police","Yoko Ogawa","read","2026/01/15","5","Stephen Snyder","ja","JP"\n'
        '"Drive Your Plow","Olga Tokarczuk","to-read","","","Antonia Lloyd-Jones","Polish","PL"\n'
    ).encode("utf-8")

    preview = preview_csv(csv_payload)
    assert preview["ready_to_import"] == 1
    assert preview["items"][0]["original_language"] == "Japanese"
    assert preview["items"][0]["country"] == "Japan"

    imported = import_csv(csv_payload, include_shelves=True)
    assert imported["imported"] == 1
    assert sum(imported["shelves"].values()) == 1

    with connect() as con:
        read_row = con.execute(
            "SELECT original_language, country FROM reads WHERE title = 'The Memory Police'"
        ).fetchone()
        assert read_row["original_language"] == "Japanese"
        assert read_row["country"] == "Japan"

        cand_row = con.execute(
            "SELECT original_language, country FROM candidates WHERE title = 'Drive Your Plow'"
        ).fetchone()
        assert cand_row["original_language"] == "Polish"
        assert cand_row["country"] == "Poland"

        # Verify library exports (CSV, JSON, Markdown)
        assert "Original Language" in LIBRARY_CSV_HEADERS
        assert "Country" in LIBRARY_CSV_HEADERS
        assert LIBRARY_CSV_HEADERS[-7:] == (
            "Moods",
            "Pace",
            "Awards",
            "Replacement Value",
            "Disposition Status",
            "Deaccessioned At",
            "Disposal Proceeds",
        )

        csv_text = export_library_csv()
        parsed = list(csv.DictReader(io.StringIO(csv_text)))
        assert parsed[0]["Original Language"] == "Japanese"
        assert parsed[0]["Country"] == "Japan"

        json_data = json.loads(export_library_json())
        assert json_data["reads"][0]["original_language"] == "Japanese"
        assert json_data["reads"][0]["country"] == "Japan"

        md_bytes = export_library_markdown_zip()
        with zipfile.ZipFile(io.BytesIO(md_bytes), "r") as zf:
            read_files = [n for n in zf.namelist() if n.startswith("reads/")]
            assert read_files
            md_content = zf.read(read_files[0]).decode("utf-8")
            assert 'original_language: "Japanese"' in md_content
            assert 'country: "Japan"' in md_content


def test_merge_keeps_language_and_country_from_absorbed_read(isolated_db):
    with connect() as con:
        keeper = con.execute(
            "INSERT INTO reads (title, author, source, country) "
            "VALUES ('Dune', 'F. Herbert', 'manual', 'France')"
        ).lastrowid
        absorbed = con.execute(
            "INSERT INTO reads (title, author, source, original_language, country) "
            "VALUES ('Dune: A Novel', 'F. Herbert', 'manual', 'Japanese', 'Japan')"
        ).lastrowid

    response = TestClient(app).post(
        "/api/reading-history/merge",
        json={"keeper_id": keeper, "absorbed_ids": [absorbed]},
        headers=authenticated_headers(),
    )

    assert response.status_code == 200
    merged = response.json()["merged"]
    assert (merged["original_language"], merged["country"]) == ("Japanese", "France")


@pytest.mark.parametrize(
    ("target", "status"),
    [("shortlist", "saved"), ("shortlist", "hidden"), ("discover", "hidden")],
)
def test_delete_read_carries_language_and_country_to_candidate(
    isolated_db, target, status
):
    with connect() as con:
        candidate_id = _insert_candidate(
            con, title="Kokoro", author="Soseki", status=status
        )
        read_id = con.execute(
            "INSERT INTO reads (title, author, source, original_language, country) "
            "VALUES ('Kokoro', 'Soseki', 'manual', 'Japanese', 'Japan')"
        ).lastrowid

    response = TestClient(app).delete(
        f"/api/reading-history/{read_id}?target_status={target}",
        headers=authenticated_headers(),
    )

    assert response.status_code == 200
    with connect() as con:
        row = con.execute(
            "SELECT original_language, country FROM candidates WHERE id = ?",
            (candidate_id,),
        ).fetchone()
    assert (row["original_language"], row["country"]) == ("Japanese", "Japan")


def test_csv_edition_language_column_is_not_the_original_language():
    assert parse_csv_original_language({"Language": "fre"}) is None


def test_matches_recommendation_filter_country_familiarity():
    japan_item = {"title": "Snow Country", "author": "Yasunari Kawabata", "country": "JP"}
    poland_item = {"title": "Flights", "author": "Olga Tokarczuk", "country": "Poland"}
    missing_country_item = {"title": "No Country", "author": "Author A", "country": None}
    unknown_country_item = {"title": "Unknown Country", "author": "Author B", "country": "Unknown"}

    assert not _matches_recommendation_filter(
        japan_item,
        country_familiarity="new_countries",
        read_countries={"Japan"},
    )
    assert _matches_recommendation_filter(
        poland_item,
        country_familiarity="new_countries",
        read_countries={"Japan"},
    )
    assert _matches_recommendation_filter(
        japan_item,
        country_familiarity="read_countries",
        read_countries={"jp"},
    )
    assert not _matches_recommendation_filter(
        poland_item,
        country_familiarity="read_countries",
        read_countries={"Japan"},
    )
    # Candidates without a valid normalized country are excluded for both modes
    for mode in ("new_countries", "read_countries"):
        assert not _matches_recommendation_filter(
            missing_country_item,
            country_familiarity=mode,
            read_countries={"Japan"},
        )
        assert not _matches_recommendation_filter(
            unknown_country_item,
            country_familiarity=mode,
            read_countries={"Japan"},
        )
    # Empty read history: every candidate with a valid country matches new_countries
    assert _matches_recommendation_filter(
        japan_item,
        country_familiarity="new_countries",
        read_countries=set(),
    )
    assert not _matches_recommendation_filter(
        japan_item,
        country_familiarity="read_countries",
        read_countries=set(),
    )
    # "all" allows everything including missing country
    assert _matches_recommendation_filter(
        missing_country_item,
        country_familiarity="all",
        read_countries={"Japan"},
    )


def test_recommendations_endpoint_country_familiarity_filters_and_validates(isolated_db):
    with connect() as con:
        # Read from Japan (normalized from ISO code) and an excluded read from Italy
        con.execute(
            "INSERT INTO reads (title, author, rating, source, country) "
            "VALUES ('Kokoro', 'Natsume Soseki', 5, 'manual', 'JP')"
        )
        con.execute(
            "INSERT INTO reads (title, author, rating, source, country, exclude_from_recommendations) "
            "VALUES ('Invisible Cities', 'Italo Calvino', 5, 'manual', 'Italy', 1)"
        )
        _insert_candidate(
            con,
            title="The Memory Police",
            author="Yoko Ogawa",
            translator="Stephen Snyder",
            original_language="Japanese",
            country="Japan",
        )
        _insert_candidate(
            con,
            title="My Brilliant Friend",
            author="Elena Ferrante",
            translator="Ann Goldstein",
            original_language="Italian",
            country="IT",
        )
        _insert_candidate(
            con,
            title="Drive Your Plow",
            author="Olga Tokarczuk",
            translator="Antonia Lloyd-Jones",
            original_language="Polish",
            country="Poland",
        )
        _insert_candidate(
            con,
            title="Untagged Book",
            author="Mystery Author",
            translator=None,
            original_language="English",
            country=None,
        )
        _insert_candidate(
            con,
            title="Shortlist Senegal Book",
            author="Mariama Ba",
            status="saved",
            translator="Modupe Bode-Thomas",
            original_language="French",
            country="Senegal",
        )

    client = TestClient(app)
    headers = authenticated_headers()

    new_res = client.get(
        "/api/recommendations",
        params={"status": "recommended", "country_familiarity": "new_countries"},
        headers=headers,
    )
    assert new_res.status_code == 200
    assert {item["title"] for item in new_res.json()} == {"Drive Your Plow"}

    read_res = client.get(
        "/api/recommendations",
        params={"status": "recommended", "country_familiarity": "read_countries"},
        headers=headers,
    )
    assert read_res.status_code == 200
    assert {item["title"] for item in read_res.json()} == {
        "The Memory Police",
        "My Brilliant Friend",
    }

    all_res = client.get(
        "/api/recommendations",
        params={"status": "recommended", "country_familiarity": "all"},
        headers=headers,
    )
    assert all_res.status_code == 200
    assert {item["title"] for item in all_res.json()} == {
        "The Memory Police",
        "My Brilliant Friend",
        "Drive Your Plow",
        "Untagged Book",
    }

    # Shortlist (saved) respects country_familiarity and combined translated_only
    saved_res = client.get(
        "/api/recommendations",
        params={
            "status": "saved",
            "country_familiarity": "new_countries",
            "translated_only": "true",
        },
        headers=headers,
    )
    assert saved_res.status_code == 200
    assert {item["title"] for item in saved_res.json()} == {"Shortlist Senegal Book"}

    # Invalid country_familiarity fails validation cleanly
    invalid_res = client.get(
        "/api/recommendations",
        params={"status": "recommended", "country_familiarity": "favorites"},
        headers=headers,
    )
    assert invalid_res.status_code == 422

