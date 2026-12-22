import asyncio
from datetime import UTC, datetime
import json
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from afterword_engine import author_releases, ingestion
from afterword_engine.config import settings
from afterword_engine.database import initialize, rows, transaction

YEAR = datetime.now(UTC).year
# Work, credited author and rating for each read. OL9A only translated a read.
READS = (("OL1W", "Liked Writer", 4), ("OL2W", "Disliked Writer", 1), ("OL3W", "Other Writer", 3))
AUTHORS = {
    "/works/OL1W": (["OL1A", "OL9A"], ["Liked Writer", "Some Translator"]),
    "/works/OL2W": (["OL2A"], ["Disliked Writer"]),
    "/works/OL3W": (["OL3A"], ["Other Writer"]),
}


def release(number, author, title, **fields):
    return {
        "key": f"/works/OL{number}W", "title": title, "author_key": [author],
        "author_name": ["Liked Writer" if author == "OL1A" else "Other Writer"],
        "first_publish_year": YEAR, **fields,
    }


RELEASES = [
    release(50, "OL3A", "Fair Book", isbn=["9780306406157"]),
    release(51, "OL1A", "Great Book", language=["eng"]),
    release(52, "OL1A", "Libro Nuevo", isbn=["9788437604947"]),
]


@pytest.fixture()
def library(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "releases.db"))
    initialize()
    with transaction() as con:
        con.execute("DELETE FROM reads")
        for work, author, rating in READS:
            con.execute(
                "INSERT INTO reads(title,author,rating,source,openlibrary_work_id) "
                "VALUES(?,?,?,'test',?)",
                (f"Read {work}", author, rating, f"/works/{work}"),
            )


def catalog(monkeypatch, *, fail_page=None, found=None):
    queries = []

    async def request(_client, path):
        query = {key: value[0] for key, value in parse_qs(urlsplit(path).query).items()}
        queries.append(query)
        if query["q"].startswith("key:"):
            docs = [
                {"key": key, "author_key": keys, "author_name": names}
                for key, (keys, names) in AUTHORS.items()
                if key in query["q"]
            ]
            return SimpleNamespace(json=lambda: {"numFound": len(docs), "docs": docs})
        if fail_page == int(query["page"]):
            raise httpx.ReadTimeout("slow")
        docs = RELEASES if query["page"] == "1" else []
        return SimpleNamespace(json=lambda: {"numFound": found or len(docs), "docs": docs})

    monkeypatch.setattr(ingestion, "_request_openlibrary_json", request)
    return queries


def fetch():
    return asyncio.run(
        ingestion._fetch_and_parse_source(author_releases.AUTHOR_RELEASES_URL)
    )[1]


def test_new_books_come_from_verified_authors_the_reader_did_not_dislike(library, monkeypatch):
    queries = catalog(monkeypatch)
    items = fetch()

    assert [(item["title"], item["author"]) for item in items] == [
        ("Great Book", "Liked Writer"),
        ("Fair Book", "Other Writer"),
    ]
    assert items[0]["source_url"] == "https://openlibrary.org/works/OL51W"
    search = queries[1]["q"]
    assert "OL1A" in search and "OL3A" in search
    assert "OL2A" not in search and "OL9A" not in search
    assert f"TO {YEAR + 1}]" in search


def test_a_partial_answer_fails_the_scan_instead_of_dropping_books(library, monkeypatch):
    catalog(monkeypatch, fail_page=2, found=author_releases.RESULTS_PER_REQUEST + 1)
    with pytest.raises(httpx.ReadTimeout):
        fetch()


def test_no_verified_reads_makes_no_requests(library, monkeypatch):
    with transaction() as con:
        con.execute("UPDATE reads SET openlibrary_work_id=''")
    assert catalog(monkeypatch) == fetch() == []


def test_the_source_is_added_once_and_stays_deleted(library):
    query = "SELECT id FROM sources WHERE url=? AND enabled=1"
    assert len(rows(query, (author_releases.AUTHOR_RELEASES_URL,))) == 1
    with transaction() as con:
        con.execute("DELETE FROM sources WHERE url=?", (author_releases.AUTHOR_RELEASES_URL,))
    initialize()
    assert rows(query, (author_releases.AUTHOR_RELEASES_URL,)) == []
    stored = rows("SELECT value FROM settings WHERE key='seeded_default_source_urls'")
    assert author_releases.AUTHOR_RELEASES_URL in json.loads(stored[0]["value"])
