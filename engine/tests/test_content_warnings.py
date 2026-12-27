import csv
import io
import json

import pytest
from fastapi.testclient import TestClient

from afterword_engine import database, digest
from afterword_engine.database import (
    BOOK_QUOTES_MIGRATION_VERSION,
    CONTENT_WARNING_MODE_SETTING_KEY,
    CONTENT_WARNING_TERMS_SETTING_KEY,
    CONTENT_WARNINGS_MIGRATION_VERSION,
    add_content_warning_term,
    canonical_content_warning_key,
    connect,
    content_warning_mode,
    content_warning_terms_list,
    initialize,
    matched_content_warnings,
    merge_content_warnings_notes,
    normalize_content_warning_entry,
    parse_content_warning_terms,
    private_setting,
    remove_content_warning_term,
    set_content_warning_mode,
)
from afterword_engine.ingestion import transition_matching_shortlist_candidates_to_read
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
    assert BOOK_QUOTES_MIGRATION_VERSION == 58
    assert CONTENT_WARNINGS_MIGRATION_VERSION == 63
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
    assert by_id_shortlist[shortlist_match_id]["matched_content_warnings"] == [
        "animal harm"
    ]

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
    assert shortlist_hide_by_id[shortlist_match_id]["matched_content_warnings"] == [
        "animal harm"
    ]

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


