from __future__ import annotations

import csv
import io
import json
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from auth_helpers import authenticated_headers

from afterword_engine import profiles
from afterword_engine.config import settings
from afterword_engine.database import (
    connect,
    earliest_completion_read_at_map,
    initialize,
    sync_read_from_completions,
    transaction,
    upsert_read_completion,
)
from afterword_engine.ingestion import import_csv, preview_csv
from afterword_engine.library_export import LIBRARY_CSV_HEADERS, export_library_csv
from afterword_engine.main import app


@pytest.fixture()
def database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_path = tmp_path / "csv-mapper-roundtrip.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    monkeypatch.setenv("AFTERWORD_DB", str(db_path))
    monkeypatch.setattr(settings, "backup_dir", str(tmp_path / "backups"))
    initialize(seed_demo=False)
    profiles.initialize_auth()
    return str(db_path)


def test_export_library_csv_emits_stable_bookward_ids_and_neutralizes_formulas(database):
    with transaction() as con:
        cur_read = con.execute(
            "INSERT INTO reads (title, author, rating, read_at, source, tags, owned) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                "The Left Hand of Darkness",
                "Ursula K. Le Guin",
                5.0,
                "2025-01-15",
                "manual",
                json.dumps(["sci-fi", "winter"]),
                1,
            ),
        )
        read_id = int(cur_read.lastrowid)
        cur_shortlist = con.execute(
            "INSERT INTO candidates (title, author, status, normalized_key) "
            "VALUES (?, ?, 'saved', ?)",
            ("Piranesi", "Susanna Clarke", "piranesi::susanna clarke"),
        )
        shortlist_id = int(cur_shortlist.lastrowid)

    assert LIBRARY_CSV_HEADERS[0] == "Title"
    assert "Bookward ID" in LIBRARY_CSV_HEADERS
    csv_text = export_library_csv()
    rows = list(csv.DictReader(io.StringIO(csv_text)))
    by_title = {r["Title"]: r for r in rows}
    assert by_title["The Left Hand of Darkness"]["Bookward ID"] == f"read:{read_id}"
    assert by_title["Piranesi"]["Bookward ID"] == f"shortlist:{shortlist_id}"

    # Verify formula prefix neutralization on Bookward ID as well
    neutralized_csv = export_library_csv(
        {
            "reads": [{"bookward_id": "=HYPERLINK(\"x\")", "title": "Safe", "author": "Auth"}],
            "shortlist": [],
            "decisions": [],
        }
    )
    neutralized_rows = list(csv.DictReader(io.StringIO(neutralized_csv)))
    assert neutralized_rows[0]["Bookward ID"] == "'=HYPERLINK(\"x\")"


