"""Tests for automatic custom shelf and personal tag extraction across CSV/TSV imports."""

from __future__ import annotations

import json
from pathlib import Path

from auth_helpers import authenticated_headers
from fastapi.testclient import TestClient
import pytest

from afterword_engine import profiles
from afterword_engine.config import settings
from afterword_engine.database import initialize, row, rows, transaction
from afterword_engine.ingestion import import_csv, preview_csv
from afterword_engine.main import app


@pytest.fixture()
def database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    db_path = tmp_path / "test_csv_custom_tags.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    monkeypatch.setattr(settings, "backup_dir", "")
    initialize(seed_demo=False)
    profiles.initialize_auth()
    return db_path


@pytest.mark.parametrize(
    ("expected_source", "csv_text", "expected_tags"),
    [
        (
            "goodreads_csv",
            (
                "Book Id,Title,Author,My Rating,Date Read,Exclusive Shelf,Bookshelves\n"
                '1,The Left Hand of Darkness,Ursula K. Le Guin,5,2024/01/10,read,"read, sci-fi-classics, book-club, favorites, to-read"\n'
            ),
            ["sci-fi-classics", "book-club", "favorites"],
        ),
        (
            "storygraph_csv",
            (
                "Title,Authors,Read Status,Star Rating,Last Date Read,Tags\n"
                'Piranesi,Susanna Clarke,read,5,2024/02/15,"speculative, reread, currently-reading"\n'
            ),
            ["speculative", "reread"],
        ),
        (
            "bookwyrm_csv",
            (
                "title,author_text,rating,finish_dates,shelf_name,shelves\n"
                'Pachinko,Min Jin Lee,5,2024-03-01,read,"historical-fiction, family-saga, did-not-finish"\n'
            ),
            ["historical-fiction", "family-saga"],
        ),
        (
            "calibre_csv",
            (
                "title,authors,rating,#date_read,#status,tags\n"
                'Dune,Frank Herbert,5,2024-04-01,read,"Space Opera, Desert, read, unread"\n'
            ),
            ["Space Opera", "Desert"],
        ),
        (
            "openlibrary_csv",
            (
                "Title,Authors,My Ratings,Date Read,Bookshelf,Tags\n"
                'Kindred,Octavia E. Butler,5,2024-05-01,"Already Read, time-travel","classics, want-to-read"\n'
            ),
            ["time-travel", "classics"],
        ),
        (
            "openreads_csv",
            (
                "title,author,rating,finish_date,status,tags\n"
                "Exhalation,Ted Chiang,5,2024-06-01,0,short-stories|||||sci-fi|||||finished\n"
            ),
            ["short-stories", "sci-fi"],
        ),
        (
            "librarything_tsv",
            (
                "Title\tPrimary Author\tRating\tDate Read\tCollections\tTags\n"
                "Project Hail Mary\tAndy Weir\t4\t2024-07-01\tYour library, Read\tspace-opera, audiobook, finished\n"
            ),
            ["Your library", "space-opera", "audiobook"],
        ),
        (
            "hardcover_csv",
            (
                "Title,Authors,Rating,Date Finished,Status,Date Added,Tags\n"
                'Circe,Madeline Miller,5,2024-08-01,Read,2024-07-01,"mythology; favorites; paused"\n'
            ),
            ["mythology", "favorites"],
        ),
        (
            "fable_csv",
            (
                "title,author,rating,date_finished,bookshelves\n"
                'The Goblin Emperor,Katherine Addison,5,2024-09-01,"read, cozy-fantasy, comfort-read"\n'
            ),
            ["cozy-fantasy", "comfort-read"],
        ),
        (
            "custom_csv",
            (
                "Title,Author,Rating,Status,Date Read,ISBN,Tags\n"
                'The Dispossessed,Ursula K. Le Guin,5,read,2024-10-01,9780061054884,"political-sci-fi; book club; abandoned"\n'
            ),
            ["political-sci-fi", "book club"],
        ),
    ],
)
def test_all_ten_csv_parsers_extract_non_status_custom_tags(
    database: Path,
    expected_source: str,
    csv_text: str,
    expected_tags: list[str],
):
    payload = csv_text.encode("utf-8")

    preview = preview_csv(payload)
    assert preview["source"] == expected_source
    assert preview["ready_to_import"] == 1
    assert preview["tagged_books"] == 1
    assert preview["unique_tags"] == len(expected_tags)
    assert preview["items"][0]["tags"] == expected_tags

    result = import_csv(payload, include_diagnostics=True)
    assert result["source"] == expected_source
    assert result["imported"] == 1
    assert result["tagged_books"] == 1
    assert result["unique_tags"] == len(expected_tags)

    stored = row("SELECT tags FROM reads WHERE source != 'demo'")
    assert stored is not None
    assert json.loads(stored["tags"]) == expected_tags


