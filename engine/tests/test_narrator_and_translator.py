from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from afterword_engine import database
from afterword_engine.database import (
    CONTENT_WARNINGS_MIGRATION_VERSION,
    NARRATOR_TRANSLATOR_MIGRATION_VERSION,
    connect,
    initialize,
)
from afterword_engine.ingestion import import_csv, preview_csv
from afterword_engine.main import app
from afterword_engine.recommendation_filters import _matches_recommendation_filter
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
    narrator: str | None = None,
    translator: str | None = None,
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
            genres, score, explanation, status, normalized_key, narrator, translator
        ) VALUES (?, ?, 'A synopsis', '', '', ?, '["Speculative"]', ?, '["Match"]', ?, ?, ?, ?)
        """,
        (title, author, source_id, score, status, key, narrator, translator),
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


def test_migration_64_adds_nullable_narrator_and_translator_on_fresh_and_upgraded_dbs(
    tmp_path, monkeypatch
):
    db_path = tmp_path / "upgrade.db"
    monkeypatch.setenv("AFTERWORD_DB", str(db_path))
    monkeypatch.setattr(database.settings, "db", str(db_path))

    # First initialize through migration 63 only, then upgrade to latest.
    monkeypatch.setattr(
        database,
        "MIGRATIONS",
        [m for m in database.MIGRATIONS if m[0] <= CONTENT_WARNINGS_MIGRATION_VERSION],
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
        assert "narrator" not in reads_cols_before
        assert "translator" not in reads_cols_before
        assert "narrator" not in cand_cols_before
        assert "translator" not in cand_cols_before

        con.execute(
            "INSERT INTO reads (title, author, source) "
            "VALUES ('Legacy Read', 'A. Author', 'manual')"
        )
        con.execute(
            "INSERT INTO candidates (title, author, status, normalized_key) "
            "VALUES ('Legacy Candidate', 'B. Author', 'saved', 'legacy candidate::b author')"
        )

    # Restore full migrations and run initialize() to apply migration 64.
    monkeypatch.undo()
    monkeypatch.setenv("AFTERWORD_DB", str(db_path))
    monkeypatch.setattr(database.settings, "db", str(db_path))
    initialize(seed_demo=False)

    with connect() as con:
        applied_versions = {
            int(row["version"])
            for row in con.execute("SELECT version FROM schema_migrations").fetchall()
        }
        assert NARRATOR_TRANSLATOR_MIGRATION_VERSION in applied_versions
        assert max(applied_versions) >= NARRATOR_TRANSLATOR_MIGRATION_VERSION

        read_row = con.execute(
            "SELECT narrator, translator FROM reads WHERE title = 'Legacy Read'"
        ).fetchone()
        assert read_row["narrator"] is None
        assert read_row["translator"] is None

        cand_row = con.execute(
            "SELECT narrator, translator FROM candidates WHERE title = 'Legacy Candidate'"
        ).fetchone()
        assert cand_row["narrator"] is None
        assert cand_row["translator"] is None


def test_storygraph_csv_extracts_narrator_and_translator_roles(isolated_db):
    with connect() as con:
        _insert_candidate(
            con,
            title="Gideon the Ninth",
            author="Tamsyn Muir",
            status="saved",
            normalized_key="gideon the ninth::tamsyn muir",
        )

    storygraph_csv = (
        "Title,Authors,Contributors,ISBN/UID,Format,Read Status,Last Date Read,Star Rating\n"
        '"The Three-Body Problem","Cixin Liu","Ken Liu (translator), Luke Daniels (narrator), Luke Daniels (reader)","9780765382030","audiobook","read","2026/01/15","5.0"\n'
        '"Gideon the Ninth","Tamsyn Muir, Moira Quirk (performer)","Moira Quirk (narrator), Jane Doe (illustrator)","9781250313195","audiobook","to-read","",""\n'
    ).encode("utf-8")

    preview = preview_csv(storygraph_csv)
    assert preview["ready_to_import"] == 1
    assert preview["items"][0]["narrator"] == "Luke Daniels"
    assert preview["items"][0]["translator"] == "Ken Liu"

    result = import_csv(storygraph_csv, include_shelves=True)
    assert result["imported"] == 1
    assert sum(result["shelves"].values()) == 1

    with connect() as con:
        read_row = con.execute(
            "SELECT title, author, additional_authors, narrator, translator "
            "FROM reads WHERE title = 'The Three-Body Problem'"
        ).fetchone()
        assert read_row["author"] == "Cixin Liu"
        assert read_row["narrator"] == "Luke Daniels"
        assert read_row["translator"] == "Ken Liu"

        cand_row = con.execute(
            "SELECT title, author, narrator, translator "
            "FROM candidates WHERE title = 'Gideon the Ninth'"
        ).fetchone()
        assert cand_row["author"] == "Tamsyn Muir"
        assert cand_row["narrator"] == "Moira Quirk"
        assert cand_row["translator"] is None


def test_librarything_and_bookward_csv_import_and_merge_fill_preserves_existing(
    isolated_db,
):
    librarything_tsv = (
        "Title\tAuthor\tOther Authors\tISBNs\tCollections\tRating\tDate Read\n"
        "Solaris\tLem, Stanisław\tKilmartin, Joanna (translator); Cox, Steve (translator); Vance, Simon (narrator)\t9780156027601\tRead\t5\t2026-02-01\n"
    ).encode("utf-8")

    result = import_csv(librarything_tsv)
    assert result["imported"] == 1

    with connect() as con:
        row = con.execute(
            "SELECT author, narrator, translator FROM reads WHERE title = 'Solaris'"
        ).fetchone()
        assert row["author"] == "Stanisław Lem"
        assert row["narrator"] == "Simon Vance"
        assert row["translator"] == "Joanna Kilmartin, Steve Cox"

        # User edits narrator manually; a re-import with different narrator must not overwrite it.
        con.execute(
            "UPDATE reads SET narrator = 'Custom Narrator', translator = NULL WHERE title = 'Solaris'"
        )

    bookward_reimport_csv = (
        "Title,Author,Narrator,Translator,Exclusive Shelf,My Rating,Date Read\n"
        '"Solaris","Stanisław Lem","Different Narrator","Bill Johnston","read","5","2026-02-01"\n'
    ).encode("utf-8")

    import_csv(bookward_reimport_csv)
    with connect() as con:
        row = con.execute(
            "SELECT narrator, translator FROM reads WHERE title = 'Solaris'"
        ).fetchone()
        # Non-empty existing narrator preserved; empty translator filled from re-import.
        assert row["narrator"] == "Custom Narrator"
        assert row["translator"] == "Bill Johnston"


def test_api_put_read_and_candidate_metadata_and_mark_read_no_rescore(isolated_db):
    headers = authenticated_headers()
    with connect() as con:
        read_id = int(
            con.execute(
                "INSERT INTO reads (title, author, rating, source) "
                "VALUES ('Piranesi', 'Susanna Clarke', 5, 'manual')"
            ).lastrowid
        )
        cand_id = _insert_candidate(
            con,
            title="The Master and Margarita",
            author="Mikhail Bulgakov",
            status="saved",
            narrator="Julian Rhind-Tutt",
            translator="Richard Pevear, Larissa Volokhonsky",
        )

    with TestClient(app) as client:
        # 1. PUT /api/reading-history/{id} sets narrator & translator without rescoring.
        res = client.put(
            f"/api/reading-history/{read_id}",
            json={"narrator": "  Chiwetel   Ejiofor ", "translator": "  "},
            headers=headers,
        )
        assert res.status_code == 200
        body = res.json()
        assert body["narrator"] == "Chiwetel Ejiofor"
        assert body["translator"] is None
        assert body["job_id"] is None

        # Omitted narrator preserves stored value; translator can be set independently.
        res2 = client.put(
            f"/api/reading-history/{read_id}",
            json={"translator": "Some Translator"},
            headers=headers,
        )
        assert res2.status_code == 200
        assert res2.json()["narrator"] == "Chiwetel Ejiofor"
        assert res2.json()["translator"] == "Some Translator"
        assert res2.json()["job_id"] is None

        # Blank string clears translator back to None.
        res3 = client.put(
            f"/api/reading-history/{read_id}",
            json={"translator": ""},
            headers=headers,
        )
        assert res3.status_code == 200
        assert res3.json()["narrator"] == "Chiwetel Ejiofor"
        assert res3.json()["translator"] is None

        # GET /api/reading-history projects narrator and translator.
        hist = client.get("/api/reading-history", headers=headers)
        assert hist.status_code == 200
        read_item = next(item for item in hist.json() if item["id"] == read_id)
        assert read_item["narrator"] == "Chiwetel Ejiofor"
        assert read_item["translator"] is None

        # 2. PUT /api/recommendations/{id}/metadata updates narrator/translator without rescoring.
        meta_res = client.put(
            f"/api/recommendations/{cand_id}/metadata",
            json={"narrator": "New Narrator"},
            headers=headers,
        )
        assert meta_res.status_code == 200
        meta_body = meta_res.json()
        assert meta_body["narrator"] == "New Narrator"
        assert meta_body["translator"] == "Richard Pevear, Larissa Volokhonsky"
        assert meta_body["job_id"] is None

        # Clear narrator with null.
        meta_clear = client.put(
            f"/api/recommendations/{cand_id}/metadata",
            json={"narrator": None},
            headers=headers,
        )
        assert meta_clear.status_code == 200
        assert meta_clear.json()["narrator"] is None
        assert meta_clear.json()["translator"] == "Richard Pevear, Larissa Volokhonsky"

        # 3. POST /api/recommendations/{id}/read copies candidate narrator/translator (with optional override).
        mark_res = client.post(
            f"/api/recommendations/{cand_id}/read",
            json={"rating": 5, "narrator": "Marked Narrator"},
            headers=headers,
        )
        assert mark_res.status_code == 200
        mark_body = mark_res.json()
        assert mark_body["narrator"] == "Marked Narrator"
        assert mark_body["translator"] == "Richard Pevear, Larissa Volokhonsky"


def test_recommendation_search_and_narrator_translator_filters(isolated_db):
    headers = authenticated_headers()
    with connect() as con:
        _insert_candidate(
            con,
            title="The Three-Body Problem",
            author="Cixin Liu",
            status="saved",
            narrator="Luke Daniels",
            translator="Ken Liu",
        )
        _insert_candidate(
            con,
            title="Gideon the Ninth",
            author="Tamsyn Muir",
            status="saved",
            narrator="Moira Quirk",
            translator=None,
        )

    # Unit check on _matches_recommendation_filter
    sample = {
        "title": "The Three-Body Problem",
        "author": "Cixin Liu",
        "narrator": "Luke Daniels",
        "translator": "Ken Liu",
        "genres": ["Sci-Fi"],
        "description": "",
        "status": "saved",
    }
    assert _matches_recommendation_filter(sample, search="luke daniels") is True
    assert _matches_recommendation_filter(sample, search="ken liu") is True
    assert _matches_recommendation_filter(sample, narrator="DANIELS") is True
    assert _matches_recommendation_filter(sample, narrator="quirk") is False
    assert _matches_recommendation_filter(sample, translator="ken") is True
    assert _matches_recommendation_filter(sample, translator="volokhonsky") is False

    # End-to-end GET /api/recommendations query filters
    with TestClient(app) as client:
        by_search = client.get(
            "/api/recommendations?status=saved&search=moira+quirk",
            headers=headers,
        )
        assert by_search.status_code == 200
        assert [b["title"] for b in by_search.json()] == ["Gideon the Ninth"]

        by_narrator = client.get(
            "/api/recommendations?status=saved&narrator=luke+daniels",
            headers=headers,
        )
        assert by_narrator.status_code == 200
        assert [b["title"] for b in by_narrator.json()] == ["The Three-Body Problem"]

        by_translator = client.get(
            "/api/recommendations?status=saved&translator=KEN+LIU",
            headers=headers,
        )
        assert by_translator.status_code == 200
        assert [b["title"] for b in by_translator.json()] == ["The Three-Body Problem"]
