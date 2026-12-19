import csv
import io
import json

import pytest
from fastapi.testclient import TestClient

from afterword_engine import database, digest
from afterword_engine.database import (
    CONTENT_WARNING_MODE_SETTING_KEY,
    CONTENT_WARNING_TERMS_SETTING_KEY,
    add_content_warning_term,
    canonical_content_warning_key,
    connect,
    content_warning_mode,
    content_warning_terms_list,
    initialize,
    matched_content_warnings,
    normalize_content_warning_entry,
    parse_content_warning_terms,
    private_setting,
    remove_content_warning_term,
    set_content_warning_mode,
)
from afterword_engine.library_export import (
    LIBRARY_CSV_HEADERS,
    build_library_export_payload,
    export_library_csv,
)
from afterword_engine.main import _recommendation_rows, app
from auth_helpers import authenticated_headers


def _insert_candidate(
    con,
    *,
    title: str,
    author: str,
    description: str = "",
    status: str = "recommended",
    score: float = 85.0,
    source_id: int = 10,
    genres: str = '["Horror"]',
    content_warnings: str | None = None,
    normalized_key: str | None = None,
    quality_status: str = "accepted",
) -> int:
    key = normalized_key or f"{title.lower()}::{author.lower()}::{status}"
    cur = con.execute(
        """
        INSERT INTO candidates (
            title, author, description, cover_url, source_url, source_id,
            genres, score, explanation, status, normalized_key, content_warnings
        ) VALUES (?, ?, ?, '', '', ?, ?, ?, '["Strong match"]', ?, ?, ?)
        """,
        (
            title,
            author,
            description or f"Synopsis for {title}",
            source_id,
            genres,
            score,
            status,
            key,
            content_warnings,
        ),
    )
    candidate_id = int(cur.lastrowid)
    con.execute(
        """
        INSERT OR REPLACE INTO candidate_quality (
            candidate_id, quality_status, metadata_confidence, flags_json
        ) VALUES (?, ?, 0.9, '[]')
        """,
        (candidate_id, quality_status),
    )
    con.execute(
        "INSERT OR IGNORE INTO candidate_sources (candidate_id, source_id) VALUES (?, ?)",
        (candidate_id, source_id),
    )
    return candidate_id


@pytest.fixture()
def isolated_db(tmp_path, monkeypatch):
    db_path = tmp_path / "afterword.db"
    monkeypatch.setenv("AFTERWORD_DB", str(db_path))
    monkeypatch.setattr(database.settings, "db", str(db_path))
    initialize(seed_demo=False)
    with database.transaction() as con:
        con.execute(
            "INSERT OR REPLACE INTO sources (id, name, url, kind, enabled, is_default) "
            "VALUES (10, 'Test Source', 'https://example.com/books', 'web', 1, 0)"
        )
    return db_path


def test_schema_migration_adds_nullable_content_warnings_columns(isolated_db):
    with connect() as con:
        candidate_cols = {
            row["name"]: row["notnull"]
            for row in con.execute("PRAGMA table_info(candidates)").fetchall()
        }
        read_cols = {
            row["name"]: row["notnull"]
            for row in con.execute("PRAGMA table_info(reads)").fetchall()
        }
    assert "content_warnings" in candidate_cols
    assert candidate_cols["content_warnings"] == 0
    assert "content_warnings" in read_cols
    assert read_cols["content_warnings"] == 0


