from __future__ import annotations

import csv
import io
import json
import re
import zipfile
from datetime import UTC, datetime
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from auth_helpers import authenticated_headers

from afterword_engine import profiles
from afterword_engine.config import settings
from afterword_engine.database import connect, initialize, transaction
from afterword_engine.library_export import (
    LIBRARY_CSV_HEADERS,
    LIBRARY_EXPORT_SCHEMA_VERSION,
    export_library_csv,
    export_library_html,
    export_library_markdown_zip,
    neutralize_csv_cell,
)
from afterword_engine.main import app
from afterword_engine.tenancy import profile_scope


@pytest.fixture()
def database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "library-export.db"))
    monkeypatch.setattr(settings, "backup_dir", str(tmp_path / "backups"))
    initialize(seed_demo=False)
    profiles.initialize_auth()
    return settings.db


def _seed_sample_library() -> None:
    with transaction() as con:
        cur = con.execute(
            "INSERT INTO reads "
            "(title, author, rating, read_at, isbn, review, tags, page_count, "
            "source, exclude_from_recommendations, owned, book_format, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "The Left Hand of Darkness",
                "Ursula K. Le Guin",
                5.0,
                "2025-01-15",
                "9780441478125",
                "Still unmatched.",
                json.dumps(["sci-fi-classics", "winter"]),
                304,
                "custom_csv",
                0,
                1,
                "print",
                "2025-01-15 10:00:00",
            ),
        )
        read_id_1 = int(cur.lastrowid)
        con.execute(
            "INSERT INTO read_completions "
            "(read_id, read_at, rating, review, source, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                read_id_1,
                "2025-01-15",
                5.0,
                "Second readthrough was even richer.",
                "manual",
                "2025-01-15 10:05:00",
            ),
        )
        con.execute(
            "INSERT INTO read_completions "
            "(read_id, read_at, rating, review, source, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                read_id_1,
                "2020-02-01",
                4.5,
                "First read.",
                "custom_csv",
                "2020-02-01 09:00:00",
            ),
        )

        con.execute(
            "INSERT INTO reads "
            "(title, author, rating, read_at, isbn, review, tags, page_count, "
            "source, exclude_from_recommendations, owned, book_format, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "A Technical Manual",
                "Jane Doe",
                3.5,
                "2024-06-10",
                None,
                "",
                json.dumps(["reference"]),
                420,
                "manual",
                1,
                0,
                "ebook",
                "2024-06-10 08:00:00",
            ),
        )

        # Shortlist items (saved and imported) with explicit shortlist_position
        con.execute(
            "INSERT INTO candidates "
            "(title, author, status, note, tags, page_count, release_date, "
            "source_url, shortlist_position, isbn13, owned, book_format, normalized_key, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "Piranesi",
                "Susanna Clarke",
                "saved",
                "Read in autumn",
                json.dumps(["atmospheric", "mystery"]),
                272,
                "2020-09-15",
                "https://books.example/piranesi",
                2,
                "9781635575637",
                1,
                "audiobook",
                "piranesi::susanna clarke",
                "2025-02-01 12:00:00",
            ),
        )
        con.execute(
            "INSERT INTO candidates "
            "(title, author, status, note, tags, page_count, release_date, "
            "source_url, shortlist_position, isbn13, owned, book_format, normalized_key, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "The Dispossessed",
                "Ursula K. Le Guin",
                "imported",
                "Top of stack",
                json.dumps(["sci-fi-classics"]),
                387,
                "1974-05-01",
                "https://books.example/dispossessed",
                1,
                "9780061054884",
                0,
                None,
                "the dispossessed::ursula k le guin",
                "2025-02-02 12:00:00",
            ),
        )

        # Decisions (dnf, rejected with active feedback, maybe_later)
        con.execute(
            "INSERT INTO candidates "
            "(title, author, status, note, tags, page_count, owned, book_format, normalized_key, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "Endless Tome",
                "A. Writer",
                "dnf",
                "Lost steam halfway",
                json.dumps(["dnf-2025"]),
                900,
                1,
                "print",
                "endless tome::a writer",
                "2025-03-03 15:00:00",
            ),
        )
        cur_rej = con.execute(
            "INSERT INTO candidates "
            "(title, author, status, note, tags, page_count, owned, book_format, normalized_key, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "Not My Genre",
                "B. Author",
                "rejected",
                "Too bleak",
                json.dumps([]),
                310,
                0,
                "Clay Tablet",
                "not my genre::b author",
                "2025-03-01 10:00:00",
            ),
        )
        con.execute(
            "INSERT INTO feedback (candidate_id, action, created_at) VALUES (?, ?, ?)",
            (int(cur_rej.lastrowid), "reject", "2025-03-02 11:00:00"),
        )
        con.execute(
            "INSERT INTO candidates "
            "(title, author, status, note, tags, page_count, owned, book_format, normalized_key, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "Someday Novel",
                "C. Novelist",
                "maybe_later",
                "Wait for paperback",
                json.dumps(["waitlist"]),
                350,
                0,
                "ebook",
                "someday novel::c novelist",
                "2025-03-01 09:00:00",
            ),
        )
        # Unactioned 'new' candidate should NOT appear in export
        con.execute(
            "INSERT INTO candidates "
            "(title, author, status, normalized_key) VALUES (?, ?, ?, ?)",
            ("Unseen Candidate", "D. Person", "new", "unseen candidate::d person"),
        )


def test_neutralize_csv_cell_prefixes_formula_triggers() -> None:
    for prefix in ("=", "+", "-", "@", "\t", "\r"):
        raw = f"{prefix}CMD|' /C calc'!A0"
        assert neutralize_csv_cell(raw) == f"'{raw}"
    assert neutralize_csv_cell("Normal Title") == "Normal Title"
    assert neutralize_csv_cell("") == ""


def test_export_library_csv_headers_rows_and_preview_roundtrip(database) -> None:
    headers = authenticated_headers()
    _seed_sample_library()

    with TestClient(app) as client:
        res = client.get("/api/export/library?format=csv", headers=headers)
        assert res.status_code == 200
        assert res.headers["content-type"] == "text/csv; charset=utf-8"
        assert res.headers["cache-control"] == "private, no-store"
        disposition = res.headers["content-disposition"]
        assert re.match(
            r'^attachment; filename="bookward-library-\d{4}-\d{2}-\d{2}\.csv"$',
            disposition,
        )

        parsed = list(csv.DictReader(io.StringIO(res.text)))
        reader_headers = next(csv.reader(io.StringIO(res.text)))
        assert tuple(reader_headers) == LIBRARY_CSV_HEADERS

        # 2 reads + 2 shortlist + 3 decisions = 7 rows (excludes 'new' candidate)
        assert len(parsed) == 7
        titles = [row["Title"] for row in parsed]
        assert "Unseen Candidate" not in titles

        # Check reads rows
        lh = parsed[0]
        assert lh["Title"] == "The Left Hand of Darkness"
        assert lh["Author"] == "Ursula K. Le Guin"
        assert lh["Rating"] == "5"
        assert lh["Status"] == "read"
        assert lh["Date Read"] == "2025-01-15"
        assert lh["ISBN"] == "9780441478125"
        assert lh["Tags"] == "sci-fi-classics, winter"
        assert lh["Review"] == "Still unmatched."
        assert lh["Page Count"] == "304"
        assert lh["Read Count"] == "2"
        assert lh["Exclude From Recommendations"] == "false"
        assert lh["Source"] == "custom_csv"
        assert lh["Owned"] == "true"
        assert lh["Format"] == "print"

        tech = parsed[1]
        assert tech["Title"] == "A Technical Manual"
        assert tech["Rating"] == "3.5"
        assert tech["Exclude From Recommendations"] == "true"
        assert tech["Owned"] == "false"
        assert tech["Format"] == "ebook"

        # Check shortlist ordering by shortlist_position ASC (1 before 2)
        shortlist_rows = [row for row in parsed if row["Status"] in {"saved", "imported"}]
        assert [row["Title"] for row in shortlist_rows] == [
            "The Dispossessed",
            "Piranesi",
        ]
        assert shortlist_rows[0]["Shortlist Position"] == "1"
        assert shortlist_rows[0]["Note"] == "Top of stack"
        assert shortlist_rows[0]["Owned"] == "false"
        assert shortlist_rows[0]["Format"] == ""
        assert shortlist_rows[1]["Shortlist Position"] == "2"
        assert shortlist_rows[1]["Note"] == "Read in autumn"
        assert shortlist_rows[1]["Owned"] == "true"
        assert shortlist_rows[1]["Format"] == "audiobook"

        # Check decisions rows
        decision_rows = [
            row for row in parsed if row["Status"] in {"dnf", "rejected", "maybe_later"}
        ]
        assert {row["Status"] for row in decision_rows} == {
            "dnf",
            "rejected",
            "maybe_later",
        }
        decision_csv_by_status = {row["Status"]: row for row in decision_rows}
        assert decision_csv_by_status["dnf"]["Owned"] == "true"
        assert decision_csv_by_status["dnf"]["Format"] == "print"
        assert decision_csv_by_status["rejected"]["Owned"] == "false"
        assert decision_csv_by_status["rejected"]["Format"] == ""
        assert decision_csv_by_status["maybe_later"]["Owned"] == "false"
        assert decision_csv_by_status["maybe_later"]["Format"] == "ebook"

        # Verify exported CSV passes Bookward's /api/import/csv/preview cleanly
        preview = client.post(
            "/api/import/csv/preview",
            headers=headers,
            files={
                "file": (
                    "bookward-library-2025-03-04.csv",
                    res.content,
                    "text/csv",
                )
            },
        )
        assert preview.status_code == 200, preview.text
        preview_body = preview.json()
        assert preview_body["source"] == "custom_csv"
        assert preview_body["ready_to_import"] == 2
        assert preview_body["invalid_ratings"] == 0