def test_custom_csv_unrecognized_headers_preview_and_column_map_import(database):
    custom_csv = (
        "Book Name,Creator Name,My Score,Shelves,Internal Code\n"
        "The Left Hand of Darkness,Ursula K. Le Guin,5,\"sci-fi, winter\",LIB-001\n"
        "Piranesi,Susanna Clarke,4.5,fantasy,LIB-002\n"
        "Dune,Frank Herbert,4,classic,LIB-003\n"
        "Hyperion,Dan Simmons,5,space-opera,LIB-004\n"
    ).encode("utf-8")

    with TestClient(app, headers=authenticated_headers()) as client:
        # 1. Preview without column_map returns detected headers, 3 sample values, and suggestions
        preview_res = client.post(
            "/api/import/csv/preview",
            files={"file": ("libib-export.csv", custom_csv, "text/csv")},
        )
        assert preview_res.status_code == 200, preview_res.text
        preview_data = preview_res.json()
        assert preview_data["needs_column_mapping"] is True
        assert preview_data["detected_headers"] == [
            "Book Name",
            "Creator Name",
            "My Score",
            "Shelves",
            "Internal Code",
        ]
        assert preview_data["total_rows"] == 4
        by_header = {col["header"]: col for col in preview_data["sample_columns"]}
        assert by_header["Book Name"]["samples"] == [
            "The Left Hand of Darkness",
            "Piranesi",
            "Dune",
        ]
        assert by_header["Book Name"]["suggested_field"] == "title"
        assert by_header["Creator Name"]["suggested_field"] == "author"
        assert by_header["My Score"]["suggested_field"] == "rating"
        assert by_header["Shelves"]["suggested_field"] == "tags"
        assert by_header["Internal Code"]["suggested_field"] == ""

        # 2. Preview and import with only Title mapped (Author optional, extra columns ignored)
        title_only_map = json.dumps(
            {
                "Book Name": "title",
                "Creator Name": "ignore",
                "My Score": "rating",
                "Shelves": "tags",
                "Internal Code": "ignore",
            }
        )
        mapped_preview = client.post(
            "/api/import/csv/preview",
            files={"file": ("libib-export.csv", custom_csv, "text/csv")},
            data={"column_map": title_only_map},
        )
        assert mapped_preview.status_code == 200, mapped_preview.text
        mapped_data = mapped_preview.json()
        assert mapped_data["needs_column_mapping"] is False
        assert mapped_data["ready_to_import"] == 4
        assert mapped_data["items"][0]["title"] == "The Left Hand of Darkness"
        assert mapped_data["items"][0]["author"] == ""
        assert mapped_data["items"][0]["rating"] == 5.0
        assert mapped_data["items"][0]["tags"] == ["sci-fi", "winter"]

        import_res = client.post(
            "/api/import/csv",
            files={"file": ("libib-export.csv", custom_csv, "text/csv")},
            data={"column_map": title_only_map},
        )
        assert import_res.status_code == 200, import_res.text
        assert import_res.json()["imported"] == 4
        with connect() as con:
            rows = con.execute("SELECT title, author, rating FROM reads ORDER BY id").fetchall()
            assert len(rows) == 4
            assert rows[0]["title"] == "The Left Hand of Darkness"
            assert rows[0]["author"] == ""
            assert rows[0]["rating"] == 5.0


def test_column_map_and_conflict_mode_strict_validation(database):
    payload = b"Book Name,Creator Name\nDune,Frank Herbert\n"
    with TestClient(app, headers=authenticated_headers()) as client:
        # Malformed JSON
        res = client.post(
            "/api/import/csv/preview",
            files={"file": ("bad.csv", payload, "text/csv")},
            data={"column_map": "{not-json"},
        )
        assert res.status_code == 400

        # Unknown target field
        res = client.post(
            "/api/import/csv",
            files={"file": ("bad.csv", payload, "text/csv")},
            data={"column_map": json.dumps({"Book Name": "title", "Creator Name": "made_up_field"})},
        )
        assert res.status_code == 400
        assert "Unknown column_map target field" in res.json()["detail"]

        # Missing Title mapping
        res = client.post(
            "/api/import/csv",
            files={"file": ("bad.csv", payload, "text/csv")},
            data={"column_map": json.dumps({"Creator Name": "author"})},
        )
        assert res.status_code == 400
        assert "title" in res.json()["detail"].lower()

        # Invalid conflict_mode
        res = client.post(
            "/api/import/csv",
            files={"file": ("bad.csv", payload, "text/csv")},
            data={
                "column_map": json.dumps({"Book Name": "title"}),
                "conflict_mode": "clobber_all",
            },
        )
        assert res.status_code == 400
        assert "conflict_mode" in res.json()["detail"]