def test_normalize_parse_and_word_boundary_matching():
    assert canonical_content_warning_key("  Animal   Harm  ") == "animal harm"
    assert normalize_content_warning_entry("  Medical   Trauma ") == {
        "key": "medical trauma",
        "name": "Medical Trauma",
    }
    assert normalize_content_warning_entry("   ,,, ") is None

    parsed = parse_content_warning_terms(
        json.dumps(
            [
                {"key": "ANIMAL HARM", "name": "Animal Harm"},
                {"key": "  animal   harm  ", "name": "animal harm"},
                "war",
                "WAR",
            ]
        )
    )
    assert parsed == [
        {"key": "animal harm", "name": "Animal Harm"},
        {"key": "war", "name": "war"},
    ]

    terms = [
        {"key": "war", "name": "War"},
        {"key": "animal harm", "name": "Animal harm"},
        {"key": "medical trauma", "name": "Medical trauma"},
    ]

    # Word-boundary prevents false positives on "award" or "forward"
    unrelated = {
        "description": "An award-winning novel looking forward to a new era of peace.",
        "genres": ["Science Fiction", "Awards"],
        "content_warnings": None,
    }
    assert matched_content_warnings(unrelated, terms) == []

    # Matches mixed case and extra whitespace in description
    desc_match = {
        "description": "Set during a brutal   WAR  with themes of   ANIMAL\n  HARM.",
        "genres": ["Historical Fiction"],
        "content_warnings": None,
    }
    assert matched_content_warnings(desc_match, terms) == ["War", "Animal harm"]

    # Matches subjects/genres and personal content_warnings note
    subject_and_note_match = {
        "description": "A quiet character study.",
        "genres": ["Medical Trauma", "Contemporary"],
        "content_warnings": "Brief depiction of war in chapter 4.",
    }
    assert matched_content_warnings(subject_and_note_match, terms) == [
        "War",
        "Medical trauma",
    ]


def test_settings_storage_and_api_endpoints(isolated_db):
    assert content_warning_terms_list() == []
    assert content_warning_mode() == "flag"

    entry, updated, added = add_content_warning_term("  Animal   Harm ")
    assert added is True
    assert entry == {"key": "animal harm", "name": "Animal Harm"}
    assert len(updated) == 1
    assert private_setting(CONTENT_WARNING_TERMS_SETTING_KEY)

    _, _, added_again = add_content_warning_term("ANIMAL HARM")
    assert added_again is False

    assert set_content_warning_mode("hide") == "hide"
    assert private_setting(CONTENT_WARNING_MODE_SETTING_KEY) == "hide"
    assert content_warning_mode() == "hide"

    removed_entry, after_remove, removed = remove_content_warning_term("animal harm")
    assert removed is True
    assert removed_entry == {"key": "animal harm", "name": "Animal Harm"}
    assert after_remove == []

    with TestClient(app) as client:
        headers = authenticated_headers()

        add_resp = client.post(
            "/api/settings/content-warnings",
            json={"term": "medical trauma"},
            headers=headers,
        )
        assert add_resp.status_code == 200
        assert add_resp.json()["added"] is True
        assert add_resp.json()["content_warning_terms"] == [
            {"key": "medical trauma", "name": "medical trauma"}
        ]

        mode_resp = client.put(
            "/api/settings/content-warnings/mode",
            json={"mode": "flag"},
            headers=headers,
        )
        assert mode_resp.status_code == 200
        assert mode_resp.json()["content_warning_mode"] == "flag"

        overview_resp = client.get("/api/overview", headers=headers)
        assert overview_resp.status_code == 200
        body = overview_resp.json()["settings"]
        assert body["content_warning_terms"] == [
            {"key": "medical trauma", "name": "medical trauma"}
        ]
        assert body["content_warning_mode"] == "flag"

        rm_resp = client.post(
            "/api/settings/content-warnings/remove",
            json={"key": "medical trauma"},
            headers=headers,
        )
        assert rm_resp.status_code == 200
        assert rm_resp.json()["removed"] is True
        assert rm_resp.json()["content_warning_terms"] == []