def test_export_library_json_preserves_completions_and_metadata(database) -> None:
    headers = authenticated_headers()
    _seed_sample_library()

    with TestClient(app) as client:
        res = client.get("/api/export/library?format=json", headers=headers)
        assert res.status_code == 200
        assert res.headers["content-type"] == "application/json; charset=utf-8"
        assert res.headers["cache-control"] == "private, no-store"
        assert re.match(
            r'^attachment; filename="bookward-library-\d{4}-\d{2}-\d{2}\.json"$',
            res.headers["content-disposition"],
        )

        body = json.loads(res.text)
        assert body["schema_version"] == LIBRARY_EXPORT_SCHEMA_VERSION
        assert body["exported_at"].endswith("Z")
        assert len(body["reads"]) == 2
        assert len(body["shortlist"]) == 2
        assert len(body["decisions"]) == 3

        lh = body["reads"][0]
        assert lh["title"] == "The Left Hand of Darkness"
        assert lh["tags"] == ["sci-fi-classics", "winter"]
        assert lh["review"] == "Still unmatched."
        assert lh["exclude_from_recommendations"] is False
        assert lh["owned"] is True
        assert lh["book_format"] == "print"
        assert len(lh["completions"]) == 2
        assert lh["completions"][0]["read_at"] == "2025-01-15"
        assert lh["completions"][0]["rating"] == 5
        assert lh["completions"][1]["read_at"] == "2020-02-01"
        assert lh["completions"][1]["rating"] == 4.5

        tech = body["reads"][1]
        assert tech["owned"] is False
        assert tech["book_format"] == "ebook"

        assert body["shortlist"][0]["title"] == "The Dispossessed"
        assert body["shortlist"][0]["shortlist_position"] == 1
        assert body["shortlist"][0]["note"] == "Top of stack"
        assert body["shortlist"][0]["source_url"] == "https://books.example/dispossessed"
        assert body["shortlist"][0]["owned"] is False
        assert body["shortlist"][0]["book_format"] is None
        assert body["shortlist"][1]["shortlist_position"] == 2
        assert body["shortlist"][1]["owned"] is True
        assert body["shortlist"][1]["book_format"] == "audiobook"

        decision_by_status = {item["status"]: item for item in body["decisions"]}
        assert decision_by_status["dnf"]["note"] == "Lost steam halfway"
        assert decision_by_status["dnf"]["owned"] is True
        assert decision_by_status["dnf"]["book_format"] == "print"
        assert decision_by_status["rejected"]["decision_at"] == "2025-03-02 11:00:00"
        assert decision_by_status["rejected"]["owned"] is False
        assert decision_by_status["rejected"]["book_format"] is None
        assert decision_by_status["maybe_later"]["tags"] == ["waitlist"]
        assert decision_by_status["maybe_later"]["owned"] is False
        assert decision_by_status["maybe_later"]["book_format"] == "ebook"


def test_export_library_empty_profile_and_invalid_format(database) -> None:
    headers = authenticated_headers()

    with TestClient(app) as client:
        with transaction() as con:
            con.execute("DELETE FROM reads")
            con.execute("DELETE FROM candidates")
        # Default format is CSV
        csv_res = client.get("/api/export/library", headers=headers)
        assert csv_res.status_code == 200
        assert csv_res.headers["content-type"] == "text/csv; charset=utf-8"
        rows_list = list(csv.reader(io.StringIO(csv_res.text)))
        assert len(rows_list) == 1
        assert tuple(rows_list[0]) == LIBRARY_CSV_HEADERS

        json_res = client.get("/api/export/library?format=json", headers=headers)
        assert json_res.status_code == 200
        body = json.loads(json_res.text)
        assert body["schema_version"] == LIBRARY_EXPORT_SCHEMA_VERSION
        assert body["reads"] == []
        assert body["shortlist"] == []
        assert body["decisions"] == []

        bad_res = client.get("/api/export/library?format=xml", headers=headers)
        assert bad_res.status_code == 400


def test_export_library_csv_formula_injection_neutralized_end_to_end(database) -> None:
    headers = authenticated_headers()
    with transaction() as con:
        con.execute(
            "INSERT INTO reads (title, author, rating, review, tags, source) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                "=HYPERLINK(\"http://evil.example\")",
                "+Author",
                4.0,
                "@SUM(A1:A2)",
                json.dumps(["-bad-tag"]),
                "manual",
            ),
        )
        con.execute(
            "INSERT INTO candidates (title, author, status, note, normalized_key) "
            "VALUES (?, ?, ?, ?, ?)",
            (
                "\tTab Title",
                "\rCR Author",
                "saved",
                "=1+1",
                "tab title::cr author",
            ),
        )

    with TestClient(app) as client:
        res = client.get("/api/export/library?format=csv", headers=headers)
        assert res.status_code == 200
        parsed = list(csv.DictReader(io.StringIO(res.text)))
        assert len(parsed) == 2

        read_row = parsed[0]
        assert read_row["Title"].startswith("'=")
        assert read_row["Author"].startswith("'+")
        assert read_row["Review"].startswith("'@")
        assert read_row["Tags"].startswith("'-")

        shortlist_row = parsed[1]
        assert shortlist_row["Title"].startswith("'\t")
        assert shortlist_row["Author"].startswith("'\r")
        assert shortlist_row["Note"].startswith("'=")


def test_export_library_scoped_to_authenticated_profile(database) -> None:
    admin_headers = authenticated_headers()
    _seed_sample_library()

    other_account = profiles.create_account("reader-b", "Another-Valid-Pass-99!")
    profiles.update_password(other_account["id"], "Another-Valid-Pass-99!")
    other_profile_id = other_account["profile_id"]
    with profile_scope(other_profile_id):
        initialize(seed_demo=False)
        with transaction() as con:
            con.execute(
                "INSERT INTO reads (title, author, rating, source) VALUES (?, ?, ?, ?)",
                ("Secret Profile B Book", "Hidden Author", 5.0, "manual"),
            )

    other_session_id, _ = profiles.create_session(other_account["id"])
    other_headers = {"x-bookward-session": other_session_id}

    with TestClient(app) as client:
        res_a = client.get("/api/export/library?format=json", headers=admin_headers)
        assert res_a.status_code == 200
        data_a = res_a.json()
        assert all(item["title"] != "Secret Profile B Book" for item in data_a["reads"])
        assert len(data_a["reads"]) == 2

        res_b = client.get("/api/export/library?format=json", headers=other_headers)
        assert res_b.status_code == 200
        data_b = res_b.json()
        assert [item["title"] for item in data_b["reads"]] == ["Secret Profile B Book"]
        assert data_b["shortlist"] == []
        assert data_b["decisions"] == []


def test_export_library_csv_roundtrip_preserves_owned_and_book_format(database) -> None:
    headers = authenticated_headers()
    _seed_sample_library()

    with TestClient(app) as client:
        export_res = client.get("/api/export/library?format=csv", headers=headers)
        assert export_res.status_code == 200

        with transaction() as con:
            con.execute("DELETE FROM read_completions")
            con.execute("DELETE FROM reads")
            con.execute("DELETE FROM feedback")
            con.execute("DELETE FROM candidates")

        import_res = client.post(
            "/api/import/csv",
            headers=headers,
            files={
                "file": (
                    "bookward-library-2025-03-04.csv",
                    export_res.content,
                    "text/csv",
                )
            },
        )
        assert import_res.status_code == 200, import_res.text

        with connect() as con:
            imported_reads = {
                str(row["title"]): (int(row["owned"]), row["book_format"])
                for row in con.execute(
                    "SELECT title, owned, book_format FROM reads"
                ).fetchall()
            }

        assert imported_reads["The Left Hand of Darkness"] == (1, "print")
        assert imported_reads["A Technical Manual"] == (0, "ebook")


def test_export_library_csv_caller_payload_defaults_and_format_neutralization() -> None:
    csv_text = export_library_csv(
        {
            "reads": [
                {
                    "title": "Dune",
                    "author": "Frank Herbert",
                    "book_format": "=1+1",
                }
            ],
            "shortlist": [
                {
                    "title": "Hyperion",
                    "author": "Dan Simmons",
                    "status": "saved",
                    "owned": True,
                    "book_format": "+SUM(A1:A2)",
                }
            ],
            "decisions": [
                {
                    "title": "Skipped Book",
                    "author": "Author Name",
                    "status": "rejected",
                    "owned": 0,
                    "book_format": None,
                }
            ],
        }
    )
    parsed = list(csv.DictReader(io.StringIO(csv_text)))
    assert len(parsed) == 3

    assert parsed[0]["Owned"] == "false"
    assert parsed[0]["Format"] == "'=1+1"

    assert parsed[1]["Owned"] == "true"
    assert parsed[1]["Format"] == "'+SUM(A1:A2)"

    assert parsed[2]["Owned"] == "false"
    assert parsed[2]["Format"] == ""
    assert parsed[2]["DNF Reason"] == ""
    assert parsed[2]["DNF Affects Taste"] == ""