def test_bookward_id_roundtrip_replace_fill_missing_and_merge_modes(database):
    with transaction() as con:
        cur = con.execute(
            "INSERT INTO reads "
            "(title, author, rating, read_at, review, tags, owned, narrator, moods, pace, source) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "Left Hand of Darknes",
                "Ursula K. Le Guin",
                4.0,
                "2025-01-15",
                "Original review",
                json.dumps(["sci-fi", "stale-tag"]),
                1,
                None,
                json.dumps(["reflective"]),
                "medium",
                "manual",
            ),
        )
        read_id = int(cur.lastrowid)

    exported_csv = export_library_csv()
    reader = csv.DictReader(io.StringIO(exported_csv))
    fieldnames = list(reader.fieldnames or [])
    rows = list(reader)
    assert len(rows) == 1
    assert rows[0]["Bookward ID"] == f"read:{read_id}"

    # 1. Test fill_missing: tries to change title, rating, review, tags, and fills blank Narrator
    fill_row = dict(rows[0])
    fill_row["Title"] = "Should Not Overwrite"
    fill_row["Rating"] = "2"
    fill_row["Review"] = "Should not overwrite review"
    fill_row["Tags"] = "new-tag"
    fill_row["Narrator"] = "George Guidall"
    buf_fill = io.StringIO()
    w_fill = csv.DictWriter(buf_fill, fieldnames=fieldnames)
    w_fill.writeheader()
    w_fill.writerow(fill_row)
    fill_bytes = buf_fill.getvalue().encode("utf-8")

    # Preview reports matched_existing=1, matched_by_id=1, new_books=0
    preview = preview_csv(fill_bytes)
    assert preview["matched_existing"] == 1
    assert preview["matched_by_id"] == 1
    assert preview["new_books"] == 0

    import_csv(fill_bytes, conflict_mode="fill_missing")
    with connect() as con:
        all_reads = con.execute("SELECT * FROM reads").fetchall()
        assert len(all_reads) == 1
        r = all_reads[0]
        assert r["id"] == read_id
        assert r["title"] == "Left Hand of Darknes"
        assert r["rating"] == 4.0
        assert r["review"] == "Original review"
        assert json.loads(r["tags"]) == ["sci-fi", "stale-tag"]
        assert r["narrator"] == "George Guidall"

    # 2. Test replace: renames title, removes stale-tag, updates rating, unsets owned, replaces moods
    replace_row = dict(rows[0])
    replace_row["Title"] = "The Left Hand of Darkness"
    replace_row["Rating"] = "5"
    replace_row["Tags"] = "sci-fi"
    replace_row["Owned"] = "false"
    replace_row["Moods"] = "hopeful"
    replace_row["Narrator"] = "George Guidall"
    buf_replace = io.StringIO()
    w_replace = csv.DictWriter(buf_replace, fieldnames=fieldnames)
    w_replace.writeheader()
    w_replace.writerow(replace_row)
    replace_bytes = buf_replace.getvalue().encode("utf-8")

    import_csv(replace_bytes, conflict_mode="replace")
    with connect() as con:
        all_reads = con.execute("SELECT * FROM reads").fetchall()
        assert len(all_reads) == 1
        r = all_reads[0]
        assert r["id"] == read_id
        assert r["title"] == "The Left Hand of Darkness"
        assert r["rating"] == 5.0
        assert json.loads(r["tags"]) == ["sci-fi"]
        assert r["owned"] == 0
        assert json.loads(r["moods"]) == ["hopeful"]

    # 3. Test default merge: unions tags and keeps owned sticky when owned=true is imported
    merge_row = dict(replace_row)
    merge_row["Tags"] = "favorites"
    merge_row["Owned"] = "true"
    buf_merge = io.StringIO()
    w_merge = csv.DictWriter(buf_merge, fieldnames=fieldnames)
    w_merge.writeheader()
    w_merge.writerow(merge_row)
    import_csv(buf_merge.getvalue().encode("utf-8"))  # default conflict_mode='merge'
    with connect() as con:
        all_reads = con.execute("SELECT * FROM reads").fetchall()
        assert len(all_reads) == 1
        r = all_reads[0]
        assert set(json.loads(r["tags"])) == {"sci-fi", "favorites"}
        assert r["owned"] == 1


