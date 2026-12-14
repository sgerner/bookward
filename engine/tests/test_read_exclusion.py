import asyncio
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from afterword_engine import database as db_module
from afterword_engine import ingestion, main
from afterword_engine.associations import select_seed_reads
from afterword_engine.config import settings
from afterword_engine.database import (
    MIGRATIONS,
    READS_EXCLUDE_FROM_RECOMMENDATIONS_MIGRATION_VERSION,
    connect,
    initialize,
    row,
    transaction,
)
from afterword_engine.identity import ReadIdentityIndex
from afterword_engine.ingestion import import_csv, import_goodreads_rss
from afterword_engine.scoring import _filter_rated_reads
from auth_helpers import authenticated_headers


@pytest.fixture
def exclusion_db(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "exclusion.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    initialize(seed_demo=False)
    return tmp_path / "exclusion.db"


def test_migration_52_adds_exclude_from_recommendations_with_zero_data_loss(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "upgrade52.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    full_migrations = list(MIGRATIONS)
    monkeypatch.setattr(
        db_module,
        "MIGRATIONS",
        [
            entry
            for entry in full_migrations
            if entry[0] < READS_EXCLUDE_FROM_RECOMMENDATIONS_MIGRATION_VERSION
        ],
    )
    initialize(seed_demo=False)

    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source, review) "
            "VALUES('Piranesi', 'Susanna Clarke', 5, '2025-01-10', 'manual', 'Beloved')"
        )
        cols_before = {
            str(col[1]) for col in con.execute("PRAGMA table_info(reads)").fetchall()
        }
    assert "exclude_from_recommendations" not in cols_before

    monkeypatch.setattr(
        db_module,
        "MIGRATIONS",
        [
            entry
            for entry in full_migrations
            if entry[0] <= READS_EXCLUDE_FROM_RECOMMENDATIONS_MIGRATION_VERSION
        ],
    )
    initialize(seed_demo=False)
    # Re-running initialize must be idempotent.
    initialize(seed_demo=False)

    with connect() as con:
        cols_after = {
            str(col[1]) for col in con.execute("PRAGMA table_info(reads)").fetchall()
        }
    assert "exclude_from_recommendations" in cols_after

    preserved = row("SELECT * FROM reads WHERE title='Piranesi'")
    assert preserved is not None
    assert preserved["rating"] == 5
    assert preserved["read_at"] == "2025-01-10"
    assert preserved["review"] == "Beloved"
    assert preserved["exclude_from_recommendations"] == 0


def test_filter_rated_reads_and_select_seed_reads_omit_excluded_while_read_identity_keeps_them():
    reads = [
        {
            "id": 1,
            "title": "Piranesi",
            "author": "Susanna Clarke",
            "rating": 5,
            "read_at": "2025-02-01",
            "exclude_from_recommendations": 0,
        },
        {
            "id": 2,
            "title": "Clean Code",
            "author": "Robert C. Martin",
            "rating": 5,
            "read_at": "2025-03-01",
            "exclude_from_recommendations": 1,
        },
        {
            "id": 3,
            "title": "Unrated Manual",
            "author": "Jane Doe",
            "rating": None,
            "read_at": None,
            "exclude_from_recommendations": 1,
        },
    ]

    rated = _filter_rated_reads(reads)
    assert [item["title"] for item in rated] == ["Piranesi"]

    seeds = select_seed_reads(reads)
    assert [item["title"] for item in seeds] == ["Piranesi"]

    identity_index = ReadIdentityIndex.from_reads(reads)
    assert identity_index.matches({"title": "Clean Code", "author": "Robert C. Martin"})
    assert identity_index.matches({"title": "Unrated Manual", "author": "Jane Doe"})
    assert identity_index.matches({"title": "Piranesi", "author": "Susanna Clarke"})


def test_profile_rater_inputs_and_publication_year_checks_skip_excluded_reads(
    exclusion_db,
):
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(id, title, author, rating, source, exclude_from_recommendations) "
            "VALUES(1, 'Active Favorite', 'Author A', 5, 'manual', 0)"
        )
        con.execute(
            "INSERT INTO reads(id, title, author, rating, source, exclude_from_recommendations) "
            "VALUES(2, 'Excluded Outlier', 'Author B', 5, 'manual', 1)"
        )

    _config, rated_reads, _embeddings = main._load_reading_history_rater_inputs()
    assert [int(item["id"]) for item in rated_reads] == [1]

    pub_years = main._rated_publication_years()
    assert list(pub_years.keys()) == [1]

    identity_index, _projected = main._load_recommendation_read_context()
    assert identity_index.matches({"title": "Excluded Outlier", "author": "Author B"})