def test_duplicate_rows_merge_tags_case_insensitively_with_caps(database: Path):
    long_tag = "x" * 55
    row1_tags = ", ".join([f"tag-{i}" for i in range(1, 16)] + [long_tag, "Read", "to-read"])
    row2_tags = ", ".join(
        ["TAG-1", "Tag-2"] + [f"tag-{i}" for i in range(16, 26)] + ["currently-reading", "did-not-finish"]
    )
    csv_payload = (
        "Book Id,Title,Author,My Rating,Date Read,Exclusive Shelf,Bookshelves\n"
        f'1,Dune,Frank Herbert,5,2024/01/05,read,"{row1_tags}"\n'
        f'2,Dune,Frank Herbert,5,2024/01/10,read,"{row2_tags}"\n'
    ).encode("utf-8")

    preview = preview_csv(csv_payload)
    assert preview["ready_to_import"] == 1
    assert preview["duplicates_merged"] == 1
    assert preview["tagged_books"] == 1
    assert preview["unique_tags"] == 20
    tags = preview["items"][0]["tags"]
    assert len(tags) == 20
    assert "x" * 40 in tags
    assert all(len(t) <= 40 for t in tags)
    assert "TAG-1" not in tags
    assert "tag-1" in tags
    assert "Read" not in tags
    assert "to-read" not in tags
    assert "currently-reading" not in tags
    assert "did-not-finish" not in tags

    import_csv(csv_payload)
    stored = row("SELECT tags FROM reads WHERE title = 'Dune'")
    assert stored is not None
    assert json.loads(stored["tags"]) == tags


def test_reimport_preserves_manual_tags_and_merges_non_destructively(database: Path):
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source, tags) VALUES(?, ?, ?, ?, ?, ?)",
            (
                "The Left Hand of Darkness",
                "Ursula K. Le Guin",
                5.0,
                "2024-01-10",
                "manual",
                json.dumps(["manual-favorite", "Book Club"]),
            ),
        )

    csv_payload = (
        "Book Id,Title,Author,My Rating,Date Read,Exclusive Shelf,Bookshelves\n"
        '1,The Left Hand of Darkness,Ursula K. Le Guin,5,2024/01/10,read,"book club, sci-fi-classics, reread, read"\n'
    ).encode("utf-8")
    import_csv(csv_payload)

    stored = row("SELECT tags FROM reads WHERE title = 'The Left Hand of Darkness'")
    assert stored is not None
    assert json.loads(stored["tags"]) == [
        "manual-favorite",
        "Book Club",
        "sci-fi-classics",
        "reread",
    ]

    # Re-importing a CSV without any tags must never wipe existing tags.
    untagged_csv = (
        "Title,Author,Rating,Status,Date Read\n"
        "The Left Hand of Darkness,Ursula K. Le Guin,5,read,2024-01-10\n"
    ).encode("utf-8")
    import_csv(untagged_csv)

    stored_after = row("SELECT tags FROM reads WHERE title = 'The Left Hand of Darkness'")
    assert stored_after is not None
    assert json.loads(stored_after["tags"]) == [
        "manual-favorite",
        "Book Club",
        "sci-fi-classics",
        "reread",
    ]


def test_api_preview_and_import_return_tag_counts_and_expose_tags_in_reading_history(
    database: Path,
):
    csv_payload = (
        "Book Id,Title,Author,My Rating,Date Read,Exclusive Shelf,Bookshelves\n"
        '1,The Left Hand of Darkness,Ursula K. Le Guin,5,2024/01/10,read,"sci-fi-classics, book-club, favorites"\n'
        '2,Piranesi,Susanna Clarke,5,2024/02/01,read,"speculative, favorites"\n'
        "3,Dune,Frank Herbert,4,2024/03/01,read,read\n"
    ).encode("utf-8")

    with TestClient(app, headers=authenticated_headers()) as client:
        preview_res = client.post(
            "/api/import/csv/preview",
            files={"file": ("goodreads_library_export.csv", csv_payload, "text/csv")},
        )
        assert preview_res.status_code == 200, preview_res.text
        preview_body = preview_res.json()
        assert preview_body["unique_tags"] == 4
        assert preview_body["tagged_books"] == 2
        assert preview_body["items"][0]["tags"] == [
            "sci-fi-classics",
            "book-club",
            "favorites",
        ]
        assert preview_body["items"][1]["tags"] == ["speculative", "favorites"]
        assert "tags" not in preview_body["items"][2]

        import_res = client.post(
            "/api/import/csv",
            files={"file": ("goodreads_library_export.csv", csv_payload, "text/csv")},
        )
        assert import_res.status_code == 200, import_res.text
        import_body = import_res.json()
        assert import_body["imported"] == 3
        assert import_body["unique_tags"] == 4
        assert import_body["tagged_books"] == 2

        history_res = client.get("/api/reading-history")
        assert history_res.status_code == 200, history_res.text
        history_payload = history_res.json()
        history_items = (
            history_payload["items"]
            if isinstance(history_payload, dict)
            else history_payload
        )
        by_title = {item["title"]: item["tags"] for item in history_items}
        assert by_title["The Left Hand of Darkness"] == [
            "sci-fi-classics",
            "book-club",
            "favorites",
        ]
        assert by_title["Piranesi"] == ["speculative", "favorites"]
        assert by_title["Dune"] == []

    all_reads = rows("SELECT title, tags FROM reads WHERE source != 'demo'")
    assert len(all_reads) == 3


