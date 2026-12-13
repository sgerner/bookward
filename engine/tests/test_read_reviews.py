from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from afterword_engine import database as db_module
from afterword_engine.config import settings
from afterword_engine.database import (
    MIGRATIONS,
    READS_REVIEW_MIGRATION_VERSION,
    connect,
    initialize,
    row,
    rows,
)
from afterword_engine.ingestion import MAX_READ_REVIEW_LENGTH, import_csv
from afterword_engine.main import app
from tests.auth_helpers import authenticated_headers


@pytest.fixture
def review_db(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "reviews.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    initialize(seed_demo=False)
    return tmp_path / "reviews.db"


def test_migration_48_adds_reads_review_without_altering_candidates(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "upgrade48.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    full_migrations = list(MIGRATIONS)
    monkeypatch.setattr(
        db_module,
        "MIGRATIONS",
        [entry for entry in full_migrations if entry[0] < READS_REVIEW_MIGRATION_VERSION],
    )
    initialize(seed_demo=False)

    with connect() as con:
        reads_cols_before = {
            str(col[1]) for col in con.execute("PRAGMA table_info(reads)").fetchall()
        }
        cand_cols_before = {
            str(col[1])
            for col in con.execute("PRAGMA table_info(candidates)").fetchall()
        }
    assert "review" not in reads_cols_before
    assert "review" not in cand_cols_before

    monkeypatch.setattr(
        db_module,
        "MIGRATIONS",
        [entry for entry in full_migrations if entry[0] <= READS_REVIEW_MIGRATION_VERSION],
    )
    initialize(seed_demo=False)
    # Re-running initialize must be idempotent.
    initialize(seed_demo=False)

    with connect() as con:
        reads_cols_after = {
            str(col[1]) for col in con.execute("PRAGMA table_info(reads)").fetchall()
        }
        cand_cols_after = {
            str(col[1])
            for col in con.execute("PRAGMA table_info(candidates)").fetchall()
        }
    assert "review" in reads_cols_after
    assert cand_cols_after == cand_cols_before


def test_csv_imports_retain_reviews_and_private_notes_across_trackers(review_db):
    goodreads_csv = (
        "Book Id,Title,Author,ISBN13,My Rating,Date Read,Exclusive Shelf,My Review,Private Notes\n"
        '1,Piranesi,Susanna Clarke,="9781635575637",5,2024/11/18,read,"Haunting, quiet labyrinth story.","Borrowed from library."\n'
        '2,Only Notes Book,N. K. Jemisin,="9780316229296",4,2024/10/01,read,"","Loved the second-person voice."\n'
    ).encode("utf-8")
    assert import_csv(goodreads_csv) == {"imported": 2, "source": "goodreads_csv"}

    storygraph_csv = (
        "Title,Authors,ISBN/UID,Star Rating,Read Status,Last Date Read,Review\n"
        'Station Eleven,Emily St. John Mandel,9780385353304,4.5,read,2024/08/14,"Deeply moving post-apocalyptic tale."\n'
    ).encode("utf-8")
    assert import_csv(storygraph_csv) == {"imported": 1, "source": "storygraph_csv"}

    bookwyrm_csv = (
        "title,author_text,isbn_13,rating,shelf_name,finish_date,review_text\n"
        'Circe,Madeline Miller,9780316556347,4,read,2024-09-25,"Rich mythological retelling."\n'
    ).encode("utf-8")
    assert import_csv(bookwyrm_csv) == {"imported": 1, "source": "bookwyrm_csv"}

    openreads_csv = (
        "title,author,isbn_13,rating,status,finish_date,my_review,notes\n"
        'Pachinko,Min Jin Lee,9781455563920,5,0,2024-06-19,"Sweeping generational epic.","Gift from sister."\n'
    ).encode("utf-8")
    assert import_csv(openreads_csv) == {"imported": 1, "source": "openreads_csv"}

    fable_csv = (
        "title,author,isbn,rating,bookshelves,date_finished,review\n"
        'The Remains of the Day,Kazuo Ishiguro,9780679731726,5,finished,2024-10-12,"Quietly devastating."\n'
    ).encode("utf-8")
    assert import_csv(fable_csv) == {"imported": 1, "source": "fable_csv"}

    imported = {
        item["title"]: item["review"]
        for item in rows("SELECT title, review FROM reads")
    }
    assert imported["Piranesi"] == "Haunting, quiet labyrinth story.\n\nBorrowed from library."
    assert imported["Only Notes Book"] == "Loved the second-person voice."
    assert imported["Station Eleven"] == "Deeply moving post-apocalyptic tale."
    assert imported["Circe"] == "Rich mythological retelling."
    assert imported["Pachinko"] == "Sweeping generational epic.\n\nGift from sister."
    assert imported["The Remains of the Day"] == "Quietly devastating."

    # Re-importing the same book with an empty review must not wipe the existing review.
    reimport_blank = (
        "Book Id,Title,Author,ISBN13,My Rating,Date Read,Exclusive Shelf,My Review,Private Notes\n"
        '1,Piranesi,Susanna Clarke,="9781635575637",5,2024/11/18,read,"",""\n'
    ).encode("utf-8")
    assert import_csv(reimport_blank) == {"imported": 1, "source": "goodreads_csv"}
    assert (
        row("SELECT review FROM reads WHERE title='Piranesi'")["review"]
        == "Haunting, quiet labyrinth story.\n\nBorrowed from library."
    )


def test_csv_import_merges_duplicate_rows_and_truncates_overlong_reviews(review_db):
    huge_review = "x" * (MAX_READ_REVIEW_LENGTH + 250)
    goodreads_csv = (
        "Book Id,Title,Author,My Rating,Date Read,Exclusive Shelf,My Review\n"
        '1,Dune,Frank Herbert,4,2023/01/01,read,"Older review"\n'
        '2,Dune,Frank Herbert,5,2024/05/01,read,"Newer reread review"\n'
        f'3,Long Review Book,Test Author,5,2024/06/01,read,"{huge_review}"\n'
    ).encode("utf-8")
    assert import_csv(goodreads_csv) == {"imported": 2, "source": "goodreads_csv"}

    dune = row("SELECT rating, review FROM reads WHERE title='Dune'")
    assert dune["rating"] == 5
    assert dune["review"] == "Newer reread review"

    long_row = row("SELECT review FROM reads WHERE title='Long Review Book'")
    assert len(long_row["review"]) == MAX_READ_REVIEW_LENGTH


def test_mark_read_and_reading_history_review_api_and_no_score_job_on_text_only_edit(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "api_reviews.db"))
    monkeypatch.setattr(settings, "backup_dir", "")

    with TestClient(app) as client:
        headers = authenticated_headers()
        with connect() as con:
            con.execute("DELETE FROM reads")
            con.execute("DELETE FROM jobs")
            cursor = con.execute(
                "INSERT INTO candidates(title,author,description,source_url,status,normalized_key) "
                "VALUES('The Dispossessed','Ursula K. Le Guin','Sci-fi','https://example.test/1','saved','the dispossessed::ursula k le guin')"
            )
            candidate_id = int(cursor.lastrowid)

        # Reject >10,000-character review on mark-read.
        too_long = client.post(
            f"/api/recommendations/{candidate_id}/read",
            json={"rating": 5, "review": "a" * (MAX_READ_REVIEW_LENGTH + 1)},
            headers=headers,
        )
        assert too_long.status_code == 400

        # Mark read with optional review.
        marked = client.post(
            f"/api/recommendations/{candidate_id}/read",
            json={
                "rating": 5,
                "read_at": "2025-01-10",
                "review": "  Brilliant anarchist sci-fi.\r\nStill resonant.  ",
            },
            headers=headers,
        )
        assert marked.status_code == 200
        marked_payload = marked.json()
        read_id = marked_payload["read_id"]
        assert marked_payload["review"] == "Brilliant anarchist sci-fi.\nStill resonant."

        # GET /api/reading-history includes the saved review.
        history_res = client.get("/api/reading-history", headers=headers)
        assert history_res.status_code == 200
        history_items = history_res.json()
        assert len(history_items) == 1
        assert history_items[0]["id"] == read_id
        assert history_items[0]["review"] == "Brilliant anarchist sci-fi.\nStill resonant."

        # Clear jobs table before testing text-only review edit.
        with connect() as con:
            con.execute("DELETE FROM jobs")

        # Text-only review update must NOT enqueue a score job.
        text_only = client.put(
            f"/api/reading-history/{read_id}",
            json={"review": "Updated personal thoughts."},
            headers=headers,
        )
        assert text_only.status_code == 200
        text_only_payload = text_only.json()
        assert text_only_payload["review"] == "Updated personal thoughts."
        assert text_only_payload["job_id"] is None
        assert row("SELECT COUNT(*) AS c FROM jobs WHERE kind='score'")["c"] == 0

        # Clearing review via empty string also does not enqueue a score job.
        cleared = client.put(
            f"/api/reading-history/{read_id}",
            json={"review": ""},
            headers=headers,
        )
        assert cleared.status_code == 200
        assert cleared.json()["review"] == ""
        assert cleared.json()["job_id"] is None
        assert row("SELECT COUNT(*) AS c FROM jobs WHERE kind='score'")["c"] == 0

        # Reject >10,000 chars on PUT /api/reading-history/{read_id}.
        too_long_put = client.put(
            f"/api/reading-history/{read_id}",
            json={"review": "b" * (MAX_READ_REVIEW_LENGTH + 1)},
            headers=headers,
        )
        assert too_long_put.status_code == 400

        # Updating rating alongside review DOES enqueue a score job.
        with_rating = client.put(
            f"/api/reading-history/{read_id}",
            json={"rating": 4, "review": "Still a classic."},
            headers=headers,
        )
        assert with_rating.status_code == 200
        assert with_rating.json()["rating"] == 4
        assert with_rating.json()["review"] == "Still a classic."
        assert with_rating.json()["job_id"] is not None
        assert row("SELECT COUNT(*) AS c FROM jobs WHERE kind='score'")["c"] == 1