def test_reading_history_api_toggles_exclusion_preserves_fields_and_queues_score(
    exclusion_db, monkeypatch
):
    cleared_profiles: list[str] = []
    monkeypatch.setattr(
        main,
        "clear_llm_rerank_cache",
        lambda profile_id: cleared_profiles.append(profile_id),
    )

    with transaction() as con:
        con.execute(
            "INSERT INTO reads(id, title, author, rating, read_at, source, review) "
            "VALUES(10, 'Work Handbook', 'Tech Author', 5, '2025-04-12', 'manual', 'Useful reference')"
        )
        con.execute(
            "INSERT INTO reads(id, title, author, rating, read_at, source, review) "
            "VALUES(11, 'Unrated Gift', 'Gift Author', NULL, NULL, 'manual', '')"
        )

    with TestClient(main.app) as client:
        headers = authenticated_headers()

        listing = client.get("/api/reading-history", headers=headers)
        assert listing.status_code == 200
        by_id = {entry["id"]: entry for entry in listing.json()}
        assert by_id[10]["exclude_from_recommendations"] is False
        assert by_id[11]["exclude_from_recommendations"] is False

        # Reject non-boolean payloads
        bad = client.put(
            "/api/reading-history/10",
            headers=headers,
            json={"exclude_from_recommendations": "yes"},
        )
        assert bad.status_code == 422

        # Exclude rated book: preserves rating, read_at, review; clears rerank cache; queues score job
        excluded_resp = client.put(
            "/api/reading-history/10",
            headers=headers,
            json={"exclude_from_recommendations": True},
        )
        assert excluded_resp.status_code == 200
        excluded_body = excluded_resp.json()
        assert excluded_body["exclude_from_recommendations"] is True
        assert excluded_body["rating"] == 5
        assert excluded_body["read_at"] == "2025-04-12"
        assert excluded_body["review"] == "Useful reference"
        assert excluded_body["job_id"]
        assert cleared_profiles

        queued_job = row("SELECT kind, status FROM jobs WHERE id=?", (excluded_body["job_id"],))
        assert queued_job == {"kind": "score", "status": "queued"}

        # Exclude an unrated book, then rate it later -> exclusion remains True
        excl_unrated = client.put(
            "/api/reading-history/11",
            headers=headers,
            json={"exclude_from_recommendations": True},
        )
        assert excl_unrated.status_code == 200
        assert excl_unrated.json()["exclude_from_recommendations"] is True

        rate_later = client.put(
            "/api/reading-history/11",
            headers=headers,
            json={"rating": 5},
        )
        assert rate_later.status_code == 200
        assert rate_later.json()["rating"] == 5
        assert rate_later.json()["exclude_from_recommendations"] is True

        # Re-include book 10
        reinclude = client.put(
            "/api/reading-history/10",
            headers=headers,
            json={"exclude_from_recommendations": False},
        )
        assert reinclude.status_code == 200
        assert reinclude.json()["exclude_from_recommendations"] is False
        assert reinclude.json()["job_id"]


def test_goodreads_csv_and_rss_reimports_preserve_exclude_from_recommendations(
    exclusion_db, monkeypatch
):
    csv_initial = (
        "Book Id,Title,Author,ISBN13,My Rating,Date Read,Exclusive Shelf\n"
        '1,Piranesi,Susanna Clarke,="9781635575637",5,2024/11/18,read\n'
    ).encode("utf-8")
    assert import_csv(csv_initial) == {"imported": 1, "source": "goodreads_csv"}

    with transaction() as con:
        con.execute(
            "UPDATE reads SET exclude_from_recommendations = 1 WHERE title = 'Piranesi'"
        )

    csv_reimport = (
        "Book Id,Title,Author,ISBN13,My Rating,Date Read,Exclusive Shelf\n"
        '1,Piranesi,Susanna Clarke,="9781635575637",4,2024/11/19,read\n'
    ).encode("utf-8")
    assert import_csv(csv_reimport) == {"imported": 1, "source": "goodreads_csv"}

    after_csv = row("SELECT rating, exclude_from_recommendations FROM reads WHERE title='Piranesi'")
    assert after_csv is not None
    assert after_csv["rating"] == 4
    assert after_csv["exclude_from_recommendations"] == 1

    rss_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0">
      <channel>
        <title>Goodreads Read Shelf</title>
        <item>
          <title><![CDATA[Piranesi]]></title>
          <author_name><![CDATA[Susanna Clarke]]></author_name>
          <isbn><![CDATA[9781635575637]]></isbn>
          <user_rating>5</user_rating>
          <user_read_at>Tue, 20 Nov 2024 00:00:00 +0000</user_read_at>
          <user_shelves>read</user_shelves>
        </item>
      </channel>
    </rss>
    """

    async def fake_fetch_bytes(_url, **_kwargs):
        return rss_xml, "application/rss+xml"

    monkeypatch.setattr(ingestion, "fetch_bytes", fake_fetch_bytes)
    rss_imported = asyncio.run(
        import_goodreads_rss(
            "https://www.goodreads.com/review/list_rss/12345?shelf=read"
        )
    )
    assert rss_imported == 1

    after_rss = row("SELECT rating, exclude_from_recommendations FROM reads WHERE title='Piranesi'")
    assert after_rss is not None
    assert after_rss["rating"] == 5
    assert after_rss["exclude_from_recommendations"] == 1