def test_publisher_and_imprint_mapping_respects_replace_mode(database):
    with transaction() as con:
        cursor = con.execute(
            "INSERT INTO reads (title, author, publisher, imprint, source) "
            "VALUES (?, ?, ?, ?, ?)",
            ("Dune", "Frank Herbert", "Old Publisher", "Old Imprint", "manual"),
        )
        read_id = int(cursor.lastrowid)

    mapped_csv = (
        "Bookward Key,Book Name,Publishing House,Publisher Imprint\n"
        f"read:{read_id},Dune,New Publisher,New Imprint\n"
    ).encode("utf-8")
    column_map = {
        "Bookward Key": "bookward_id",
        "Book Name": "title",
        "Publishing House": "publisher",
        "Publisher Imprint": "imprint",
    }

    mapped_preview = preview_csv(mapped_csv)
    assert mapped_preview["needs_column_mapping"] is True
    suggested = mapped_preview["suggested_column_map"]
    assert suggested["Publishing House"] == "publisher"
    assert suggested["Publisher Imprint"] == "imprint"

    import_csv(mapped_csv, column_map=column_map, conflict_mode="replace")
    with connect() as con:
        row = con.execute(
            "SELECT publisher, imprint FROM reads WHERE id=?", (read_id,)
        ).fetchone()
        assert row["publisher"] == "New Publisher"
        assert row["imprint"] == "New Imprint"

    # An explicit blank column in replace mode clears the existing values.
    blank_csv = (
        "Title,Author,Bookward ID,Publisher,Imprint\n"
        f"Dune,Frank Herbert,read:{read_id},,\n"
    ).encode("utf-8")
    import_csv(blank_csv, conflict_mode="replace")
    with connect() as con:
        row = con.execute(
            "SELECT publisher, imprint FROM reads WHERE id=?", (read_id,)
        ).fetchone()
        assert row["publisher"] is None
        assert row["imprint"] is None


def test_legacy_bookward_csv_without_bookward_id_imports_unchanged(database):
    legacy_csv = (
        "Title,Author,Rating,Status,Date Read,Tags,Shortlist Position,Exclude From Recommendations\n"
        "Piranesi,Susanna Clarke,5,read,2025-02-01,fantasy,,false\n"
    ).encode("utf-8")
    preview = preview_csv(legacy_csv)
    assert preview["needs_column_mapping"] is False
    assert preview["ready_to_import"] == 1
    result = import_csv(legacy_csv)
    assert result["imported"] == 1


