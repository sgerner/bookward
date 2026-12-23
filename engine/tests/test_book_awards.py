from __future__ import annotations

import csv
import io
import json
import sqlite3
import zipfile

import pytest
from fastapi.testclient import TestClient

from auth_helpers import authenticated_headers

from afterword_engine.book_awards import (
    create_book_award,
    format_award_display,
    format_awards_for_csv,
    normalize_award_year,
    normalize_honor_level,
    parse_librarything_awards,
)
from afterword_engine.book_link_transfers import (
    transfer_book_links_in_connection,
)
from afterword_engine.config import settings
from afterword_engine.database import (
    BOOK_AWARDS_MIGRATION_VERSION,
    connect,
    initialize,
    mutate_saved_filter_presets,
    private_settings,
    reset_profile_history,
    row,
    rows,
    transaction,
)
from afterword_engine.digest import digest_preview
from afterword_engine.ingestion import (
    _upsert_goodreads_shelf_items,
    import_csv,
    preview_csv,
)
from afterword_engine.library_export import (
    LIBRARY_CSV_HEADERS,
    export_library_csv,
    export_library_json,
    export_library_markdown_zip,
)
from afterword_engine.main import app


@pytest.fixture
def database():
    initialize(seed_demo=False)


def _seed_source_and_candidate(
    title: str = "Orbital",
    author: str = "Samantha Harvey",
    status: str = "recommended",
) -> tuple[int, int]:
    with transaction() as con:
        existing_source = con.execute(
            "SELECT id FROM sources WHERE url='https://awards.example.test/feed.xml'"
        ).fetchone()
        if existing_source is not None:
            source_id = int(existing_source["id"])
        else:
            source_id = int(
                con.execute(
                    "INSERT INTO sources(name, url, kind, enabled, is_default) "
                    "VALUES('Awards Test Feed', 'https://awards.example.test/feed.xml', 'rss', 1, 0)"
                ).lastrowid
            )
        source_url = f"https://awards.example.test/{title.lower().replace(' ', '-')}"
        candidate_id = int(
            con.execute(
                "INSERT INTO candidates(title, author, description, genres, source_url, source_id, normalized_key, status, score) "
                "VALUES(?, ?, 'Award-winning speculative novel.', '[\"Science fiction\"]', ?, ?, ?, ?, 85.0)",
                (
                    title,
                    author,
                    source_url,
                    source_id,
                    f"{title.lower()}::{author.lower()}",
                    status,
                ),
            ).lastrowid
        )
        con.execute(
            "INSERT OR REPLACE INTO candidate_quality(candidate_id, quality_status) VALUES(?, 'accepted')",
            (candidate_id,),
        )
    return source_id, candidate_id


def _seed_read(title: str = "Piranesi", author: str = "Susanna Clarke") -> int:
    with transaction() as con:
        return int(
            con.execute(
                "INSERT INTO reads(title, author, rating, source) VALUES(?, ?, 5.0, 'manual')",
                (title, author),
            ).lastrowid
        )


def test_book_awards_migration_77_fresh_and_upgrade(tmp_path, monkeypatch):
    db_path = tmp_path / "awards_upgrade.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)

    with connect() as con:
        version = int(
            con.execute("SELECT MAX(version) AS v FROM schema_migrations").fetchone()["v"]
        )
        assert version >= BOOK_AWARDS_MIGRATION_VERSION
        tables = {
            item["name"]
            for item in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        assert "book_awards" in tables

    # Simulate an upgrade from before awards by dropping book_awards and deleting migration 77.
    with sqlite3.connect(db_path) as raw:
        raw.execute("DROP TABLE book_awards")
        raw.execute(
            "DELETE FROM schema_migrations WHERE version >= ?",
            (BOOK_AWARDS_MIGRATION_VERSION,),
        )
        raw.commit()

    initialize(seed_demo=False)
    with connect() as con:
        assert (
            con.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='book_awards'"
            ).fetchone()
            is not None
        )
        indexes = {
            item["name"]
            for item in con.execute(
                "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='book_awards'"
            ).fetchall()
        }
        assert {
            "idx_book_awards_candidate_id",
            "idx_book_awards_read_id",
            "idx_book_awards_name_honor",
        }.issubset(indexes)