def test_export_library_combined_owned_format_and_dnf_alignment_csv_and_json(database) -> None:
    headers = authenticated_headers()
    with transaction() as con:
        con.execute(
            "INSERT INTO reads "
            "(title, author, rating, read_at, source, owned, book_format, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "Owned Print Read",
                "Read Author",
                5.0,
                "2025-04-01",
                "manual",
                1,
                "print",
                "2025-04-01 10:00:00",
            ),
        )
        con.execute(
            "INSERT INTO candidates "
            "(title, author, status, owned, book_format, normalized_key, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                "Owned Audio Shortlist",
                "Shortlist Author",
                "saved",
                1,
                "audiobook",
                "owned audio shortlist::shortlist author",
                "2025-04-02 10:00:00",
            ),
        )
        con.execute(
            "INSERT INTO candidates "
            "(title, author, status, owned, book_format, dnf_reason, affects_taste, normalized_key, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "Situational DNF Owned Audio",
                "DNF Author One",
                "dnf",
                1,
                "audiobook",
                "loan_expired",
                0,
                "situational dnf owned audio::dnf author one",
                "2025-04-03 10:00:00",
            ),
        )
        con.execute(
            "INSERT INTO candidates "
            "(title, author, status, owned, book_format, dnf_reason, affects_taste, normalized_key, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "Taste DNF Owned Print",
                "DNF Author Two",
                "dnf",
                1,
                "print",
                "pacing",
                1,
                "taste dnf owned print::dnf author two",
                "2025-04-03 09:00:00",
            ),
        )
        con.execute(
            "INSERT INTO candidates "
            "(title, author, status, owned, book_format, dnf_reason, affects_taste, normalized_key, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "Legacy DNF Ebook",
                "DNF Author Three",
                "dnf",
                0,
                "ebook",
                None,
                None,
                "legacy dnf ebook::dnf author three",
                "2025-04-03 08:00:00",
            ),
        )
        rej_id = int(
            con.execute(
                "INSERT INTO candidates "
                "(title, author, status, owned, book_format, normalized_key, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    "Rejected Owned Print",
                    "Reject Author",
                    "rejected",
                    1,
                    "print",
                    "rejected owned print::reject author",
                    "2025-04-03 07:00:00",
                ),
            ).lastrowid
        )
        con.execute(
            "INSERT INTO feedback (candidate_id, action, created_at) VALUES (?, 'reject', ?)",
            (rej_id, "2025-04-03 07:05:00"),
        )
        con.execute(
            "INSERT INTO candidates "
            "(title, author, status, owned, book_format, normalized_key, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                "Maybe Later Unowned",
                "Later Author",
                "maybe_later",
                0,
                None,
                "maybe later unowned::later author",
                "2025-04-03 06:00:00",
            ),
        )

    with TestClient(app) as client:
        json_res = client.get("/api/export/library?format=json", headers=headers)
        assert json_res.status_code == 200
        body = json.loads(json_res.text)

        assert body["reads"][0]["owned"] is True
        assert body["reads"][0]["book_format"] == "print"
        assert body["shortlist"][0]["owned"] is True
        assert body["shortlist"][0]["book_format"] == "audiobook"

        decisions_by_title = {item["title"]: item for item in body["decisions"]}
        assert decisions_by_title["Situational DNF Owned Audio"]["owned"] is True
        assert decisions_by_title["Situational DNF Owned Audio"]["book_format"] == "audiobook"
        assert decisions_by_title["Situational DNF Owned Audio"]["dnf_reason"] == "loan_expired"
        assert decisions_by_title["Situational DNF Owned Audio"]["affects_taste"] is False

        assert decisions_by_title["Taste DNF Owned Print"]["owned"] is True
        assert decisions_by_title["Taste DNF Owned Print"]["book_format"] == "print"
        assert decisions_by_title["Taste DNF Owned Print"]["dnf_reason"] == "pacing"
        assert decisions_by_title["Taste DNF Owned Print"]["affects_taste"] is True

        assert decisions_by_title["Legacy DNF Ebook"]["owned"] is False
        assert decisions_by_title["Legacy DNF Ebook"]["book_format"] == "ebook"
        assert decisions_by_title["Legacy DNF Ebook"]["dnf_reason"] is None
        assert decisions_by_title["Legacy DNF Ebook"]["affects_taste"] is None

        assert decisions_by_title["Rejected Owned Print"]["owned"] is True
        assert decisions_by_title["Rejected Owned Print"]["book_format"] == "print"
        assert decisions_by_title["Rejected Owned Print"]["dnf_reason"] is None
        assert decisions_by_title["Rejected Owned Print"]["affects_taste"] is None

        assert decisions_by_title["Maybe Later Unowned"]["owned"] is False
        assert decisions_by_title["Maybe Later Unowned"]["book_format"] is None
        assert decisions_by_title["Maybe Later Unowned"]["dnf_reason"] is None
        assert decisions_by_title["Maybe Later Unowned"]["affects_taste"] is None

        csv_res = client.get("/api/export/library?format=csv", headers=headers)
        assert csv_res.status_code == 200

        raw_rows = list(csv.reader(io.StringIO(csv_res.text)))
        assert tuple(raw_rows[0]) == LIBRARY_CSV_HEADERS
        owned_header_index = LIBRARY_CSV_HEADERS.index("Owned")
        assert LIBRARY_CSV_HEADERS[owned_header_index : owned_header_index + 6] == (
            "Owned",
            "Format",
            "Quote Count",
            "Quotes",
            "DNF Reason",
            "DNF Affects Taste",
        )
        assert len(raw_rows) == 8  # header + 1 read + 1 shortlist + 5 decisions
        for raw_row in raw_rows[1:]:
            assert len(raw_row) == len(LIBRARY_CSV_HEADERS)

        dict_rows = list(csv.DictReader(io.StringIO(csv_res.text)))
        assert len(dict_rows) == 7
        for row in dict_rows:
            assert None not in row
        by_title = {row["Title"]: row for row in dict_rows}

        assert (
            by_title["Owned Print Read"]["Owned"],
            by_title["Owned Print Read"]["Format"],
            by_title["Owned Print Read"]["DNF Reason"],
            by_title["Owned Print Read"]["DNF Affects Taste"],
        ) == ("true", "print", "", "")
        assert (
            by_title["Owned Audio Shortlist"]["Owned"],
            by_title["Owned Audio Shortlist"]["Format"],
            by_title["Owned Audio Shortlist"]["DNF Reason"],
            by_title["Owned Audio Shortlist"]["DNF Affects Taste"],
        ) == ("true", "audiobook", "", "")
        assert (
            by_title["Situational DNF Owned Audio"]["Owned"],
            by_title["Situational DNF Owned Audio"]["Format"],
            by_title["Situational DNF Owned Audio"]["DNF Reason"],
            by_title["Situational DNF Owned Audio"]["DNF Affects Taste"],
        ) == ("true", "audiobook", "loan_expired", "false")
        assert (
            by_title["Taste DNF Owned Print"]["Owned"],
            by_title["Taste DNF Owned Print"]["Format"],
            by_title["Taste DNF Owned Print"]["DNF Reason"],
            by_title["Taste DNF Owned Print"]["DNF Affects Taste"],
        ) == ("true", "print", "pacing", "true")
        assert (
            by_title["Legacy DNF Ebook"]["Owned"],
            by_title["Legacy DNF Ebook"]["Format"],
            by_title["Legacy DNF Ebook"]["DNF Reason"],
            by_title["Legacy DNF Ebook"]["DNF Affects Taste"],
        ) == ("false", "ebook", "", "")
        assert (
            by_title["Rejected Owned Print"]["Owned"],
            by_title["Rejected Owned Print"]["Format"],
            by_title["Rejected Owned Print"]["DNF Reason"],
            by_title["Rejected Owned Print"]["DNF Affects Taste"],
        ) == ("true", "print", "", "")
        assert (
            by_title["Maybe Later Unowned"]["Owned"],
            by_title["Maybe Later Unowned"]["Format"],
            by_title["Maybe Later Unowned"]["DNF Reason"],
            by_title["Maybe Later Unowned"]["DNF Affects Taste"],
        ) == ("false", "", "", "")