def test_replace_mode_blank_author_preserves_author_metadata_and_unrelated_candidates(database):
    from afterword_engine.quality import QUALITY_VERSION, reconcile_hidden_candidates

    with transaction() as con:
        cur = con.execute(
            "INSERT INTO reads "
            "(title, author, additional_authors, rating, review, tags, openlibrary_work_id, source) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "Dune",
                "Frank Herbert",
                "Brian Herbert",
                4.0,
                "Initial notes",
                json.dumps(["sci-fi"]),
                "OL893415W",
                "manual",
            ),
        )
        read_id = int(cur.lastrowid)
        con.execute(
            "INSERT INTO read_metadata "
            "(read_id, identity_hash, description, genres, verified_work_id, identity_provider, identity_provider_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                read_id,
                "dune-hash",
                "Desert planet classic",
                json.dumps(["Science Fiction"]),
                "OL893415W",
                "openlibrary",
                "OL893415W",
            ),
        )
        cand_cur = con.execute(
            "INSERT INTO candidates (title, author, status, normalized_key) "
            "VALUES (?, ?, 'new', ?)",
            ("Dune", "Someone Else", "dune::someone else"),
        )
        unrelated_cand_id = int(cand_cur.lastrowid)
        con.execute(
            "INSERT OR REPLACE INTO candidate_quality "
            "(candidate_id, quality_status, quality_score, flags_json, audit_version) "
            "VALUES (?, 'accepted', 0.9, '[]', ?)",
            (unrelated_cand_id, QUALITY_VERSION),
        )

    blank_author_csv = (
        "Bookward Key,Book Name,Creator Name,My Score,Shelves,My Notes\n"
        f"read:{read_id},Dune,,5,favorites,Updated notes\n"
    ).encode("utf-8")
    column_map = {
        "Bookward Key": "bookward_id",
        "Book Name": "title",
        "Creator Name": "author",
        "My Score": "rating",
        "Shelves": "tags",
        "My Notes": "notes",
    }

    import_csv(blank_author_csv, column_map=column_map, conflict_mode="replace")

    with transaction() as con:
        reconcile_hidden_candidates(con)

    with connect() as con:
        read_row = con.execute(
            "SELECT title, author, additional_authors, rating, review, tags, openlibrary_work_id "
            "FROM reads WHERE id=?",
            (read_id,),
        ).fetchone()
        assert read_row["title"] == "Dune"
        assert read_row["author"] == "Frank Herbert"
        assert read_row["additional_authors"] == "Brian Herbert"
        assert read_row["rating"] == 5.0
        assert read_row["review"] == "Updated notes"
        assert json.loads(read_row["tags"]) == ["favorites"]
        assert read_row["openlibrary_work_id"] == "OL893415W"

        meta_row = con.execute(
            "SELECT description, genres, verified_work_id FROM read_metadata WHERE read_id=?",
            (read_id,),
        ).fetchone()
        assert meta_row is not None
        assert meta_row["description"] == "Desert planet classic"
        assert json.loads(meta_row["genres"]) == ["Science Fiction"]
        assert meta_row["verified_work_id"] == "OL893415W"

        cand_row = con.execute(
            "SELECT status FROM candidates WHERE id=?", (unrelated_cand_id,)
        ).fetchone()
        assert cand_row["status"] == "new"

    # A non-empty replacement author still updates reads.author and refreshes catalog support.
    new_author_csv = (
        "Bookward Key,Book Name,Creator Name,My Score\n"
        f"read:{read_id},Dune,Different Author,4\n"
    ).encode("utf-8")
    import_csv(
        new_author_csv,
        column_map={
            "Bookward Key": "bookward_id",
            "Book Name": "title",
            "Creator Name": "author",
            "My Score": "rating",
        },
        conflict_mode="replace",
    )
    with connect() as con:
        read_row = con.execute(
            "SELECT author, additional_authors, openlibrary_work_id FROM reads WHERE id=?",
            (read_id,),
        ).fetchone()
        assert read_row["author"] == "Different Author"
        assert read_row["additional_authors"] == ""
        assert read_row["openlibrary_work_id"] == ""
        meta_row = con.execute(
            "SELECT verified_work_id FROM read_metadata WHERE read_id=?",
            (read_id,),
        ).fetchone()
        assert meta_row is None


def test_title_only_mapped_csv_import_keeps_named_author_candidates_new(database):
    from afterword_engine.quality import QUALITY_VERSION, reconcile_hidden_candidates

    named_candidates: list[int] = []
    with transaction() as con:
        for author in ("Marilynne Robinson", "Toni Morrison", "Harlan Coben"):
            cur = con.execute(
                "INSERT INTO candidates (title, author, status, normalized_key) "
                "VALUES (?, ?, 'new', ?)",
                ("Home", author, f"home::{author.lower()}"),
            )
            cid = int(cur.lastrowid)
            named_candidates.append(cid)
            con.execute(
                "INSERT OR REPLACE INTO candidate_quality "
                "(candidate_id, quality_status, quality_score, flags_json, audit_version) "
                "VALUES (?, 'accepted', 0.9, '[]', ?)",
                (cid, QUALITY_VERSION),
            )

    title_only_csv = b"Book Name,My Score\nHome,5\n"
    result = import_csv(
        title_only_csv,
        column_map={"Book Name": "title", "My Score": "rating"},
    )
    assert result["imported"] == 1

    with transaction() as con:
        reconcile_hidden_candidates(con)

    with connect() as con:
        read_row = con.execute(
            "SELECT title, author, rating FROM reads WHERE title='Home'"
        ).fetchone()
        assert read_row is not None
        assert read_row["author"] == ""
        assert read_row["rating"] == 5.0
        for cid in named_candidates:
            cand_row = con.execute(
                "SELECT status FROM candidates WHERE id=?", (cid,)
            ).fetchone()
            assert cand_row["status"] == "new"