def test_discover_and_digest_flag_vs_hide_mode(isolated_db):
    with database.transaction() as con:
        rec_match_id = _insert_candidate(
            con,
            title="Dark Hospital",
            author="Author A",
            description="A tense thriller involving medical trauma in a remote clinic.",
            status="recommended",
            score=92.0,
        )
        rec_clean_id = _insert_candidate(
            con,
            title="Award Forward",
            author="Author B",
            description="An award-winning mystery moving forward without gore.",
            status="recommended",
            score=90.0,
        )
        shortlist_match_id = _insert_candidate(
            con,
            title="Saved Sensitive Book",
            author="Author C",
            description="A literary novel.",
            status="saved",
            score=88.0,
            content_warnings="Contains animal harm in part two.",
        )

    add_content_warning_term("medical trauma")
    add_content_warning_term("animal harm")
    add_content_warning_term("war")
    set_content_warning_mode("flag")

    # Flag mode: Discover retains matching recommended book with matched_content_warnings
    with connect() as con:
        discover_flag = _recommendation_rows(con, statuses=("recommended",), limit=None)
        shortlist_flag = _recommendation_rows(con, statuses=("saved",), limit=None)

    by_id_flag = {row["id"]: row for row in discover_flag}
    assert rec_match_id in by_id_flag
    assert rec_clean_id in by_id_flag
    assert by_id_flag[rec_match_id]["matched_content_warnings"] == ["medical trauma"]
    assert by_id_flag[rec_clean_id]["matched_content_warnings"] == []

    by_id_shortlist = {row["id"]: row for row in shortlist_flag}
    assert shortlist_match_id in by_id_shortlist
    assert matched_content_warnings(
        by_id_shortlist[shortlist_match_id], content_warning_terms_list()
    ) == ["animal harm"]

    # Flag mode in weekly digest: matching candidate is retained with metadata
    digest_flag = digest.digest_preview({"minimum_score": 80, "maximum_books": 10})["items"]
    digest_flag_ids = {item["id"]: item for item in digest_flag}
    assert rec_match_id in digest_flag_ids
    assert digest_flag_ids[rec_match_id]["matched_content_warnings"] == [
        "medical trauma"
    ]
    assert rec_clean_id in digest_flag_ids

    # Hide mode: Discover and weekly digest exclude matching recommended book,
    # while Shortlist book remains visible and never hidden!
    set_content_warning_mode("hide")
    with connect() as con:
        discover_hide = _recommendation_rows(con, statuses=("recommended",), limit=None)
        shortlist_hide = _recommendation_rows(con, statuses=("saved",), limit=None)

    discover_hide_ids = {row["id"] for row in discover_hide}
    assert rec_match_id not in discover_hide_ids
    assert rec_clean_id in discover_hide_ids

    shortlist_hide_by_id = {row["id"]: row for row in shortlist_hide}
    assert shortlist_match_id in shortlist_hide_by_id
    assert matched_content_warnings(
        shortlist_hide_by_id[shortlist_match_id], content_warning_terms_list()
    ) == ["animal harm"]

    digest_hide = digest.digest_preview({"minimum_score": 80, "maximum_books": 10})["items"]
    digest_hide_ids = {item["id"] for item in digest_hide}
    assert rec_match_id not in digest_hide_ids
    assert rec_clean_id in digest_hide_ids