def test_book_award_validation_and_librarything_parsing():
    assert normalize_award_year(None) is None
    assert normalize_award_year("") is None
    assert normalize_award_year(2024) == 2024
    assert normalize_award_year("1985") == 1985

    for invalid_year in (True, False, 999, 10000, "24", "20245", "٢٠٢٤", "abc"):
        try:
            normalize_award_year(invalid_year)
        except ValueError:
            pass
        else:
            raise AssertionError(f"Expected ValueError for {invalid_year!r}")

    assert normalize_honor_level("Winner") == "winner"
    assert normalize_honor_level("  shortlist ") == "shortlist"
    try:
        normalize_honor_level("gold_medal")
    except ValueError:
        pass
    else:
        raise AssertionError("Expected ValueError for invalid honor level")

    parsed = parse_librarything_awards(
        "Hugo Award (2024, Winner, Best Novel); Booker Prize 2023 Shortlist | Pulitzer Prize Finalist"
    )
    assert len(parsed) == 3
    assert parsed[0] == {
        "award_name": "Hugo Award",
        "award_year": 2024,
        "honor_level": "winner",
        "category": "Best Novel",
    }
    assert parsed[1]["award_name"] == "Booker Prize"
    assert parsed[1]["award_year"] == 2023
    assert parsed[1]["honor_level"] == "shortlist"
    assert parsed[2]["award_name"] == "Pulitzer Prize"
    assert parsed[2]["honor_level"] == "finalist"

    assert (
        format_award_display(parsed[0])
        == "Hugo Award (2024, Winner, Best Novel)"
    )
    assert parse_librarything_awards(format_awards_for_csv(parsed)) == parsed


def test_book_awards_crud_endpoints_and_v1_mirror(database):
    _source_id, candidate_id = _seed_source_and_candidate()
    read_id = _seed_read()
    headers = authenticated_headers()

    with TestClient(app) as client:
        # Create on reading history
        create_read = client.post(
            f"/api/reading-history/{read_id}/awards",
            json={
                "award_name": "Women's Prize for Fiction",
                "award_year": 2021,
                "honor_level": "winner",
                "category": "Fiction",
            },
            headers=headers,
        )
        assert create_read.status_code == 200
        read_award = create_read.json()["award"]
        assert read_award["read_id"] == read_id
        assert read_award["candidate_id"] is None
        assert read_award["award_name"] == "Women's Prize for Fiction"
        assert read_award["award_year"] == 2021
        assert read_award["honor_level"] == "winner"

        # Invalid year and invalid honor level rejected
        bad_year = client.post(
            f"/api/reading-history/{read_id}/awards",
            json={
                "award_name": "Hugo Award",
                "award_year": "24",
                "honor_level": "winner",
            },
            headers=headers,
        )
        assert bad_year.status_code in {400, 422}

        bad_honor = client.post(
            f"/api/reading-history/{read_id}/awards",
            json={"award_name": "Hugo Award", "honor_level": "gold"},
            headers=headers,
        )
        assert bad_honor.status_code in {400, 422}

        # List reading history includes awards
        history_res = client.get("/api/reading-history", headers=headers)
        assert history_res.status_code == 200
        read_entry = next(item for item in history_res.json() if item["id"] == read_id)
        assert len(read_entry["awards"]) == 1
        assert read_entry["awards"][0]["id"] == read_award["id"]

        # Update & delete on reading history
        upd_read = client.put(
            f"/api/reading-history/{read_id}/awards/{read_award['id']}",
            json={
                "award_name": "Women's Prize for Fiction",
                "award_year": 2021,
                "honor_level": "shortlist",
                "category": "Novel",
            },
            headers=headers,
        )
        assert upd_read.status_code == 200
        assert upd_read.json()["award"]["honor_level"] == "shortlist"
        assert upd_read.json()["award"]["category"] == "Novel"

        # Create on candidate via /api/v1 using read_write API token
        token_resp = client.post(
            "/api/settings/api-tokens",
            json={"name": "Awards API", "scope": "read_write"},
            headers=headers,
        )
        assert token_resp.status_code == 200
        v1_headers = {"Authorization": f"Bearer {token_resp.json()['token']}"}

        create_cand = client.post(
            f"/api/v1/recommendations/{candidate_id}/awards",
            json={
                "award_name": "Booker Prize",
                "award_year": 2024,
                "honor_level": "winner",
                "category": "Fiction",
            },
            headers=v1_headers,
        )
        assert create_cand.status_code == 200
        cand_award = create_cand.json()["award"]
        assert cand_award["candidate_id"] == candidate_id

        list_cand = client.get(
            f"/api/v1/recommendations/{candidate_id}/awards",
            headers=v1_headers,
        )
        assert list_cand.status_code == 200
        assert len(list_cand.json()["awards"]) == 1

        del_read = client.delete(
            f"/api/reading-history/{read_id}/awards/{read_award['id']}",
            headers=headers,
        )
        assert del_read.status_code == 200
        assert (
            client.get(
                f"/api/reading-history/{read_id}/awards", headers=headers
            ).json()["awards"]
            == []
        )