def test_replace_mode_clears_rating_and_review_on_latest_completion(database):
    initial_csv = (
        "Title,Author,Rating,Status,Date Read,Review\n"
        "Piranesi,Susanna Clarke,5,read,2024-01-10,Great book\n"
    ).encode("utf-8")
    import_csv(initial_csv)

    exported_csv = export_library_csv()
    reader = csv.DictReader(io.StringIO(exported_csv))
    fieldnames = list(reader.fieldnames or [])
    rows = list(reader)
    assert len(rows) == 1
    read_id = int(rows[0]["Bookward ID"].split(":", 1)[1])

    replace_row = dict(rows[0])
    replace_row["Rating"] = ""
    replace_row["Review"] = ""
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=fieldnames)
    writer.writeheader()
    writer.writerow(replace_row)

    import_csv(buf.getvalue().encode("utf-8"), conflict_mode="replace")

    with transaction() as con:
        read_row = con.execute(
            "SELECT rating, read_at, review FROM reads WHERE id=?", (read_id,)
        ).fetchone()
        assert read_row["rating"] is None
        assert read_row["read_at"] == "2024-01-10"
        assert read_row["review"] == ""

        completions = con.execute(
            "SELECT read_at, rating, review FROM read_completions WHERE read_id=? ORDER BY id",
            (read_id,),
        ).fetchall()
        assert len(completions) == 1
        assert completions[0]["rating"] is None
        assert completions[0]["read_at"] == "2024-01-10"
        assert completions[0]["review"] == ""

        sync_read_from_completions(con, read_id)
        synced_row = con.execute(
            "SELECT rating, read_at, review FROM reads WHERE id=?", (read_id,)
        ).fetchone()
        assert synced_row["rating"] is None
        assert synced_row["read_at"] == "2024-01-10"
        assert synced_row["review"] == ""


def test_replace_mode_edits_date_read_forward_and_backward_in_place(database):
    initial_csv = (
        "Title,Author,Rating,Status,Date Read,Review\n"
        "Piranesi,Susanna Clarke,5,read,2024-01-10,Initial review\n"
    ).encode("utf-8")
    import_csv(initial_csv)

    exported_csv = export_library_csv()
    reader = csv.DictReader(io.StringIO(exported_csv))
    fieldnames = list(reader.fieldnames or [])
    rows = list(reader)
    assert len(rows) == 1
    read_id = int(rows[0]["Bookward ID"].split(":", 1)[1])

    def _reimport(date_read: str, rating: str) -> None:
        updated_row = dict(rows[0])
        updated_row["Date Read"] = date_read
        updated_row["Rating"] = rating
        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerow(updated_row)
        import_csv(buf.getvalue().encode("utf-8"), conflict_mode="replace")

    # Edit Date Read forward
    _reimport("2024-02-20", "3")
    with connect() as con:
        completions = [
            dict(r)
            for r in con.execute(
                "SELECT id, read_id, read_at, rating, review FROM read_completions WHERE read_id=?",
                (read_id,),
            ).fetchall()
        ]
        assert len(completions) == 1
        assert completions[0]["read_at"] == "2024-02-20"
        assert completions[0]["rating"] == 3.0
        assert earliest_completion_read_at_map(completions)[read_id] == "2024-02-20"

    # Edit Date Read backward
    _reimport("2023-06-01", "2")
    with transaction() as con:
        completions = [
            dict(r)
            for r in con.execute(
                "SELECT id, read_id, read_at, rating, review FROM read_completions WHERE read_id=?",
                (read_id,),
            ).fetchall()
        ]
        assert len(completions) == 1
        assert completions[0]["read_at"] == "2023-06-01"
        assert completions[0]["rating"] == 2.0
        assert completions[0]["review"] == "Initial review"
        assert earliest_completion_read_at_map(completions)[read_id] == "2023-06-01"

        sync_read_from_completions(con, read_id)
        synced_row = con.execute(
            "SELECT rating, read_at, review FROM reads WHERE id=?", (read_id,)
        ).fetchone()
        assert synced_row["read_at"] == "2023-06-01"
        assert synced_row["rating"] == 2.0
        assert synced_row["review"] == "Initial review"