def test_per_book_content_warnings_endpoints_and_library_export(isolated_db):
    with database.transaction() as con:
        cand_id = _insert_candidate(
            con,
            title="Shortlisted Novel",
            author="Author S",
            status="saved",
        )
        cur = con.execute(
            "INSERT INTO reads (title, author, rating, read_at, source) "
            "VALUES ('Finished Book', 'Author R', 4.5, '2025-05-01', 'manual')"
        )
        read_id = int(cur.lastrowid)

    with TestClient(app) as client:
        headers = authenticated_headers()

        # Save content_warnings on candidate (with CSV formula prefix to verify neutralization)
        put_cand = client.put(
            f"/api/recommendations/{cand_id}/content-warnings",
            json={"content_warnings": "  =medical trauma; grief  "},
            headers=headers,
        )
        assert put_cand.status_code == 200
        assert put_cand.json()["content_warnings"] == "=medical trauma; grief"

        # Save content_warnings on read via PUT /api/reading-history/{read_id}
        put_read = client.put(
            f"/api/reading-history/{read_id}",
            json={"content_warnings": "+animal harm in chapter 3"},
            headers=headers,
        )
        assert put_read.status_code == 200
        assert put_read.json()["content_warnings"] == "+animal harm in chapter 3"

        # Verify JSON and CSV library exports include content_warnings with formula neutralization
        payload = build_library_export_payload()
        assert payload["reads"][0]["content_warnings"] == "+animal harm in chapter 3"
        assert payload["shortlist"][0]["content_warnings"] == "=medical trauma; grief"

        csv_text = export_library_csv(payload)
        reader = csv.DictReader(io.StringIO(csv_text))
        assert "Content Warnings" in LIBRARY_CSV_HEADERS
        rows_by_title = {row["Title"]: row for row in reader}
        assert (
            rows_by_title["Finished Book"]["Content Warnings"]
            == "'+animal harm in chapter 3"
        )
        assert (
            rows_by_title["Shortlisted Novel"]["Content Warnings"]
            == "'=medical trauma; grief"
        )

        # Clearing content_warnings on both candidate and read sets NULL
        clear_cand = client.put(
            f"/api/recommendations/{cand_id}/content-warnings",
            json={"content_warnings": ""},
            headers=headers,
        )
        assert clear_cand.status_code == 200
        assert clear_cand.json()["content_warnings"] is None

        clear_read = client.put(
            f"/api/reading-history/{read_id}/content-warnings",
            json={"content_warnings": None},
            headers=headers,
        )
        assert clear_read.status_code == 200
        assert clear_read.json()["content_warnings"] is None


def test_mark_saved_candidate_read_transfers_content_warnings_on_create(isolated_db):
    with database.transaction() as con:
        cand_id = _insert_candidate(
            con,
            title="The Quiet Ward",
            author="M. Ellis",
            status="saved",
            content_warnings="  =medical trauma; grief  ",
        )

    with TestClient(app) as client:
        headers = authenticated_headers()
        mark_resp = client.post(
            f"/api/recommendations/{cand_id}/read",
            json={"rating": 4.5},
            headers=headers,
        )
        assert mark_resp.status_code == 200
        body = mark_resp.json()
        assert body["already_present"] is False
        assert body["content_warnings"] == "=medical trauma; grief"
        read_id = body["read_id"]

        history_resp = client.get("/api/reading-history", headers=headers)
        assert history_resp.status_code == 200
        history_items = {item["id"]: item for item in history_resp.json()}
        assert read_id in history_items
        assert history_items[read_id]["content_warnings"] == "=medical trauma; grief"

        payload = build_library_export_payload()
        reads_by_title = {row["title"]: row for row in payload["reads"]}
        assert (
            reads_by_title["The Quiet Ward"]["content_warnings"]
            == "=medical trauma; grief"
        )

        csv_text = export_library_csv(payload)
        rows = list(csv.DictReader(io.StringIO(csv_text)))
        read_csv_rows = [
            row
            for row in rows
            if row["Status"] == "read" and row["Title"] == "The Quiet Ward"
        ]
        assert len(read_csv_rows) == 1
        assert read_csv_rows[0]["Content Warnings"] == "'=medical trauma; grief"