def test_merge_content_warnings_notes_preserves_distinct_and_deduplicates():
    assert merge_content_warnings_notes(None, "   ", "") is None
    assert (
        merge_content_warnings_notes(
            "Existing read warning",
            "Candidate warning",
        )
        == "Existing read warning\nCandidate warning"
    )
    assert (
        merge_content_warnings_notes(
            "Animal harm",
            "  animal   harm  ",
            "Medical trauma",
            "Animal harm\nMedical trauma",
            "Grief",
        )
        == "Animal harm\nMedical trauma\nGrief"
    )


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

        # Case 2: Existing read and candidate both have distinct notes -> preserve BOTH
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
            content_warnings="Candidate warning from shortlist",
        )

        # Case 3: Existing read and candidate have identical notes (case/whitespace diff) -> deduplicate
        cur_dedupe = con.execute(
            "INSERT INTO reads (title, author, rating, read_at, source, content_warnings) "
            "VALUES ('Amber Tide', 'M. Park', 4.5, '2025-03-15', 'manual', 'Medical trauma')"
        )
        read_dedupe_id = int(cur_dedupe.lastrowid)
        cand_dedupe_id = _insert_candidate(
            con,
            title="Amber Tide",
            author="M. Park",
            status="saved",
            content_warnings="  medical   trauma  ",
        )

        # Case 4: Multiple sibling shortlisted candidates carry distinct + duplicate notes
        cand_primary_id = _insert_candidate(
            con,
            title="Glass Harbor",
            author="E. Vance",
            status="recommended",
            content_warnings="Primary candidate note",
            normalized_key="glass harbor::e. vance::recommended",
        )
        sibling_id = _insert_candidate(
            con,
            title="Glass Harbor",
            author="E. Vance",
            status="saved",
            content_warnings="Sibling shortlist warning 1",
            normalized_key="glass harbor::e. vance::saved-1",
        )
        list_id = con.execute("INSERT INTO custom_lists(name) VALUES('Shelf')").lastrowid
        con.execute(
            "INSERT INTO custom_list_items(list_id,candidate_id,position,note) VALUES(?,?,1,'Keep')",
            (list_id, sibling_id),
        )
        con.execute(
            "INSERT INTO book_loans(candidate_id,direction,counterparty,loaned_at,note) "
            "VALUES(?,'lent','Friend','2026-01-01','Loan note')",
            (sibling_id,),
        )
        _insert_candidate(
            con,
            title="Glass Harbor",
            author="E. Vance",
            status="imported",
            content_warnings="Sibling shortlist warning 1",
            normalized_key="glass harbor::e. vance::imported-dup",
        )
        _insert_candidate(
            con,
            title="Glass Harbor",
            author="E. Vance",
            status="saved",
            content_warnings="Sibling shortlist warning 2",
            normalized_key="glass harbor::e. vance::saved-2",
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

        # Case 2: preserve both distinct notes in order
        resp_preserve = client.post(
            f"/api/recommendations/{cand_preserve_id}/read",
            json={},
            headers=headers,
        )
        assert resp_preserve.status_code == 200
        body_preserve = resp_preserve.json()
        assert body_preserve["already_present"] is True
        assert body_preserve["read_id"] == read_existing_id
        assert (
            body_preserve["content_warnings"]
            == "Existing read warning\nCandidate warning from shortlist"
        )

        # Case 3: deduplicate identical notes
        resp_dedupe = client.post(
            f"/api/recommendations/{cand_dedupe_id}/read",
            json={},
            headers=headers,
        )
        assert resp_dedupe.status_code == 200
        body_dedupe = resp_dedupe.json()
        assert body_dedupe["already_present"] is True
        assert body_dedupe["read_id"] == read_dedupe_id
        assert body_dedupe["content_warnings"] == "Medical trauma"

        # Case 4: primary + multiple sibling shortlist candidates preserve all distinct notes and deduplicate
        resp_sibling = client.post(
            f"/api/recommendations/{cand_primary_id}/read",
            json={"rating": 4.0},
            headers=headers,
        )
        assert resp_sibling.status_code == 200
        body_sibling = resp_sibling.json()
        expected_glass_harbor = (
            "Primary candidate note\n"
            "Sibling shortlist warning 1\n"
            "Sibling shortlist warning 2"
        )
        assert body_sibling["content_warnings"] == expected_glass_harbor
        read_sibling_id = body_sibling["read_id"]
        with connect() as con:
            assert con.execute(
                "SELECT note FROM custom_list_items WHERE read_id=? AND list_id=?",
                (read_sibling_id, list_id),
            ).fetchone()[0] == "Keep"
            assert con.execute(
                "SELECT note FROM book_loans WHERE read_id=? AND candidate_id=?",
                (read_sibling_id, sibling_id),
            ).fetchone()[0] == "Loan note"

        # Verify all four are visible in Reading History
        history_resp = client.get("/api/reading-history", headers=headers)
        assert history_resp.status_code == 200
        history_by_id = {item["id"]: item for item in history_resp.json()}
        assert (
            history_by_id[read_empty_id]["content_warnings"]
            == "Animal harm in chapter 2"
        )
        assert (
            history_by_id[read_existing_id]["content_warnings"]
            == "Existing read warning\nCandidate warning from shortlist"
        )
        assert history_by_id[read_dedupe_id]["content_warnings"] == "Medical trauma"
        assert (
            history_by_id[read_sibling_id]["content_warnings"] == expected_glass_harbor
        )

        # Verify JSON and CSV exports include both distinct texts
        payload = build_library_export_payload()
        reads_by_title = {row["title"]: row for row in payload["reads"]}
        assert (
            reads_by_title["Winter Crossing"]["content_warnings"]
            == "Animal harm in chapter 2"
        )
        assert (
            reads_by_title["Salt and Glass"]["content_warnings"]
            == "Existing read warning\nCandidate warning from shortlist"
        )
        assert reads_by_title["Amber Tide"]["content_warnings"] == "Medical trauma"
        assert (
            reads_by_title["Glass Harbor"]["content_warnings"] == expected_glass_harbor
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
            == "Existing read warning\nCandidate warning from shortlist"
        )
        assert read_csv_by_title["Amber Tide"]["Content Warnings"] == "Medical trauma"
        assert (
            read_csv_by_title["Glass Harbor"]["Content Warnings"]
            == expected_glass_harbor
        )


def test_ingestion_shortlist_transition_preserves_distinct_notes_and_deduplicates(
    isolated_db,
):
    with database.transaction() as con:
        cur = con.execute(
            "INSERT INTO reads (title, author, rating, read_at, source, content_warnings) "
            "VALUES ('Northbound', 'S. Lind', 4.0, '2025-04-01', 'goodreads', 'Existing import note')"
        )
        read_id = int(cur.lastrowid)
        _insert_candidate(
            con,
            title="Northbound",
            author="S. Lind",
            status="saved",
            content_warnings="First shortlist warning",
            normalized_key="northbound::s. lind::saved-1",
        )
        _insert_candidate(
            con,
            title="Northbound",
            author="S. Lind",
            status="imported",
            content_warnings="existing import note",
            normalized_key="northbound::s. lind::imported-dup-existing",
        )
        _insert_candidate(
            con,
            title="Northbound",
            author="S. Lind",
            status="saved",
            content_warnings="Second shortlist warning",
            normalized_key="northbound::s. lind::saved-2",
        )
        _insert_candidate(
            con,
            title="Northbound",
            author="S. Lind",
            status="imported",
            content_warnings="  First   shortlist warning ",
            normalized_key="northbound::s. lind::imported-dup-first",
        )

        transitioned = transition_matching_shortlist_candidates_to_read(
            con,
            [{"read_id": read_id, "title": "Northbound", "author": "S. Lind"}],
        )
        assert len(transitioned) == 4

    expected_note = (
        "Existing import note\nFirst shortlist warning\nSecond shortlist warning"
    )
    with TestClient(app) as client:
        headers = authenticated_headers()
        history_resp = client.get("/api/reading-history", headers=headers)
        assert history_resp.status_code == 200
        history_by_id = {item["id"]: item for item in history_resp.json()}
        assert history_by_id[read_id]["content_warnings"] == expected_note

    payload = build_library_export_payload()
    reads_by_title = {row["title"]: row for row in payload["reads"]}
    assert reads_by_title["Northbound"]["content_warnings"] == expected_note

    csv_text = export_library_csv(payload)
    read_csv_by_title = {
        row["Title"]: row
        for row in csv.DictReader(io.StringIO(csv_text))
        if row["Status"] == "read"
    }
    assert read_csv_by_title["Northbound"]["Content Warnings"] == expected_note


def test_shortlist_saved_and_imported_api_populate_matched_content_warnings(
    isolated_db,
):
    with database.transaction() as con:
        saved_match_id = _insert_candidate(
            con,
            title="Saved Clinic",
            author="Author One",
            description="A gripping medical trauma story.",
            status="saved",
            score=91.0,
        )
        saved_clean_id = _insert_candidate(
            con,
            title="Saved Meadow",
            author="Author Two",
            description="A gentle coastal drama.",
            status="saved",
            score=89.0,
        )
        imported_match_id = _insert_candidate(
            con,
            title="Imported Shelter",
            author="Author Three",
            description="An imported suspense novel.",
            status="imported",
            score=87.0,
            content_warnings="Contains animal harm in chapter 2.",
        )
        imported_clean_id = _insert_candidate(
            con,
            title="Imported Harbor",
            author="Author Four",
            description="A quiet sailing memoir.",
            status="imported",
            score=84.0,
        )

    add_content_warning_term("medical trauma")
    add_content_warning_term("animal harm")

    for mode in ("flag", "hide"):
        set_content_warning_mode(mode)

        with connect() as con:
            imported_rows = _recommendation_rows(
                con,
                statuses=("imported",),
                limit=None,
                include_imported=True,
            )
        imported_by_id = {row["id"]: row for row in imported_rows}
        assert imported_by_id[imported_match_id]["matched_content_warnings"] == [
            "animal harm"
        ]
        assert imported_by_id[imported_clean_id]["matched_content_warnings"] == []

        with TestClient(app) as client:
            headers = authenticated_headers()

            saved_resp = client.get(
                "/api/recommendations",
                params={"status": "saved"},
                headers=headers,
            )
            assert saved_resp.status_code == 200
            saved_by_id = {row["id"]: row for row in saved_resp.json()}
            assert saved_by_id[saved_match_id]["matched_content_warnings"] == [
                "medical trauma"
            ]
            assert saved_by_id[saved_clean_id]["matched_content_warnings"] == []
            assert saved_by_id[imported_match_id]["matched_content_warnings"] == [
                "animal harm"
            ]
            assert saved_by_id[imported_clean_id]["matched_content_warnings"] == []

            imported_resp = client.get(
                "/api/recommendations",
                params={"status": "imported"},
                headers=headers,
            )
            assert imported_resp.status_code == 200
            imported_api_by_id = {row["id"]: row for row in imported_resp.json()}
            assert set(imported_api_by_id) == {imported_match_id, imported_clean_id}
            assert imported_api_by_id[imported_match_id]["matched_content_warnings"] == [
                "animal harm"
            ]
            assert imported_api_by_id[imported_clean_id]["matched_content_warnings"] == []

            overview_resp = client.get(
                "/api/overview",
                params={"view": "saved"},
                headers=headers,
            )
            assert overview_resp.status_code == 200
            overview_by_id = {
                row["id"]: row for row in overview_resp.json()["recommendations"]
            }
            assert overview_by_id[saved_match_id]["matched_content_warnings"] == [
                "medical trauma"
            ]
            assert overview_by_id[imported_match_id]["matched_content_warnings"] == [
                "animal harm"
            ]
            assert overview_by_id[saved_clean_id]["matched_content_warnings"] == []


def test_digest_formatters_include_matched_content_warnings():
    config = {"app_url": "https://bookward.example", "webhook_format": "json"}
    items = [
        {
            "id": 101,
            "title": "Dark Hospital",
            "author": "Author A",
            "score": 92.4,
            "explanation": ["Matches your taste"],
            "source_name": "Test Source",
            "release_date": "2026-06-01",
            "genres": ["Thriller"],
            "matched_content_warnings": ["medical trauma", "animal harm"],
        },
        {
            "id": 102,
            "title": "Quiet Harbor",
            "author": "Author B",
            "score": 88.0,
            "explanation": ["Matches your taste"],
            "source_name": "Test Source",
            "release_date": "2026-06-15",
            "genres": ["Fiction"],
            "matched_content_warnings": [],
        },
    ]

    text = digest._lines(items, config, "2026-W24")
    book_lines = [line for line in text.splitlines() if line.startswith("• ")]
    assert len(book_lines) == 2
    assert "[Content warnings: medical trauma, animal harm]" in book_lines[0]
    assert "Content warnings" not in book_lines[1]

    discord_payload = digest._discord_payload(items, config, "2026-W24")
    assert discord_payload["allowed_mentions"] == {"parse": []}
    assert "[Content warnings: medical trauma, animal harm]" in discord_payload["content"]
    assert len(discord_payload["content"]) <= 1990

    # Long warning lists stay bounded by the 1990-character Discord guard.
    long_items = [
        {
            **items[0],
            "matched_content_warnings": [f"warning-term-{idx:03d}" for idx in range(200)],
        }
    ]
    long_discord = digest._discord_payload(long_items, config, "2026-W24")
    assert len(long_discord["content"]) == 1990
    assert long_discord["allowed_mentions"] == {"parse": []}

    json_webhook = digest._webhook_payload(items, config, "2026-W24")
    assert json_webhook["format"] == "json"
    webhook_books = json_webhook["body"]["books"]
    assert webhook_books[0]["matched_content_warnings"] == [
        "medical trauma",
        "animal harm",
    ]
    assert webhook_books[1]["matched_content_warnings"] == []

    text_webhook = digest._webhook_payload(
        items,
        {**config, "webhook_format": "text"},
        "2026-W24",
    )
    assert text_webhook["format"] == "text"
    text_webhook_lines = [
        line for line in text_webhook["body"].splitlines() if line.startswith("• ")
    ]
    assert "[Content warnings: medical trauma, animal harm]" in text_webhook_lines[0]
    assert "Content warnings" not in text_webhook_lines[1]


@pytest.mark.anyio
@pytest.mark.parametrize("retry_mode", ["flag", "hide"])
async def test_send_digest_retry_recomputes_matched_content_warnings_and_respects_hide_mode(
    isolated_db, monkeypatch, retry_mode
):
    with database.transaction() as con:
        rec_match_id = _insert_candidate(
            con,
            title="Dark Hospital",
            author="Author A",
            description="A thriller featuring medical trauma.",
            status="recommended",
            score=92.0,
        )
        rec_clean_id = _insert_candidate(
            con,
            title="Quiet Harbor",
            author="Author B",
            description="A gentle mystery by the sea.",
            status="recommended",
            score=89.0,
        )

    add_content_warning_term("medical trauma")
    set_content_warning_mode("flag")

    digest_values = {
        "digest_enabled": "1",
        "digest_channels": "discord,email,webhook",
        "digest_minimum_score": "80",
        "digest_maximum_books": "10",
        "digest_app_url": "https://bookward.example",
        "digest_email_to": "reader@example.com",
        "digest_email_from": "bookward@example.com",
        "digest_smtp_host": "smtp.example.com",
        "digest_discord_webhook_url": "https://discord.com/api/webhooks/1/token",
        "digest_webhook_url": "https://hooks.example.com/bookward",
        "digest_webhook_format": "json",
    }

    sent_discord: list[dict] = []
    sent_emails: list[tuple[str, str]] = []
    sent_webhooks: list[dict] = []
    fail_secondary_channels = True

    async def fake_send_discord(_config, payload):
        sent_discord.append(payload)
        return "discord webhook"

    async def fake_send_email(_config, subject, body, _html=None):
        if fail_secondary_channels:
            raise RuntimeError("SMTP temporarily unavailable")
        sent_emails.append((subject, body))
        return "email"

    async def fake_send_webhook(_config, payload):
        if fail_secondary_channels:
            raise RuntimeError("Webhook temporarily unavailable")
        sent_webhooks.append(payload)
        return "webhook"

    monkeypatch.setattr(digest, "_send_discord", fake_send_discord)
    monkeypatch.setattr(digest, "_send_email", fake_send_email)
    monkeypatch.setattr(digest, "_send_webhook", fake_send_webhook)

    first = await digest.send_digest(values=digest_values, automatic=False)
    assert first["status"] == "failed"
    assert len(sent_discord) == 1
    assert "[Content warnings: medical trauma]" in sent_discord[0]["content"]
    assert sent_emails == []
    assert sent_webhooks == []

    # Already delivered channels are untouched. Remaining channels follow
    # the reader's current "Hide from Discover & digests" preference.
    add_content_warning_term("thriller")
    set_content_warning_mode(retry_mode)
    fail_secondary_channels = False

    second = await digest.send_digest(values=digest_values, automatic=False)
    assert second["status"] == "sent"
    assert len(sent_discord) == 1  # Already delivered; not sent again
    assert len(sent_emails) == 1
    assert len(sent_webhooks) == 1

    email_lines = [
        line for line in sent_emails[0][1].splitlines() if line.startswith("• ")
    ]
    webhook_books = {
        book["id"]: book for book in sent_webhooks[0]["body"]["books"]
    }
    if retry_mode == "hide":
        assert len(email_lines) == 1
        assert "Dark Hospital" not in sent_emails[0][1]
        assert set(webhook_books) == {rec_clean_id}
    else:
        assert len(email_lines) == 2
        assert "Dark Hospital" in email_lines[0]
        assert "[Content warnings: medical trauma, thriller]" in email_lines[0]
        assert set(webhook_books) == {rec_match_id, rec_clean_id}
        assert webhook_books[rec_match_id]["matched_content_warnings"] == [
            "medical trauma", "thriller"
        ]
    assert "Quiet Harbor" in email_lines[-1]
    assert "Content warnings" not in email_lines[-1]
    assert webhook_books[rec_clean_id]["matched_content_warnings"] == []