def test_book_awards_transfer_bidirectionally_without_duplicates(database):
    _source_id, candidate_id = _seed_source_and_candidate(status="saved")
    read_id = _seed_read("Orbital", "Samantha Harvey")

    with transaction() as con:
        con.execute(
            "INSERT INTO book_awards(candidate_id, read_id, award_name, award_year, honor_level, category) "
            "VALUES(?, NULL, 'Booker Prize', 2024, 'winner', 'Fiction')",
            (candidate_id,),
        )
        con.execute(
            "INSERT INTO book_awards(candidate_id, read_id, award_name, award_year, honor_level, category) "
            "VALUES(?, NULL, 'Orwell Prize', 2024, 'shortlist', 'Political Fiction')",
            (candidate_id,),
        )
        # Seed a duplicate award already on the read row to test dedupe
        con.execute(
            "INSERT INTO book_awards(candidate_id, read_id, award_name, award_year, honor_level, category) "
            "VALUES(NULL, ?, 'booker prize', 2024, 'winner', 'fiction')",
            (read_id,),
        )
        summary = transfer_book_links_in_connection(
            con,
            source_kind="candidate",
            source_id=candidate_id,
            target_kind="read",
            target_id=read_id,
        )
        assert summary["book_awards"] == 1

    read_awards = rows(
        "SELECT award_name, honor_level FROM book_awards WHERE read_id=? ORDER BY award_name",
        (read_id,),
    )
    assert len(read_awards) == 2
    assert (
        row("SELECT COUNT(*) AS c FROM book_awards WHERE candidate_id=?", (candidate_id,))["c"]
        == 0
    )

    # Transfer back from read to candidate
    with transaction() as con:
        back_summary = transfer_book_links_in_connection(
            con,
            source_kind="read",
            source_id=read_id,
            target_kind="candidate",
            target_id=candidate_id,
        )
        assert back_summary["book_awards"] == 2

    cand_awards = rows(
        "SELECT award_name FROM book_awards WHERE candidate_id=?",
        (candidate_id,),
    )
    assert len(cand_awards) == 2
    assert (
        row("SELECT COUNT(*) AS c FROM book_awards WHERE read_id=?", (read_id,))["c"]
        == 0
    )