def test_export_library_preserves_owned_format_and_active_loans_with_csv_alignment(
    database,
) -> None:
    headers = authenticated_headers()
    with transaction() as con:
        read_with_loan_cur = con.execute(
            "INSERT INTO reads "
            "(title, author, rating, read_at, isbn, review, tags, page_count, "
            "source, exclude_from_recommendations, owned, book_format, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "Hyperion",
                "Dan Simmons",
                5.0,
                "2026-01-12",
                "9780553283686",
                "Essential.",
                json.dumps(["sci-fi"]),
                482,
                "manual",
                0,
                1,
                "print",
                "2026-01-12 09:00:00",
            ),
        )
        read_with_loan_id = int(read_with_loan_cur.lastrowid)

        con.execute(
            "INSERT INTO reads "
            "(title, author, rating, read_at, source, owned, book_format, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "Piranesi",
                "Susanna Clarke",
                4.5,
                "2025-11-01",
                "manual",
                0,
                "ebook",
                "2025-11-01 08:00:00",
            ),
        )

        shortlist_with_loan_cur = con.execute(
            "INSERT INTO candidates "
            "(title, author, status, note, tags, page_count, shortlist_position, "
            "isbn13, owned, book_format, normalized_key, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "Babel",
                "R. F. Kuang",
                "saved",
                "Borrow from library",
                json.dumps(["fantasy"]),
                560,
                1,
                "9780063021426",
                0,
                "audiobook",
                "babel::r f kuang",
                "2026-02-01 12:00:00",
            ),
        )
        shortlist_with_loan_id = int(shortlist_with_loan_cur.lastrowid)

        con.execute(
            "INSERT INTO candidates "
            "(title, author, status, note, tags, page_count, shortlist_position, "
            "owned, book_format, normalized_key, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "The Dispossessed",
                "Ursula K. Le Guin",
                "imported",
                "On shelf",
                json.dumps(["classic"]),
                387,
                2,
                1,
                "print",
                "the dispossessed::ursula k le guin",
                "2026-02-02 12:00:00",
            ),
        )

        con.execute(
            "INSERT INTO candidates "
            "(title, author, status, note, owned, book_format, normalized_key, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "Endless Tome",
                "A. Writer",
                "dnf",
                "Paused",
                1,
                "print",
                "endless tome::a writer",
                "2026-02-03 12:00:00",
            ),
        )

        con.execute(
            "INSERT INTO book_quotes "
            "(read_id, quote_text, location_type, location_value, note) "
            "VALUES (?, ?, ?, ?, ?)",
            (
                read_with_loan_id,
                "In the beginning was the Word.",
                "page",
                "12",
                "Opening epigraph",
            ),
        )
        con.execute(
            "INSERT INTO book_loans "
            "(read_id, direction, counterparty, loaned_at, due_at, note) "
            "VALUES (?, 'lent', '=Friend', '2026-12-01', '2026-12-20', '+return soon')",
            (read_with_loan_id,),
        )
        con.execute(
            "INSERT INTO book_loans "
            "(candidate_id, direction, counterparty, loaned_at, due_at, note) "
            "VALUES (?, 'borrowed', '@Public Library', '2026-12-10', '2026-12-24', '-due next week')",
            (shortlist_with_loan_id,),
        )

    with TestClient(app) as client:
        csv_res = client.get("/api/export/library?format=csv", headers=headers)
        assert csv_res.status_code == 200

        raw_rows = list(csv.reader(io.StringIO(csv_res.text)))
        assert tuple(raw_rows[0]) == LIBRARY_CSV_HEADERS
        owned_header_index = LIBRARY_CSV_HEADERS.index("Owned")
        loan_header_index = LIBRARY_CSV_HEADERS.index("Loan Direction")
        assert LIBRARY_CSV_HEADERS[owned_header_index : owned_header_index + 4] + LIBRARY_CSV_HEADERS[
            loan_header_index : loan_header_index + 5
        ] == (
            "Owned",
            "Format",
            "Quote Count",
            "Quotes",
            "Loan Direction",
            "Loan Counterparty",
            "Loaned At",
            "Loan Due At",
            "Loan Note",
        )
        assert len(raw_rows) == 6
        for row in raw_rows[1:]:
            assert len(row) == len(LIBRARY_CSV_HEADERS)

        by_title = {
            row["Title"]: row for row in csv.DictReader(io.StringIO(csv_res.text))
        }
        assert by_title["Hyperion"]["Status"] == "read"
        assert by_title["Hyperion"]["Owned"] == "true"
        assert by_title["Hyperion"]["Format"] == "print"
        assert by_title["Hyperion"]["Quote Count"] == "1"
        assert (
            by_title["Hyperion"]["Quotes"]
            == "[p. 12] In the beginning was the Word. — Opening epigraph"
        )
        assert by_title["Hyperion"]["Loan Direction"] == "lent"
        assert by_title["Hyperion"]["Loan Counterparty"] == "'=Friend"
        assert by_title["Hyperion"]["Loaned At"] == "2026-12-01"
        assert by_title["Hyperion"]["Loan Due At"] == "2026-12-20"
        assert by_title["Hyperion"]["Loan Note"] == "'+return soon"

        assert by_title["Piranesi"]["Status"] == "read"
        assert by_title["Piranesi"]["Owned"] == "false"
        assert by_title["Piranesi"]["Format"] == "ebook"
        assert by_title["Piranesi"]["Quote Count"] == "0"
        assert by_title["Piranesi"]["Quotes"] == ""
        assert by_title["Piranesi"]["Loan Direction"] == ""
        assert by_title["Piranesi"]["Loan Counterparty"] == ""
        assert by_title["Piranesi"]["Loaned At"] == ""
        assert by_title["Piranesi"]["Loan Due At"] == ""
        assert by_title["Piranesi"]["Loan Note"] == ""

        assert by_title["Babel"]["Status"] == "saved"
        assert by_title["Babel"]["Owned"] == "false"
        assert by_title["Babel"]["Format"] == "audiobook"
        assert by_title["Babel"]["Quote Count"] == ""
        assert by_title["Babel"]["Quotes"] == ""
        assert by_title["Babel"]["Loan Direction"] == "borrowed"
        assert by_title["Babel"]["Loan Counterparty"] == "'@Public Library"
        assert by_title["Babel"]["Loaned At"] == "2026-12-10"
        assert by_title["Babel"]["Loan Due At"] == "2026-12-24"
        assert by_title["Babel"]["Loan Note"] == "'-due next week"

        assert by_title["The Dispossessed"]["Status"] == "imported"
        assert by_title["The Dispossessed"]["Owned"] == "true"
        assert by_title["The Dispossessed"]["Format"] == "print"
        assert by_title["The Dispossessed"]["Quote Count"] == ""
        assert by_title["The Dispossessed"]["Quotes"] == ""
        assert by_title["The Dispossessed"]["Loan Direction"] == ""
        assert by_title["The Dispossessed"]["Loan Counterparty"] == ""
        assert by_title["The Dispossessed"]["Loaned At"] == ""
        assert by_title["The Dispossessed"]["Loan Due At"] == ""
        assert by_title["The Dispossessed"]["Loan Note"] == ""

        assert by_title["Endless Tome"]["Status"] == "dnf"
        assert by_title["Endless Tome"]["Owned"] == "true"
        assert by_title["Endless Tome"]["Format"] == "print"
        assert by_title["Endless Tome"]["Quote Count"] == ""
        assert by_title["Endless Tome"]["Quotes"] == ""
        assert by_title["Endless Tome"]["Loan Direction"] == ""
        assert by_title["Endless Tome"]["Loan Counterparty"] == ""
        assert by_title["Endless Tome"]["Loaned At"] == ""
        assert by_title["Endless Tome"]["Loan Due At"] == ""
        assert by_title["Endless Tome"]["Loan Note"] == ""

        json_res = client.get("/api/export/library?format=json", headers=headers)
        assert json_res.status_code == 200
        body = json.loads(json_res.text)

        reads_by_title = {item["title"]: item for item in body["reads"]}
        assert reads_by_title["Hyperion"]["owned"] is True
        assert reads_by_title["Hyperion"]["book_format"] == "print"
        assert len(reads_by_title["Hyperion"]["quotes"]) == 1
        assert reads_by_title["Hyperion"]["quotes"][0]["quote_text"] == (
            "In the beginning was the Word."
        )
        assert reads_by_title["Hyperion"]["quotes"][0]["note"] == "Opening epigraph"
        assert reads_by_title["Hyperion"]["active_loan"] == {
            "direction": "lent",
            "counterparty": "=Friend",
            "loaned_at": "2026-12-01",
            "due_at": "2026-12-20",
            "note": "+return soon",
        }
        assert reads_by_title["Piranesi"]["owned"] is False
        assert reads_by_title["Piranesi"]["book_format"] == "ebook"
        assert reads_by_title["Piranesi"]["active_loan"] is None

        shortlist_by_title = {item["title"]: item for item in body["shortlist"]}
        assert shortlist_by_title["Babel"]["owned"] is False
        assert shortlist_by_title["Babel"]["book_format"] == "audiobook"
        assert shortlist_by_title["Babel"]["active_loan"] == {
            "direction": "borrowed",
            "counterparty": "@Public Library",
            "loaned_at": "2026-12-10",
            "due_at": "2026-12-24",
            "note": "-due next week",
        }
        assert shortlist_by_title["The Dispossessed"]["owned"] is True
        assert shortlist_by_title["The Dispossessed"]["book_format"] == "print"
        assert shortlist_by_title["The Dispossessed"]["active_loan"] is None

        decisions_by_title = {item["title"]: item for item in body["decisions"]}
        assert decisions_by_title["Endless Tome"]["owned"] is True
        assert decisions_by_title["Endless Tome"]["book_format"] == "print"


def test_export_library_includes_shelf_location_and_acquisition_metadata_with_formula_neutralization(
    database,
) -> None:
    headers = authenticated_headers()
    with transaction() as con:
        con.execute(
            "INSERT INTO reads "
            "(title, author, rating, read_at, source, owned, book_format, "
            "shelf_location, acquisition_source, acquired_at, purchase_price, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "Dune",
                "Frank Herbert",
                5.0,
                "2026-01-12",
                "manual",
                1,
                "print",
                "=Case 1.Shelf 2",
                "+Powell's Books",
                "2025-11-05",
                "@$18.50",
                "2026-01-12 09:00:00",
            ),
        )
        con.execute(
            "INSERT INTO candidates "
            "(title, author, status, note, shortlist_position, owned, book_format, "
            "shelf_location, acquisition_source, acquired_at, purchase_price, normalized_key, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "Piranesi",
                "Susanna Clarke",
                "saved",
                "On physical shelf",
                1,
                1,
                "print",
                "Living Room · Top",
                "Gift",
                "2026-02",
                "12 EUR",
                "piranesi::susanna clarke",
                "2026-02-01 12:00:00",
            ),
        )
        con.execute(
            "INSERT INTO candidates "
            "(title, author, status, note, owned, book_format, "
            "shelf_location, acquisition_source, acquired_at, purchase_price, normalized_key, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "Paused Volume",
                "A. Writer",
                "dnf",
                "Maybe later",
                1,
                "print",
                "-Basement Box",
                "Used Shop",
                "2024",
                "$5",
                "paused volume::a writer",
                "2026-02-02 12:00:00",
            ),
        )

    with TestClient(app) as client:
        csv_res = client.get("/api/export/library?format=csv", headers=headers)
        assert csv_res.status_code == 200
        raw_rows = list(csv.reader(io.StringIO(csv_res.text)))
        shelf_header_index = LIBRARY_CSV_HEADERS.index("Shelf Location")
        recommender_header_index = LIBRARY_CSV_HEADERS.index("Recommended By")
        assert raw_rows[0][shelf_header_index : recommender_header_index + 1] == [
            "Shelf Location",
            "Acquisition Source",
            "Acquired At",
            "Purchase Price",
            "Recommended By",
        ]
        for row in raw_rows[1:]:
            assert len(row) == len(LIBRARY_CSV_HEADERS)

        by_title = {
            row["Title"]: row for row in csv.DictReader(io.StringIO(csv_res.text))
        }
        assert by_title["Dune"]["Shelf Location"] == "'=Case 1.Shelf 2"
        assert by_title["Dune"]["Acquisition Source"] == "'+Powell's Books"
        assert by_title["Dune"]["Acquired At"] == "2025-11-05"
        assert by_title["Dune"]["Purchase Price"] == "'@$18.50"

        assert by_title["Piranesi"]["Shelf Location"] == "Living Room · Top"
        assert by_title["Piranesi"]["Acquisition Source"] == "Gift"
        assert by_title["Piranesi"]["Acquired At"] == "2026-02"
        assert by_title["Piranesi"]["Purchase Price"] == "12 EUR"

        assert by_title["Paused Volume"]["Shelf Location"] == "'-Basement Box"
        assert by_title["Paused Volume"]["Acquisition Source"] == "Used Shop"
        assert by_title["Paused Volume"]["Acquired At"] == "2024"
        assert by_title["Paused Volume"]["Purchase Price"] == "$5"

        json_res = client.get("/api/export/library?format=json", headers=headers)
        assert json_res.status_code == 200
        payload = json_res.json()
        reads_by_title = {item["title"]: item for item in payload["reads"]}
        assert reads_by_title["Dune"]["shelf_location"] == "=Case 1.Shelf 2"
        assert reads_by_title["Dune"]["acquisition_source"] == "+Powell's Books"
        assert reads_by_title["Dune"]["acquired_at"] == "2025-11-05"
        assert reads_by_title["Dune"]["purchase_price"] == "@$18.50"

        shortlist_by_title = {item["title"]: item for item in payload["shortlist"]}
        assert shortlist_by_title["Piranesi"]["shelf_location"] == "Living Room · Top"
        assert shortlist_by_title["Piranesi"]["acquisition_source"] == "Gift"
        assert shortlist_by_title["Piranesi"]["acquired_at"] == "2026-02"
        assert shortlist_by_title["Piranesi"]["purchase_price"] == "12 EUR"

        decisions_by_title = {item["title"]: item for item in payload["decisions"]}
        assert decisions_by_title["Paused Volume"]["shelf_location"] == "-Basement Box"
        assert decisions_by_title["Paused Volume"]["acquisition_source"] == "Used Shop"
        assert decisions_by_title["Paused Volume"]["acquired_at"] == "2024"
        assert decisions_by_title["Paused Volume"]["purchase_price"] == "$5"