def test_replace_mode_partial_csv_preserves_omitted_completion_fields(database):
    initial_csv = (
        "Title,Author,Rating,Status,Date Read,Review,Format,Narrator,Tags\n"
        "Piranesi,Susanna Clarke,4.5,read,2024-05-01,Keeper review,audiobook,Chiwetel Ejiofor,fantasy\n"
    ).encode("utf-8")
    import_csv(initial_csv)

    with connect() as con:
        read_id = int(con.execute("SELECT id FROM reads").fetchone()["id"])
        # Ensure book_format and narrator are populated on the completion row too
        con.execute(
            "UPDATE read_completions SET book_format=?, narrator=? WHERE read_id=?",
            ("audiobook", "Chiwetel Ejiofor", read_id),
        )
        con.commit()

    partial_csv = (
        "Bookward ID,Title,Author,Tags\n"
        f"read:{read_id},Piranesi,Susanna Clarke,favorites\n"
    ).encode("utf-8")
    import_csv(partial_csv, conflict_mode="replace")

    with connect() as con:
        read_row = con.execute(
            "SELECT rating, read_at, review, book_format, narrator, tags FROM reads WHERE id=?",
            (read_id,),
        ).fetchone()
        assert json.loads(read_row["tags"]) == ["favorites"]
        assert read_row["rating"] == 4.5
        assert read_row["read_at"] == "2024-05-01"
        assert read_row["review"] == "Keeper review"
        assert read_row["book_format"] == "audiobook"
        assert read_row["narrator"] == "Chiwetel Ejiofor"

        completions = con.execute(
            "SELECT read_at, rating, review, book_format, narrator FROM read_completions WHERE read_id=?",
            (read_id,),
        ).fetchall()
        assert len(completions) == 1
        assert completions[0]["rating"] == 4.5
        assert completions[0]["read_at"] == "2024-05-01"
        assert completions[0]["review"] == "Keeper review"
        assert completions[0]["book_format"] == "audiobook"
        assert completions[0]["narrator"] == "Chiwetel Ejiofor"


def test_replace_mode_preserves_older_reread_completions(database):
    with transaction() as con:
        cur = con.execute(
            "INSERT INTO reads (title, author, rating, read_at, review, source) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            ("Dune", "Frank Herbert", 5.0, "2024-08-15", "Second read", "manual"),
        )
        read_id = int(cur.lastrowid)
        upsert_read_completion(
            con,
            read_id,
            read_at="2022-03-01",
            rating=4.0,
            review="First read",
            source="manual",
        )
        upsert_read_completion(
            con,
            read_id,
            read_at="2024-08-15",
            rating=5.0,
            review="Second read",
            source="manual",
        )

    exported_csv = export_library_csv()
    reader = csv.DictReader(io.StringIO(exported_csv))
    fieldnames = list(reader.fieldnames or [])
    rows = list(reader)
    assert len(rows) == 1

    replace_row = dict(rows[0])
    replace_row["Date Read"] = "2024-09-01"
    replace_row["Rating"] = "4.5"
    replace_row["Review"] = "Updated second read"
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=fieldnames)
    writer.writeheader()
    writer.writerow(replace_row)

    import_csv(buf.getvalue().encode("utf-8"), conflict_mode="replace")

    with connect() as con:
        completions = con.execute(
            "SELECT read_at, rating, review FROM read_completions WHERE read_id=? ORDER BY read_at",
            (read_id,),
        ).fetchall()
        assert len(completions) == 2
        assert completions[0]["read_at"] == "2022-03-01"
        assert completions[0]["rating"] == 4.0
        assert completions[0]["review"] == "First read"
        assert completions[1]["read_at"] == "2024-09-01"
        assert completions[1]["rating"] == 4.5
        assert completions[1]["review"] == "Updated second read"