def test_csv_import_preserves_shortlist_tags_with_and_without_shelves_and_enforces_cap(
    database: Path,
):
    with transaction() as con:
        con.execute(
            "INSERT INTO candidates(title, author, description, source_url, status, normalized_key, tags) "
            "VALUES(?, ?, ?, ?, ?, ?, ?)",
            (
                "The Left Hand of Darkness",
                "Ursula K. Le Guin",
                "Winter planet",
                "https://example.test/lhod",
                "saved",
                "the left hand of darkness::ursula k. le guin",
                json.dumps(["shortlist-pick", "Book Club", "owned"]),
            ),
        )
        con.execute(
            "INSERT INTO candidates(title, author, description, source_url, status, normalized_key, tags) "
            "VALUES(?, ?, ?, ?, ?, ?, ?)",
            (
                "Piranesi",
                "Susanna Clarke",
                "House of statues",
                "https://example.test/piranesi",
                "imported",
                "piranesi::susanna clarke",
                json.dumps(["library-hold", "autumn-read"]),
            ),
        )
        con.execute(
            "INSERT INTO candidates(title, author, description, source_url, status, normalized_key, tags) "
            "VALUES(?, ?, ?, ?, ?, ?, ?)",
            (
                "Dune",
                "Frank Herbert",
                "Desert planet",
                "https://example.test/dune",
                "saved",
                "dune::frank herbert",
                json.dumps([f"shortlist-{i}" for i in range(1, 10)]),
            ),
        )

    csv_with_shelves = (
        "Book Id,Title,Author,My Rating,Date Read,Exclusive Shelf,Bookshelves\n"
        '1,The Left Hand of Darkness,Ursula K. Le Guin,5,2024/01/10,read,"sci-fi-classics, book club, read"\n'
        f'2,Dune,Frank Herbert,5,2024/04/01,read,"{", ".join(f"shelf-{i}" for i in range(1, 18))}"\n'
    ).encode("utf-8")
    import_csv(csv_with_shelves)

    csv_without_shelves = (
        "Title,Author,Rating,Status,Date Read\n"
        "Piranesi,Susanna Clarke,5,read,2024-02-15\n"
    ).encode("utf-8")
    import_csv(csv_without_shelves)

    lhod = row("SELECT tags FROM reads WHERE title = 'The Left Hand of Darkness'")
    piranesi = row("SELECT tags FROM reads WHERE title = 'Piranesi'")
    dune = row("SELECT tags FROM reads WHERE title = 'Dune'")
    assert lhod is not None
    assert piranesi is not None
    assert dune is not None
    assert json.loads(lhod["tags"]) == [
        "sci-fi-classics",
        "book club",
        "shortlist-pick",
        "owned",
    ]
    assert json.loads(piranesi["tags"]) == ["library-hold", "autumn-read"]
    dune_tags = json.loads(dune["tags"])
    assert len(dune_tags) == 20
    assert dune_tags == [
        *[f"shelf-{i}" for i in range(1, 18)],
        "shortlist-1",
        "shortlist-2",
        "shortlist-3",
    ]

    candidate_statuses = {
        str(item["title"]): str(item["status"])
        for item in rows("SELECT title, status FROM candidates")
    }
    assert candidate_statuses == {
        "The Left Hand of Darkness": "read",
        "Piranesi": "read",
        "Dune": "read",
    }

    # Re-importing the same CSVs is idempotent and preserves tags and cap.
    import_csv(csv_with_shelves)
    import_csv(csv_without_shelves)
    assert json.loads(
        row("SELECT tags FROM reads WHERE title = 'The Left Hand of Darkness'")["tags"]
    ) == [
        "sci-fi-classics",
        "book club",
        "shortlist-pick",
        "owned",
    ]
    assert json.loads(row("SELECT tags FROM reads WHERE title = 'Piranesi'")["tags"]) == [
        "library-hold",
        "autumn-read",
    ]
    assert json.loads(row("SELECT tags FROM reads WHERE title = 'Dune'")["tags"]) == dune_tags