def test_recommendation_and_digest_award_filtering(database):
    _source_id, cand_hugo = _seed_source_and_candidate(
        "A Memory Called Empire", "Arkady Martine"
    )
    _source_id, cand_booker = _seed_source_and_candidate(
        "Prophet Song", "Paul Lynch"
    )
    with transaction() as con:
        con.execute(
            "INSERT INTO book_awards(candidate_id, read_id, award_name, award_year, honor_level, category) "
            "VALUES(?, NULL, 'Hugo Award', 2020, 'winner', 'Best Novel')",
            (cand_hugo,),
        )
        con.execute(
            "INSERT INTO book_awards(candidate_id, read_id, award_name, award_year, honor_level, category) "
            "VALUES(?, NULL, 'Nebula Award', 2020, 'finalist', 'Best Novel')",
            (cand_hugo,),
        )
        con.execute(
            "INSERT INTO book_awards(candidate_id, read_id, award_name, award_year, honor_level, category) "
            "VALUES(?, NULL, 'Booker Prize', 2023, 'winner', 'Fiction')",
            (cand_booker,),
        )

    headers = authenticated_headers()
    with TestClient(app) as client:
        hugo_only = client.get(
            "/api/recommendations?status=recommended&award=Hugo",
            headers=headers,
        )
        assert hugo_only.status_code == 200
        assert [item["id"] for item in hugo_only.json()] == [cand_hugo]

        # Combined award + honor_level must match on the same award entry
        mismatch = client.get(
            "/api/recommendations?status=recommended&award=Hugo&honor_level=finalist",
            headers=headers,
        )
        assert mismatch.status_code == 200
        assert mismatch.json() == []

        winners = client.get(
            "/api/recommendations?status=recommended&honor_level=winner",
            headers=headers,
        )
        assert winners.status_code == 200
        assert {item["id"] for item in winners.json()} == {cand_hugo, cand_booker}

        invalid_honor = client.get(
            "/api/recommendations?status=recommended&honor_level=platinum",
            headers=headers,
        )
        assert invalid_honor.status_code == 400

    # Weekly digest using a saved filter preset with award + honor_level
    preset, _, _ = mutate_saved_filter_presets(
        "add",
        name="Hugo Winners",
        view="discover",
        filters={
            "award": "Hugo",
            "honor_level": "winner",
        },
    )
    assert preset is not None
    digest = digest_preview(
        {
            **private_settings(),
            "digest_minimum_score": "0",
            "digest_maximum_books": "10",
            "digest_only_new": "0",
            "digest_filter_preset_id": str(preset["id"]),
        }
    )
    assert [item["id"] for item in digest["items"]] == [cand_hugo]


def test_library_export_includes_awards_with_csv_neutralization(database):
    read_id = _seed_read("Formula Novel", "Test Author")
    with transaction() as con:
        con.execute(
            "INSERT INTO book_awards(candidate_id, read_id, award_name, award_year, honor_level, category) "
            "VALUES(NULL, ?, '=CMD|Award', 2024, 'winner', 'Best Novel')",
            (read_id,),
        )

    assert "Awards" in LIBRARY_CSV_HEADERS

    csv_text = export_library_csv()
    reader = csv.DictReader(io.StringIO(csv_text))
    exported_rows = list(reader)
    assert len(exported_rows) == 1
    # A JSON array starts with "[", so a spreadsheet never evaluates it.
    assert json.loads(exported_rows[0]["Awards"])[0]["award_name"] == "=CMD|Award"

    json_payload = json.loads(export_library_json())
    assert json_payload["reads"][0]["awards"] == [
        {
            "award_name": "=CMD|Award",
            "award_year": 2024,
            "honor_level": "winner",
            "category": "Best Novel",
        }
    ]

    zip_bytes = export_library_markdown_zip()
    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        md_names = [name for name in zf.namelist() if name.endswith(".md") and "formula" in name.lower()]
        assert len(md_names) == 1
        md_content = zf.read(md_names[0]).decode("utf-8")
        assert "awards:" in md_content
        assert "## Awards" in md_content
        assert "=CMD|Award (2024, Winner, Best Novel)" in md_content


def test_librarything_tsv_import_persists_structured_awards(database):
    tsv_content = (
        "Book Id\tTitle\tPrimary Author\tRating\tDate Read\tAwards and honors\n"
        "101\tThe Left Hand of Darkness\tUrsula K. Le Guin\t5\t2024-03-10\t"
        "Hugo Award (1970, Winner, Best Novel); Nebula Award (1969, Winner, Best Novel)\n"
    )
    summary = import_csv(tsv_content.encode("utf-8"))
    assert summary["imported"] == 1
    assert summary["source"] == "librarything_tsv"

    read_row = row(
        "SELECT id FROM reads WHERE title='The Left Hand of Darkness'"
    )
    assert read_row is not None
    imported_awards = rows(
        "SELECT award_name, award_year, honor_level, category FROM book_awards WHERE read_id=? ORDER BY award_name",
        (int(read_row["id"]),),
    )
    assert [dict(item) for item in imported_awards] == [
        {
            "award_name": "Hugo Award",
            "award_year": 1970,
            "honor_level": "winner",
            "category": "Best Novel",
        },
        {
            "award_name": "Nebula Award",
            "award_year": 1969,
            "honor_level": "winner",
            "category": "Best Novel",
        },
    ]


def _award_rows() -> list[tuple]:
    with connect() as con:
        return [
            (item["read_id"], item["award_name"], item["award_year"], item["category"])
            for item in con.execute("SELECT * FROM book_awards ORDER BY award_name")
        ]