def test_library_export_includes_narrator_and_translator_with_csv_neutralization(
    database,
):
    headers = authenticated_headers()
    with connect() as con:
        con.execute(
            "INSERT INTO reads "
            "(title, author, narrator, translator, rating, source) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                "The Three-Body Problem",
                "Cixin Liu",
                "=CMD('calc')",
                "+Ken Liu",
                5,
                "storygraph_csv",
            ),
        )
        con.execute(
            "INSERT INTO candidates "
            "(title, author, narrator, translator, status, normalized_key) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                "Solaris",
                "Stanisław Lem",
                "-Simon Vance",
                "@Joanna Kilmartin",
                "saved",
                "solaris::stanislaw lem",
            ),
        )

    with TestClient(app) as client:
        csv_res = client.get("/api/export/library?format=csv", headers=headers)
        assert csv_res.status_code == 200
        rows = list(csv.DictReader(io.StringIO(csv_res.text)))
        assert "Narrator" in LIBRARY_CSV_HEADERS
        assert "Translator" in LIBRARY_CSV_HEADERS
        by_title = {row["Title"]: row for row in rows}
        assert by_title["The Three-Body Problem"]["Narrator"] == "'=CMD('calc')"
        assert by_title["The Three-Body Problem"]["Translator"] == "'+Ken Liu"
        assert by_title["Solaris"]["Narrator"] == "'-Simon Vance"
        assert by_title["Solaris"]["Translator"] == "'@Joanna Kilmartin"

        json_res = client.get("/api/export/library?format=json", headers=headers)
        assert json_res.status_code == 200
        body = json_res.json()
        assert body["reads"][0]["narrator"] == "=CMD('calc')"
        assert body["reads"][0]["translator"] == "+Ken Liu"
        assert body["shortlist"][0]["narrator"] == "-Simon Vance"
        assert body["shortlist"][0]["translator"] == "@Joanna Kilmartin"


def test_combined_contributor_and_shelf_acquisition_round_trip(
    database, tmp_path, monkeypatch
) -> None:
    """Exercise API partial updates, JSON/CSV export, and CSV re-import with both metadata sets."""
    from afterword_engine.config import settings
    from afterword_engine.database import initialize
    from afterword_engine.ingestion import import_csv

    headers = authenticated_headers()
    with transaction() as con:
        read_id = int(
            con.execute(
                "INSERT INTO reads "
                "(title, author, narrator, translator, rating, read_at, source, owned, book_format, "
                "shelf_location, acquisition_source, acquired_at, purchase_price, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    "The Three-Body Problem",
                    "Cixin Liu",
                    "Luke Daniels",
                    "Ken Liu",
                    5.0,
                    "2026-01-15",
                    "manual",
                    1,
                    "print",
                    "Study · Shelf 2",
                    "Powell's Books",
                    "2025-11-05",
                    "$18.50",
                    "2026-01-15 10:00:00",
                ),
            ).lastrowid
        )
        source_id = int(con.execute("SELECT id FROM sources LIMIT 1").fetchone()["id"])
        cand_id = int(
            con.execute(
                "INSERT INTO candidates "
                "(title, author, narrator, translator, description, source_url, source_id, "
                "status, owned, book_format, shelf_location, acquisition_source, acquired_at, "
                "purchase_price, normalized_key, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    "Solaris",
                    "Stanisław Lem",
                    "Simon Vance",
                    "Joanna Kilmartin",
                    "Ocean planet",
                    "https://example.test/solaris",
                    source_id,
                    "saved",
                    1,
                    "audiobook",
                    "Living Room · Top",
                    "Bookshop.org",
                    "2026-02",
                    "€14.99",
                    "solaris::stanislaw lem",
                    "2026-02-01 12:00:00",
                ),
            ).lastrowid
        )
        con.execute(
            "INSERT OR REPLACE INTO candidate_quality(candidate_id, quality_status, metadata_confidence) "
            "VALUES(?, 'accepted', 0.9)",
            (cand_id,),
        )

    with TestClient(app) as client:
        # Partial update of shelf/acquisition preserves narrator & translator on reads.
        rh_shelf = client.put(
            f"/api/reading-history/{read_id}",
            json={"shelf_location": "Office · Shelf 1", "purchase_price": "$19.00"},
            headers=headers,
        )
        assert rh_shelf.status_code == 200
        rh_shelf_body = rh_shelf.json()
        assert rh_shelf_body["narrator"] == "Luke Daniels"
        assert rh_shelf_body["translator"] == "Ken Liu"
        assert rh_shelf_body["shelf_location"] == "Office · Shelf 1"
        assert rh_shelf_body["acquisition_source"] == "Powell's Books"
        assert rh_shelf_body["acquired_at"] == "2025-11-05"
        assert rh_shelf_body["purchase_price"] == "$19.00"
        assert rh_shelf_body["job_id"] is None

        # Partial update of narrator preserves shelf/acquisition on reads.
        rh_contrib = client.put(
            f"/api/reading-history/{read_id}",
            json={"narrator": "Rosalind Chao"},
            headers=headers,
        )
        assert rh_contrib.status_code == 200
        rh_contrib_body = rh_contrib.json()
        assert rh_contrib_body["narrator"] == "Rosalind Chao"
        assert rh_contrib_body["translator"] == "Ken Liu"
        assert rh_contrib_body["shelf_location"] == "Office · Shelf 1"
        assert rh_contrib_body["acquisition_source"] == "Powell's Books"
        assert rh_contrib_body["acquired_at"] == "2025-11-05"
        assert rh_contrib_body["purchase_price"] == "$19.00"

        # Partial update of shelf/acquisition preserves narrator & translator on candidates.
        cand_shelf = client.put(
            f"/api/recommendations/{cand_id}/metadata",
            json={"acquisition_source": "Independent Bookshop"},
            headers=headers,
        )
        assert cand_shelf.status_code == 200
        cand_shelf_body = cand_shelf.json()
        assert cand_shelf_body["narrator"] == "Simon Vance"
        assert cand_shelf_body["translator"] == "Joanna Kilmartin"
        assert cand_shelf_body["shelf_location"] == "Living Room · Top"
        assert cand_shelf_body["acquisition_source"] == "Independent Bookshop"
        assert cand_shelf_body["acquired_at"] == "2026-02"
        assert cand_shelf_body["purchase_price"] == "€14.99"
        assert cand_shelf_body["job_id"] is None

        # Partial update of translator preserves shelf/acquisition on candidates.
        cand_contrib = client.put(
            f"/api/recommendations/{cand_id}/metadata",
            json={"translator": "Bill Johnston"},
            headers=headers,
        )
        assert cand_contrib.status_code == 200
        cand_contrib_body = cand_contrib.json()
        assert cand_contrib_body["narrator"] == "Simon Vance"
        assert cand_contrib_body["translator"] == "Bill Johnston"
        assert cand_contrib_body["shelf_location"] == "Living Room · Top"
        assert cand_contrib_body["acquisition_source"] == "Independent Bookshop"
        assert cand_contrib_body["acquired_at"] == "2026-02"
        assert cand_contrib_body["purchase_price"] == "€14.99"

        # Export JSON and CSV and verify both metadata sets are present across reads and shortlist.
        json_res = client.get("/api/export/library?format=json", headers=headers)
        assert json_res.status_code == 200
        exported_json = json_res.json()
        read_json = next(
            item
            for item in exported_json["reads"]
            if item["title"] == "The Three-Body Problem"
        )
        assert read_json["narrator"] == "Rosalind Chao"
        assert read_json["translator"] == "Ken Liu"
        assert read_json["shelf_location"] == "Office · Shelf 1"
        assert read_json["acquisition_source"] == "Powell's Books"
        assert read_json["acquired_at"] == "2025-11-05"
        assert read_json["purchase_price"] == "$19.00"

        cand_json = next(
            item for item in exported_json["shortlist"] if item["title"] == "Solaris"
        )
        assert cand_json["narrator"] == "Simon Vance"
        assert cand_json["translator"] == "Bill Johnston"
        assert cand_json["shelf_location"] == "Living Room · Top"
        assert cand_json["acquisition_source"] == "Independent Bookshop"
        assert cand_json["acquired_at"] == "2026-02"
        assert cand_json["purchase_price"] == "€14.99"

        csv_res = client.get("/api/export/library?format=csv", headers=headers)
        assert csv_res.status_code == 200
        csv_bytes = csv_res.content
        by_title = {
            row["Title"]: row for row in csv.DictReader(io.StringIO(csv_res.text))
        }
        assert by_title["The Three-Body Problem"]["Narrator"] == "Rosalind Chao"
        assert by_title["The Three-Body Problem"]["Translator"] == "Ken Liu"
        assert by_title["The Three-Body Problem"]["Shelf Location"] == "Office · Shelf 1"
        assert (
            by_title["The Three-Body Problem"]["Acquisition Source"] == "Powell's Books"
        )
        assert by_title["The Three-Body Problem"]["Acquired At"] == "2025-11-05"
        assert by_title["The Three-Body Problem"]["Purchase Price"] == "$19.00"

        assert by_title["Solaris"]["Narrator"] == "Simon Vance"
        assert by_title["Solaris"]["Translator"] == "Bill Johnston"
        assert by_title["Solaris"]["Shelf Location"] == "Living Room · Top"
        assert by_title["Solaris"]["Acquisition Source"] == "Independent Bookshop"
        assert by_title["Solaris"]["Acquired At"] == "2026-02"
        assert by_title["Solaris"]["Purchase Price"] == "€14.99"

    # Re-import the exported CSV into a fresh database and verify all 6 fields survive.
    fresh_db = tmp_path / "roundtrip-reimport.db"
    monkeypatch.setattr(settings, "db", str(fresh_db))
    monkeypatch.setenv("AFTERWORD_DB", str(fresh_db))
    initialize(seed_demo=False)

    reimport_result = import_csv(csv_bytes, include_shelves=True)
    assert reimport_result["imported"] == 1

    with connect() as con:
        reimported_read = con.execute(
            "SELECT narrator, translator, owned, book_format, "
            "shelf_location, acquisition_source, acquired_at, purchase_price "
            "FROM reads WHERE title = 'The Three-Body Problem'"
        ).fetchone()
        assert reimported_read is not None
        assert reimported_read["narrator"] == "Rosalind Chao"
        assert reimported_read["translator"] == "Ken Liu"
        assert reimported_read["owned"] == 1
        assert reimported_read["book_format"] == "print"
        assert reimported_read["shelf_location"] == "Office · Shelf 1"
        assert reimported_read["acquisition_source"] == "Powell's Books"
        assert reimported_read["acquired_at"] == "2025-11-05"
        assert reimported_read["purchase_price"] == "$19.00"