def test_mark_saved_candidate_read_merges_content_warnings_without_overwriting_existing_read(
    isolated_db,
):
    with database.transaction() as con:
        # Case 1: Existing read has no content_warnings; candidate note should merge in
        cur_empty = con.execute(
            "INSERT INTO reads (title, author, rating, read_at, source, content_warnings) "
            "VALUES ('Winter Crossing', 'A. Novak', 4.0, '2025-02-01', 'manual', NULL)"
        )
        read_empty_id = int(cur_empty.lastrowid)
        cand_fill_id = _insert_candidate(
            con,
            title="Winter Crossing",
            author="A. Novak",
            status="saved",
            content_warnings="Animal harm in chapter 2",
        )

        # Case 2: Existing read already has content_warnings; candidate note must NOT overwrite it
        cur_existing = con.execute(
            "INSERT INTO reads (title, author, rating, read_at, source, content_warnings) "
            "VALUES ('Salt and Glass', 'R. Cho', 5.0, '2025-03-10', 'manual', 'Existing read warning')"
        )
        read_existing_id = int(cur_existing.lastrowid)
        cand_preserve_id = _insert_candidate(
            con,
            title="Salt and Glass",
            author="R. Cho",
            status="saved",
            content_warnings="Candidate warning that should not overwrite",
        )

        # Case 3: Sibling shortlisted candidate carries a note when primary candidate has none
        cand_primary_id = _insert_candidate(
            con,
            title="Glass Harbor",
            author="E. Vance",
            status="recommended",
            content_warnings=None,
            normalized_key="glass harbor::e. vance::recommended",
        )
        _insert_candidate(
            con,
            title="Glass Harbor",
            author="E. Vance",
            status="saved",
            content_warnings="Sibling shortlist warning",
            normalized_key="glass harbor::e. vance::saved",
        )

    with TestClient(app) as client:
        headers = authenticated_headers()

        # Case 1: merge into empty existing read
        resp_fill = client.post(
            f"/api/recommendations/{cand_fill_id}/read",
            json={},
            headers=headers,
        )
        assert resp_fill.status_code == 200
        body_fill = resp_fill.json()
        assert body_fill["already_present"] is True
        assert body_fill["read_id"] == read_empty_id
        assert body_fill["content_warnings"] == "Animal harm in chapter 2"

        # Case 2: preserve existing read note without overwriting
        resp_preserve = client.post(
            f"/api/recommendations/{cand_preserve_id}/read",
            json={},
            headers=headers,
        )
        assert resp_preserve.status_code == 200
        body_preserve = resp_preserve.json()
        assert body_preserve["already_present"] is True
        assert body_preserve["read_id"] == read_existing_id
        assert body_preserve["content_warnings"] == "Existing read warning"

        # Case 3: sibling shortlist candidate note transfers on transition
        resp_sibling = client.post(
            f"/api/recommendations/{cand_primary_id}/read",
            json={"rating": 4.0},
            headers=headers,
        )
        assert resp_sibling.status_code == 200
        body_sibling = resp_sibling.json()
        assert body_sibling["content_warnings"] == "Sibling shortlist warning"
        read_sibling_id = body_sibling["read_id"]

        # Verify all three are visible in Reading History
        history_resp = client.get("/api/reading-history", headers=headers)
        assert history_resp.status_code == 200
        history_by_id = {item["id"]: item for item in history_resp.json()}
        assert (
            history_by_id[read_empty_id]["content_warnings"]
            == "Animal harm in chapter 2"
        )
        assert (
            history_by_id[read_existing_id]["content_warnings"]
            == "Existing read warning"
        )
        assert (
            history_by_id[read_sibling_id]["content_warnings"]
            == "Sibling shortlist warning"
        )

        # Verify JSON and CSV exports include all three preserved read notes
        payload = build_library_export_payload()
        reads_by_title = {row["title"]: row for row in payload["reads"]}
        assert (
            reads_by_title["Winter Crossing"]["content_warnings"]
            == "Animal harm in chapter 2"
        )
        assert (
            reads_by_title["Salt and Glass"]["content_warnings"]
            == "Existing read warning"
        )
        assert (
            reads_by_title["Glass Harbor"]["content_warnings"]
            == "Sibling shortlist warning"
        )

        csv_text = export_library_csv(payload)
        read_csv_by_title = {
            row["Title"]: row
            for row in csv.DictReader(io.StringIO(csv_text))
            if row["Status"] == "read"
        }
        assert (
            read_csv_by_title["Winter Crossing"]["Content Warnings"]
            == "Animal harm in chapter 2"
        )
        assert (
            read_csv_by_title["Salt and Glass"]["Content Warnings"]
            == "Existing read warning"
        )
        assert (
            read_csv_by_title["Glass Harbor"]["Content Warnings"]
            == "Sibling shortlist warning"
        )