def _add_award(**fields) -> None:
    with transaction() as con:
        create_book_award(con, honor_level="winner", **fields)


def test_merging_duplicate_reads_keeps_awards(database):
    client = TestClient(app, headers=authenticated_headers())
    keeper = _seed_read("Beloved", "Toni Morrison")
    absorbed = _seed_read("Beloved: A Novel", "Toni Morrison")
    _add_award(read_id=keeper, award_name="Shared")
    _add_award(read_id=absorbed, award_name="Shared")
    _add_award(read_id=absorbed, award_name="Unique")

    response = client.post(
        "/api/reading-history/merge",
        json={"keeper_id": keeper, "absorbed_ids": [absorbed]},
    )
    assert response.status_code == 200, response.text
    assert _award_rows() == [(keeper, "Shared", None, ""), (keeper, "Unique", None, "")]


def test_deleting_reads_and_resetting_history_leaves_no_orphan_awards(database):
    client = TestClient(app, headers=authenticated_headers())
    deleted = _seed_read("Gilead", "Marilynne Robinson")
    _add_award(read_id=deleted, award_name="Pulitzer")
    assert client.delete(f"/api/reading-history/{deleted}").status_code == 200
    assert _award_rows() == []

    _add_award(read_id=_seed_read(), award_name="Hugo")
    _, candidate_id = _seed_source_and_candidate(status="saved")
    _add_award(candidate_id=candidate_id, award_name="Booker")
    reset_profile_history()
    assert [item[1] for item in _award_rows()] == ["Booker"]


def test_csv_awards_round_trip_exactly(database):
    read_id = _seed_read("Beloved", "Toni Morrison")
    awards = [
        ("1984 Honor Roll", None, ""),
        ("Booker Prize", None, "Best (Debut) Novel"),
        ("Hugo Award", 2024, "Fiction; Poetry | \"Other\""),
    ]
    for name, year, category in awards:
        _add_award(read_id=read_id, award_name=name, award_year=year, category=category)
    exported = export_library_csv()
    with transaction() as con:
        con.execute("DELETE FROM reads")

    import_csv(exported.encode() if isinstance(exported, str) else exported)

    assert [item[1:] for item in _award_rows()] == awards


@pytest.mark.parametrize(
    "header",
    [
        "Awards and Honors",
        "awards_and_honors",
        "Award",
        "Honors",
    ],
)
def test_non_librarything_csv_parses_all_award_header_aliases_in_preview_and_import(
    database, header: str
):
    csv_content = (
        f"Title,Author,Rating,Date Read,{header}\n"
        'Piranesi,Susanna Clarke,5,2024-05-01,"Women\'s Prize for Fiction (2021, Winner, Fiction)"\n'
    ).encode("utf-8")

    preview = preview_csv(csv_content)
    assert preview["ready_to_import"] == 1
    assert preview["items"][0]["awards"] == [
        {
            "award_name": "Women's Prize for Fiction",
            "award_year": 2021,
            "honor_level": "winner",
            "category": "Fiction",
        }
    ]

    summary = import_csv(csv_content)
    assert summary["imported"] == 1
    assert summary["source"] != "librarything_tsv"

    read_row = row("SELECT id FROM reads WHERE title='Piranesi'")
    assert read_row is not None
    imported_awards = rows(
        "SELECT award_name, award_year, honor_level, category FROM book_awards WHERE read_id=?",
        (int(read_row["id"]),),
    )
    assert [dict(item) for item in imported_awards] == [
        {
            "award_name": "Women's Prize for Fiction",
            "award_year": 2021,
            "honor_level": "winner",
            "category": "Fiction",
        }
    ]


def test_shortlist_csv_round_trip_restores_candidate_awards_without_duplicates(database):
    _source_id, candidate_id = _seed_source_and_candidate(
        "Orbital", "Samantha Harvey", status="saved"
    )
    _add_award(
        candidate_id=candidate_id,
        award_name="Booker Prize",
        award_year=2024,
        category="Fiction",
    )
    exported = export_library_csv()

    with transaction() as con:
        con.execute("DELETE FROM book_awards WHERE candidate_id=?", (candidate_id,))

    payload = exported.encode("utf-8") if isinstance(exported, str) else exported
    import_csv(payload)
    # Re-importing the same CSV must remain idempotent.
    import_csv(payload)

    restored = rows(
        "SELECT award_name, award_year, honor_level, category FROM book_awards WHERE candidate_id=?",
        (candidate_id,),
    )
    assert [dict(item) for item in restored] == [
        {
            "award_name": "Booker Prize",
            "award_year": 2024,
            "honor_level": "winner",
            "category": "Fiction",
        }
    ]