def test_export_library_includes_recommended_by_with_csv_neutralization_and_roundtrip(
    database, tmp_path, monkeypatch
) -> None:
    headers = authenticated_headers()
    with transaction() as con:
        con.execute(
            "INSERT INTO reads "
            "(title, author, rating, read_at, source, recommended_by, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                "Dune",
                "Frank Herbert",
                5.0,
                "2026-01-12",
                "manual",
                "=Alice",
                "2026-01-12 09:00:00",
            ),
        )
        con.execute(
            "INSERT INTO reads "
            "(title, author, rating, read_at, source, recommended_by, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                "Piranesi",
                "Susanna Clarke",
                4.5,
                "2026-01-15",
                "manual",
                "Book Club",
                "2026-01-15 09:00:00",
            ),
        )
        con.execute(
            "INSERT INTO candidates "
            "(title, author, status, recommended_by, normalized_key, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                "Hyperion",
                "Dan Simmons",
                "saved",
                "+Bob",
                "hyperion::dan simmons",
                "2026-02-01 12:00:00",
            ),
        )
        con.execute(
            "INSERT INTO candidates "
            "(title, author, status, recommended_by, normalized_key, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                "Paused Volume",
                "A. Writer",
                "dnf",
                "@Carol",
                "paused volume::a writer",
                "2026-02-02 12:00:00",
            ),
        )

    with TestClient(app) as client:
        csv_res = client.get("/api/export/library?format=csv", headers=headers)
        assert csv_res.status_code == 200
        assert "Recommended By" in LIBRARY_CSV_HEADERS
        by_title = {
            row["Title"]: row for row in csv.DictReader(io.StringIO(csv_res.text))
        }
        assert by_title["Dune"]["Recommended By"] == "'=Alice"
        assert by_title["Piranesi"]["Recommended By"] == "Book Club"
        assert by_title["Hyperion"]["Recommended By"] == "'+Bob"
        assert by_title["Paused Volume"]["Recommended By"] == "'@Carol"

        json_res = client.get("/api/export/library?format=json", headers=headers)
        assert json_res.status_code == 200
        payload = json_res.json()
        reads_by_title = {item["title"]: item for item in payload["reads"]}
        assert reads_by_title["Dune"]["recommended_by"] == "=Alice"
        assert reads_by_title["Piranesi"]["recommended_by"] == "Book Club"
        shortlist_by_title = {item["title"]: item for item in payload["shortlist"]}
        assert shortlist_by_title["Hyperion"]["recommended_by"] == "+Bob"
        decisions_by_title = {item["title"]: item for item in payload["decisions"]}
        assert decisions_by_title["Paused Volume"]["recommended_by"] == "@Carol"

    # Re-import the exported CSV into a fresh database and verify Recommended By survives.
    from afterword_engine.ingestion import import_csv

    fresh_db = tmp_path / "recommended-by-roundtrip.db"
    monkeypatch.setattr(settings, "db", str(fresh_db))
    monkeypatch.setenv("AFTERWORD_DB", str(fresh_db))
    initialize(seed_demo=False)

    reimport_result = import_csv(csv_res.content, include_shelves=True)
    assert reimport_result["imported"] == 2
    with connect() as con:
        row = con.execute(
            "SELECT recommended_by FROM reads WHERE title = 'Piranesi'"
        ).fetchone()
        assert row is not None
        assert row["recommended_by"] == "Book Club"


def _parse_frontmatter(markdown: str) -> tuple[dict[str, object], str]:
    """Parse strict double-quoted YAML frontmatter emitted by export_library_markdown_zip."""
    assert markdown.startswith("---\n"), f"Missing frontmatter start: {markdown[:60]!r}"
    end_idx = markdown.index("\n---\n", 4)
    fm_lines = markdown[4:end_idx].splitlines()
    body = markdown[end_idx + 5 :]

    parsed: dict[str, object] = {}
    current_list_key: str | None = None
    for line in fm_lines:
        if line.startswith("  - "):
            assert current_list_key is not None, f"Unexpected list item: {line!r}"
            existing = parsed[current_list_key]
            assert isinstance(existing, list)
            existing.append(json.loads(line[4:]))
            continue

        current_list_key = None
        key, sep, raw_val = line.partition(":")
        assert sep == ":", f"Invalid frontmatter line: {line!r}"
        key = key.strip()
        raw_val = raw_val.strip()
        if raw_val == "":
            parsed[key] = []
            current_list_key = key
        elif raw_val == "true":
            parsed[key] = True
        elif raw_val == "false":
            parsed[key] = False
        elif raw_val.startswith('"'):
            parsed[key] = json.loads(raw_val)
        elif re.fullmatch(r"-?\d+", raw_val):
            parsed[key] = int(raw_val)
        else:
            parsed[key] = float(raw_val)

    return parsed, body


def test_export_library_markdown_zip_endpoint_and_folders(database) -> None:
    headers = authenticated_headers()
    _seed_sample_library()

    with TestClient(app) as client:
        res = client.get("/api/export/library?format=markdown_zip", headers=headers)
        assert res.status_code == 200
        assert res.headers["content-type"] == "application/zip"
        assert res.headers["cache-control"] == "private, no-store"
        assert re.match(
            r'^attachment; filename="bookward-library-\d{4}-\d{2}-\d{2}\.zip"$',
            res.headers["content-disposition"],
        )

        with zipfile.ZipFile(io.BytesIO(res.content), "r") as zf:
            assert zf.testzip() is None
            names = zf.namelist()
            assert names == [
                "reads/The Left Hand of Darkness.md",
                "reads/A Technical Manual.md",
                "shortlist/The Dispossessed.md",
                "shortlist/Piranesi.md",
                "decisions/Endless Tome.md",
                "decisions/Not My Genre.md",
                "decisions/Someday Novel.md",
            ]

            lh_text = zf.read("reads/The Left Hand of Darkness.md").decode("utf-8")
            fm, body = _parse_frontmatter(lh_text)
            assert fm["title"] == "The Left Hand of Darkness"
            assert fm["author"] == "Ursula K. Le Guin"
            assert fm["status"] == "read"
            assert fm["rating"] == 5
            assert fm["read_at"] == "2025-01-15"
            assert fm["isbn"] == "9780441478125"
            assert fm["tags"] == ["sci-fi-classics", "winter"]
            assert fm["page_count"] == 304
            assert fm["owned"] is True
            assert fm["book_format"] == "print"
            assert "# The Left Hand of Darkness" in body
            assert "*by Ursula K. Le Guin*" in body
            assert "## Review\n\nStill unmatched." in body
            assert "## Reading History" in body
            assert "- **2025-01-15** — Rating: 5/5" in body
            assert "Second readthrough was even richer." in body
            assert "- **2020-02-01** — Rating: 4.5/5" in body

            piranesi_text = zf.read("shortlist/Piranesi.md").decode("utf-8")
            piranesi_fm, piranesi_body = _parse_frontmatter(piranesi_text)
            assert piranesi_fm["status"] == "saved"
            assert piranesi_fm["shortlist_position"] == 2
            assert piranesi_fm["book_format"] == "audiobook"
            assert "## Notes\n\nRead in autumn" in piranesi_body

            dnf_text = zf.read("decisions/Endless Tome.md").decode("utf-8")
            dnf_fm, dnf_body = _parse_frontmatter(dnf_text)
            assert dnf_fm["status"] == "dnf"
            assert "## Notes\n\nLost steam halfway" in dnf_body


def test_export_library_markdown_zip_yaml_escaping_metadata_and_quotes() -> None:
    fixed_now = datetime(2026, 5, 10, 14, 30, 0, tzinfo=UTC)
    payload = {
        "schema_version": 1,
        "exported_at": "2026-05-10T14:30:00Z",
        "reads": [
            {
                "title": 'Café: "Quotes" & Backslash\\Line\nBreak — 日本語',
                "author": 'O\'Connor: "Jr."',
                "narrator": "Narrator: One",
                "translator": "Translator: Two",
                "rating": 4.5,
                "read_at": "2026-05-01",
                "isbn": "9780143127741",
                "review": "Line one.\r\nLine two with: colons & #hashes.",
                "content_warnings": "Violence: mild",
                "tags": ["sci-fi: classic", 'has "quotes"'],
                "page_count": 320,
                "audio_minutes": 450,
                "recommended_by": "Book club",
                "moods": ["reflective"],
                "pace": "medium",
                "source": "manual",
                "exclude_from_recommendations": True,
                "owned": True,
                "book_format": "print",
                "shelf_location": "Study · Shelf #2",
                "acquisition_source": "Local Shop",
                "acquired_at": "2026-04-12",
                "purchase_price": "$18.50",
                "completions": [],
                "lists": [
                    {"list": "Favorites: 2026", "position": 1, "note": "Top pick"},
                ],
                "active_loan": {
                    "direction": "lent",
                    "counterparty": "Alex",
                    "loaned_at": "2026-05-02",
                    "due_at": "2026-05-20",
                    "note": "Signed copy",
                },
                "quotes": [
                    {
                        "quote_text": "First line of quote.\n\nSecond paragraph of quote.",
                        "location_type": "page",
                        "location_value": "42-43",
                        "note": "Key theme here.",
                    },
                    {
                        "quote_text": "Another memorable passage.",
                        "location_type": "percent",
                        "location_value": "75",
                        "note": "",
                    },
                ],
            }
        ],
        "shortlist": [],
        "decisions": [
            {
                "title": "DNF Book",
                "author": "Some Author",
                "status": "dnf",
                "note": "Too slow",
                "tags": [],
                "owned": False,
                "decision_at": "2026-05-03 10:00:00",
                "dnf_reason": "pacing",
                "affects_taste": True,
            }
        ],
    }

    zip_a = export_library_markdown_zip(payload, now=fixed_now)
    zip_b = export_library_markdown_zip(payload, now=fixed_now)
    assert zip_a == zip_b

    with zipfile.ZipFile(io.BytesIO(zip_a), "r") as zf:
        assert zf.testzip() is None
        infos = zf.infolist()
        assert len(infos) == 2
        for info in infos:
            assert info.date_time == (2026, 5, 10, 14, 30, 0)

        read_entry = infos[0].filename
        assert read_entry.startswith("reads/")
        assert read_entry.endswith(".md")
        md_text = zf.read(read_entry).decode("utf-8")
        fm, body = _parse_frontmatter(md_text)

        assert fm["title"] == 'Café: "Quotes" & Backslash\\Line\nBreak — 日本語'
        assert fm["author"] == 'O\'Connor: "Jr."'
        assert fm["narrator"] == "Narrator: One"
        assert fm["audio_minutes"] == 450
        assert fm["recommended_by"] == "Book club"
        assert fm["moods"] == ["reflective"]
        assert fm["pace"] == "medium"
        assert fm["translator"] == "Translator: Two"
        assert fm["rating"] == 4.5
        assert fm["content_warnings"] == "Violence: mild"
        assert fm["tags"] == ["sci-fi: classic", 'has "quotes"']
        assert fm["lists"] == ["Favorites: 2026"]
        assert fm["shelf_location"] == "Study · Shelf #2"
        assert fm["loan_direction"] == "lent"
        assert fm["loan_counterparty"] == "Alex"
        assert fm["loaned_at"] == "2026-05-02"
        assert fm["loan_due_at"] == "2026-05-20"
        assert fm["loan_note"] == "Signed copy"
        assert fm["exclude_from_recommendations"] is True

        assert "## List Notes\n\n- **Favorites: 2026**: Top pick" in body
        assert "## Saved Quotes" in body
        assert "> First line of quote.\n>\n> Second paragraph of quote." in body
        assert "— *pp. 42-43*" in body
        assert "Note: Key theme here." in body
        assert "> Another memorable passage." in body
        assert "— *75%*" in body

        dnf_fm, _ = _parse_frontmatter(zf.read("decisions/DNF Book.md").decode("utf-8"))
        assert dnf_fm["dnf_reason"] == "pacing"
        assert dnf_fm["affects_taste"] is True


def test_export_library_markdown_zip_sanitizes_filenames_and_disambiguates_collisions() -> None:
    payload = {
        "exported_at": "2026-05-10T14:30:00Z",
        "reads": [
            {"title": "../../etc/passwd", "author": "A"},
            {"title": "CON", "author": "B"},
            {"title": "nul.txt", "author": "C"},
            {"title": "Dune", "author": "Frank Herbert"},
            {"title": "dune", "author": "Another Edition"},
            {"title": "Dune", "author": "Third Copy"},
            {"title": "   \x00\x07///...   ", "author": "Empty Sanitized"},
        ],
        "shortlist": [
            {"title": "Dune", "author": "Frank Herbert", "status": "saved"},
        ],
        "decisions": [],
    }

    raw_zip = export_library_markdown_zip(payload)
    with zipfile.ZipFile(io.BytesIO(raw_zip), "r") as zf:
        names = zf.namelist()
        assert len(names) == 8
        assert len({n.casefold() for n in names}) == 8

        for name in names:
            assert not name.startswith("/")
            assert ".." not in name
            assert "\\" not in name
            folder, _, filename = name.partition("/")
            assert folder in {"reads", "shortlist", "decisions"}
            assert "/" not in filename
            stem = filename.removesuffix(".md")
            assert stem.split(".", 1)[0].upper() not in {"CON", "NUL", "PRN", "AUX"}

        assert "reads/book-CON.md" in names
        assert "reads/book-nul.txt.md" in names
        assert "reads/Dune.md" in names
        assert "reads/dune-2.md" in names
        assert "reads/Dune-3.md" in names
        assert "reads/untitled.md" in names
        assert "shortlist/Dune.md" in names


def test_export_library_markdown_zip_empty_profile_invalid_format_and_tenancy(
    database,
) -> None:
    admin_headers = authenticated_headers()

    other_account = profiles.create_account("reader-md-b", "Another-Valid-Pass-99!")
    profiles.update_password(other_account["id"], "Another-Valid-Pass-99!")
    with profile_scope(other_account["profile_id"]):
        initialize(seed_demo=False)
        with transaction() as con:
            con.execute(
                "INSERT INTO reads (title, author, rating, source) VALUES (?, ?, ?, ?)",
                ("Profile B Exclusive", "Author B", 5.0, "manual"),
            )

    other_session_id, _ = profiles.create_session(other_account["id"])
    other_headers = {"x-bookward-session": other_session_id}

    with TestClient(app) as client:
        with transaction() as con:
            con.execute("DELETE FROM reads")
            con.execute("DELETE FROM candidates")

        empty_res = client.get(
            "/api/export/library?format=markdown_zip", headers=admin_headers
        )
        assert empty_res.status_code == 200
        assert empty_res.headers["content-type"] == "application/zip"
        with zipfile.ZipFile(io.BytesIO(empty_res.content), "r") as zf:
            assert zf.namelist() == []

        bad_res = client.get("/api/export/library?format=xml", headers=admin_headers)
        assert bad_res.status_code == 400
        detail = bad_res.json()["detail"]
        assert "csv" in detail
        assert "json" in detail
        assert "markdown_zip" in detail

        res_a = client.get(
            "/api/export/library?format=markdown_zip", headers=admin_headers
        )
        res_b = client.get(
            "/api/export/library?format=markdown_zip", headers=other_headers
        )
        assert res_a.status_code == 200
        assert res_b.status_code == 200
        with zipfile.ZipFile(io.BytesIO(res_a.content), "r") as zf_a:
            assert zf_a.namelist() == []
        with zipfile.ZipFile(io.BytesIO(res_b.content), "r") as zf_b:
            assert zf_b.namelist() == ["reads/Profile B Exclusive.md"]


def test_export_library_includes_replacement_value_and_disposition_across_formats(
    database,
) -> None:
    headers = authenticated_headers()
    with transaction() as con:
        con.execute(
            "INSERT INTO reads "
            "(title, author, rating, source, owned, book_format, purchase_price, "
            "replacement_value, disposition_status, deaccessioned_at, disposal_proceeds) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "Unhauled Edition",
                "Jane Collector",
                4.5,
                "manual",
                0,
                "print",
                "$24.00",
                "=$65.00",
                "sold",
                "2026-04-12",
                "+$14.00",
            ),
        )
        con.execute(
            "INSERT INTO candidates "
            "(title, author, status, owned, book_format, replacement_value, normalized_key) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                "Insured Hardcover",
                "Ada Writer",
                "saved",
                1,
                "print",
                "€35.00",
                "insured hardcover::ada writer",
            ),
        )

    with TestClient(app) as client:
        csv_res = client.get("/api/export/library?format=csv", headers=headers)
        assert csv_res.status_code == 200
        assert "Replacement Value" in LIBRARY_CSV_HEADERS
        assert "Disposition Status" in LIBRARY_CSV_HEADERS
        assert "Deaccessioned At" in LIBRARY_CSV_HEADERS
        assert "Disposal Proceeds" in LIBRARY_CSV_HEADERS
        by_title = {
            row["Title"]: row for row in csv.DictReader(io.StringIO(csv_res.text))
        }
        assert by_title["Unhauled Edition"]["Replacement Value"] == "'=$65.00"
        assert by_title["Unhauled Edition"]["Disposition Status"] == "sold"
        assert by_title["Unhauled Edition"]["Deaccessioned At"] == "2026-04-12"
        assert by_title["Unhauled Edition"]["Disposal Proceeds"] == "'+$14.00"
        assert by_title["Insured Hardcover"]["Replacement Value"] == "€35.00"
        assert by_title["Insured Hardcover"]["Disposition Status"] == ""

        json_res = client.get("/api/export/library?format=json", headers=headers)
        assert json_res.status_code == 200
        payload = json_res.json()
        reads_by_title = {item["title"]: item for item in payload["reads"]}
        assert reads_by_title["Unhauled Edition"]["replacement_value"] == "=$65.00"
        assert reads_by_title["Unhauled Edition"]["disposition_status"] == "sold"
        assert reads_by_title["Unhauled Edition"]["deaccessioned_at"] == "2026-04-12"
        assert reads_by_title["Unhauled Edition"]["disposal_proceeds"] == "+$14.00"

        md_res = client.get("/api/export/library?format=markdown_zip", headers=headers)
        assert md_res.status_code == 200
        with zipfile.ZipFile(io.BytesIO(md_res.content), "r") as zf:
            note = zf.read("reads/Unhauled Edition.md").decode("utf-8")
            assert 'replacement_value: "=$65.00"' in note
            assert 'disposition_status: "sold"' in note
            assert 'deaccessioned_at: "2026-04-12"' in note
            assert 'disposal_proceeds: "+$14.00"' in note