def test_shelf_awards_propagate_to_matching_candidates_across_shelves_and_sources(
    database,
):
    _source_id, to_read_cand = _seed_source_and_candidate(
        "Prophet Song", "Paul Lynch", status="recommended"
    )
    _source_id, reading_cand = _seed_source_and_candidate(
        "James", "Percival Everett", status="saved"
    )

    custom_csv = (
        "Title,Author,Exclusive Shelf,Awards and Honors\n"
        'Prophet Song,Paul Lynch,to-read,"Booker Prize (2023, Winner, Fiction)"\n'
        'James,Percival Everett,currently-reading,"Pulitzer Prize (2025, Winner, Fiction)"\n'
        'Unmatched Book,Some Author,to-read,"Hugo Award (2024, Finalist, Best Novel)"\n'
    ).encode("utf-8")
    import_csv(custom_csv)
    import_csv(custom_csv)

    to_read_awards = rows(
        "SELECT award_name, award_year, honor_level, category FROM book_awards WHERE candidate_id=?",
        (to_read_cand,),
    )
    assert [dict(item) for item in to_read_awards] == [
        {
            "award_name": "Booker Prize",
            "award_year": 2023,
            "honor_level": "winner",
            "category": "Fiction",
        }
    ]

    reading_awards = rows(
        "SELECT award_name, award_year, honor_level, category FROM book_awards WHERE candidate_id=?",
        (reading_cand,),
    )
    assert [dict(item) for item in reading_awards] == [
        {
            "award_name": "Pulitzer Prize",
            "award_year": 2025,
            "honor_level": "winner",
            "category": "Fiction",
        }
    ]

    # Unmatched shelf row is still stored in goodreads_shelf_items without error.
    unmatched = row(
        "SELECT shelf, title FROM goodreads_shelf_items WHERE title='Unmatched Book'"
    )
    assert unmatched is not None
    assert unmatched["shelf"] == "to-read"

    # LibraryThing TSV unread shelf row also propagates awards.
    _source_id, lt_cand = _seed_source_and_candidate(
        "A Memory Called Empire", "Arkady Martine", status="recommended"
    )
    lt_tsv = (
        "Book Id\tTitle\tPrimary Author\tCollections\tAwards and honors\n"
        "202\tA Memory Called Empire\tArkady Martine\tTo Read\tHugo Award (2020, Winner, Best Novel)\n"
    ).encode("utf-8")
    import_csv(lt_tsv)
    lt_awards = rows(
        "SELECT award_name, award_year, honor_level, category FROM book_awards WHERE candidate_id=?",
        (lt_cand,),
    )
    assert [dict(item) for item in lt_awards] == [
        {
            "award_name": "Hugo Award",
            "award_year": 2020,
            "honor_level": "winner",
            "category": "Best Novel",
        }
    ]


def test_shelf_award_propagation_skips_cleanly_when_book_awards_table_absent(database):
    _source_id, _candidate_id = _seed_source_and_candidate(
        "Legacy Candidate", "Legacy Author", status="recommended"
    )
    with transaction() as con:
        con.execute("DROP TABLE book_awards")
        _upsert_goodreads_shelf_items(
            con,
            [
                (
                    "to-read",
                    "Legacy Candidate",
                    "Legacy Author",
                    "",
                    None,
                    None,
                    None,
                    0,
                    None,
                    None,
                    None,
                    [],
                    None,
                    None,
                    None,
                    [
                        {
                            "award_name": "Booker Prize",
                            "award_year": 2024,
                            "honor_level": "winner",
                            "category": "Fiction",
                        }
                    ],
                )
            ],
            source="goodreads_csv",
        )
        shelf_row = con.execute(
            "SELECT shelf, title FROM goodreads_shelf_items WHERE title='Legacy Candidate'"
        ).fetchone()
        assert shelf_row is not None
        assert shelf_row["shelf"] == "to-read"