def test_export_library_html_endpoint_escaping_offline_and_tenancy(database) -> None:
    admin_headers = authenticated_headers()
    _seed_sample_library()

    with transaction() as con:
        cur = con.execute(
            "INSERT INTO reads (title, author, rating, read_at, review, tags, source) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                '<script>alert("xss")</script> & "Quotes"',
                "Author <img src=x onerror=alert(1)>",
                4.5,
                "2025-04-01",
                "Closing </script><script>evil()</script> review.",
                json.dumps(["<b>tag</b>"]),
                "manual",
            ),
        )
        xss_read_id = int(cur.lastrowid)
        con.execute(
            "INSERT INTO book_quotes (read_id, quote_text, location_type, location_value, note) "
            "VALUES (?, ?, ?, ?, ?)",
            (
                xss_read_id,
                "Quote with </script> and <em>markup</em>.",
                "page",
                "12",
                "Note with <svg onload=alert(1)>",
            ),
        )

    other_account = profiles.create_account("reader-html-b", "Another-Valid-Pass-99!")
    profiles.update_password(other_account["id"], "Another-Valid-Pass-99!")
    with profile_scope(other_account["profile_id"]):
        initialize(seed_demo=False)
        with transaction() as con:
            con.execute(
                "INSERT INTO reads (title, author, rating, source) VALUES (?, ?, ?, ?)",
                ("HTML Profile B Only", "Author B", 5.0, "manual"),
            )
    other_session_id, _ = profiles.create_session(other_account["id"])
    other_headers = {"x-bookward-session": other_session_id}

    with TestClient(app) as client:
        res = client.get("/api/export/library?format=html", headers=admin_headers)
        assert res.status_code == 200
        assert res.headers["content-type"] == "text/html; charset=utf-8"
        assert res.headers["cache-control"] == "private, no-store"
        assert re.match(
            r'^attachment; filename="bookward-library-\d{4}-\d{2}-\d{2}\.html"$',
            res.headers["content-disposition"],
        )

        doc = res.text
        assert doc.startswith("<!DOCTYPE html>")
        assert "The Left Hand of Darkness" in doc
        assert "Piranesi" in doc
        assert "Endless Tome" in doc
        assert "HTML Profile B Only" not in doc

        # User-authored HTML must be escaped and </script> neutralized in JSON.
        assert '<script>alert("xss")</script>' not in doc
        assert "&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;" in doc
        assert "<img src=x onerror=alert(1)>" not in doc
        assert "<svg onload=alert(1)>" not in doc
        assert "Closing </script><script>evil()</script>" not in doc

        # Embedded JSON must parse cleanly and not contain unescaped closing script tags.
        match = re.search(
            r'<script id="bookward-catalog-data" type="application/json">(.*?)</script>',
            doc,
            flags=re.DOTALL,
        )
        assert match is not None
        raw_embedded = match.group(1)
        assert "</script>" not in raw_embedded.lower()
        catalog_data = json.loads(raw_embedded)
        assert catalog_data["counts"]["reads"] == 3
        assert catalog_data["counts"]["shortlist"] == 2
        assert catalog_data["counts"]["decisions"] == 3
        assert catalog_data["counts"]["all"] == 8

        # Zero external resource URLs (no external stylesheets, scripts, fonts, or images).
        assert not re.search(r'<link\b[^>]+href=', doc, flags=re.IGNORECASE)
        assert not re.search(r'<script\b[^>]+src=', doc, flags=re.IGNORECASE)
        assert not re.search(r'<img\b[^>]+src=', doc, flags=re.IGNORECASE)
        assert "https://" not in doc
        assert "http://" not in doc

        res_b = client.get("/api/export/library?format=html", headers=other_headers)
        assert res_b.status_code == 200
        assert "HTML Profile B Only" in res_b.text
        assert "The Left Hand of Darkness" not in res_b.text


def test_export_library_html_empty_payload() -> None:
    html_doc = export_library_html(
        {
            "exported_at": "2026-05-10T14:30:00Z",
            "reads": [],
            "shortlist": [],
            "decisions": [],
        }
    )
    assert "No books are in this library export yet." in html_doc
    assert "0 books" in html_doc


def test_export_library_markdown_zip_presets_filename_patterns_and_folder_layouts(
    database,
) -> None:
    headers = authenticated_headers()
    _seed_sample_library()

    with TestClient(app) as client:
        # Default call remains identical to explicit default parameters.
        default_res = client.get(
            "/api/export/library?format=markdown_zip", headers=headers
        )
        explicit_default_res = client.get(
            "/api/export/library?format=markdown_zip&pkm_preset=obsidian&filename_pattern=title&folder_layout=status",
            headers=headers,
        )
        assert default_res.status_code == 200
        assert explicit_default_res.status_code == 200
        with (
            zipfile.ZipFile(io.BytesIO(default_res.content), "r") as zf_def,
            zipfile.ZipFile(io.BytesIO(explicit_default_res.content), "r") as zf_exp,
        ):
            assert zf_def.namelist() == zf_exp.namelist()
            for name in zf_def.namelist():
                assert zf_def.read(name) == zf_exp.read(name)

        # Logseq preset: top-of-file key:: value properties and indented bullet sections.
        logseq_res = client.get(
            "/api/export/library?format=markdown_zip&pkm_preset=logseq",
            headers=headers,
        )
        assert logseq_res.status_code == 200
        with zipfile.ZipFile(io.BytesIO(logseq_res.content), "r") as zf:
            lh_text = zf.read("reads/The Left Hand of Darkness.md").decode("utf-8")
            assert not lh_text.startswith("---")
            assert "title:: The Left Hand of Darkness\n" in lh_text
            assert "author:: Ursula K. Le Guin\n" in lh_text
            assert "status:: read\n" in lh_text
            assert "rating:: 5\n" in lh_text
            assert "read_at:: 2025-01-15\n" in lh_text
            assert "tags:: sci-fi-classics, winter\n" in lh_text
            assert "\n- # The Left Hand of Darkness\n" in lh_text
            assert "  - *by Ursula K. Le Guin*\n" in lh_text
            assert "- ## Review\n  - Still unmatched.\n" in lh_text
            assert "- ## Reading History\n" in lh_text

        # Minimal preset: only core title, author, status, rating, read_at, and tags in frontmatter.
        minimal_res = client.get(
            "/api/export/library?format=markdown_zip&pkm_preset=minimal",
            headers=headers,
        )
        assert minimal_res.status_code == 200
        with zipfile.ZipFile(io.BytesIO(minimal_res.content), "r") as zf:
            lh_text = zf.read("reads/The Left Hand of Darkness.md").decode("utf-8")
            fm, body = _parse_frontmatter(lh_text)
            assert set(fm.keys()) == {
                "title",
                "author",
                "status",
                "rating",
                "read_at",
                "tags",
            }
            assert fm["title"] == "The Left Hand of Darkness"
            assert fm["author"] == "Ursula K. Le Guin"
            assert fm["status"] == "read"
            assert fm["rating"] == 5
            assert fm["read_at"] == "2025-01-15"
            assert fm["tags"] == ["sci-fi-classics", "winter"]
            assert "## Review\n\nStill unmatched." in body

        # Author - Title filename pattern.
        author_title_res = client.get(
            "/api/export/library?format=markdown_zip&filename_pattern=author_title",
            headers=headers,
        )
        assert author_title_res.status_code == 200
        with zipfile.ZipFile(io.BytesIO(author_title_res.content), "r") as zf:
            names = zf.namelist()
            assert "reads/Ursula K. Le Guin - The Left Hand of Darkness.md" in names
            assert "shortlist/Susanna Clarke - Piranesi.md" in names
            assert "decisions/A. Writer - Endless Tome.md" in names

        # Year - Title filename pattern + flat folder layout.
        year_flat_res = client.get(
            "/api/export/library?format=markdown_zip&filename_pattern=year_title&folder_layout=flat",
            headers=headers,
        )
        assert year_flat_res.status_code == 200
        with zipfile.ZipFile(io.BytesIO(year_flat_res.content), "r") as zf:
            names = zf.namelist()
            assert all("/" not in name for name in names)
            assert "2025 - The Left Hand of Darkness.md" in names
            assert "2020 - Piranesi.md" in names
            assert "1974 - The Dispossessed.md" in names
            assert "2025 - Endless Tome.md" in names

        # Invalid parameters return HTTP 400.
        for query in (
            "format=markdown_zip&pkm_preset=roam",
            "format=markdown_zip&filename_pattern=isbn_title",
            "format=markdown_zip&folder_layout=by_year",
            "format=xml",
        ):
            bad_res = client.get(f"/api/export/library?{query}", headers=headers)
            assert bad_res.status_code == 400, f"Expected 400 for {query}"


def test_export_library_markdown_zip_flat_collision_and_year_fallback_sanitization() -> None:
    payload = {
        "exported_at": "2026-05-10T14:30:00Z",
        "reads": [
            {"title": "Dune", "author": "Frank Herbert", "read_at": ""},
            {"title": "CON", "author": "../evil", "read_at": "2025-01-01"},
        ],
        "shortlist": [
            {"title": "Dune", "author": "Frank Herbert", "status": "saved"},
        ],
        "decisions": [],
    }

    flat_zip = export_library_markdown_zip(
        payload,
        filename_pattern="year_title",
        folder_layout="flat",
    )
    with zipfile.ZipFile(io.BytesIO(flat_zip), "r") as zf:
        names = zf.namelist()
        assert names == ["Dune.md", "2025 - CON.md", "Dune-2.md"]
        for name in names:
            assert "/" not in name
            assert ".." not in name

    author_zip = export_library_markdown_zip(
        payload,
        filename_pattern="author_title",
        folder_layout="flat",
    )
    with zipfile.ZipFile(io.BytesIO(author_zip), "r") as zf:
        names = zf.namelist()
        assert len(names) == 3
        for name in names:
            assert "/" not in name
            assert ".." not in name
        assert "Frank Herbert - Dune.md" in names
        assert "Frank Herbert - Dune-2.md" in names

