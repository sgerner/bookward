import asyncio
import json
import socket
from pathlib import Path

from fastapi.testclient import TestClient
import httpx
import pytest
import respx

from auth_helpers import authenticated_headers

from afterword_engine import profiles
from afterword_engine.config import settings
from afterword_engine.covers import GOOGLE_BOOKS_SEARCH, OPEN_LIBRARY_SEARCH
from afterword_engine.database import initialize, normalize_key, transaction
from afterword_engine.ingestion import parse_book_items, preview_source
from afterword_engine.main import app


@pytest.fixture()
def database(tmp_path: Path):
    settings.db = str(tmp_path / "previews-and-jobs.db")
    initialize(seed_demo=False)
    profiles.initialize_auth()
    return settings.db


def _auth_headers() -> dict[str, str]:
    return authenticated_headers()


def _pin_public_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )


def test_parse_book_items_extracts_rss_and_atom_categories_into_normalized_genres():
    rss_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/">
      <channel>
        <title>Sci-Fi Shelf</title>
        <item>
          <title>Children of Time</title>
          <author>Adrian Tchaikovsky</author>
          <link>https://books.example.test/children-of-time</link>
          <description>Terraforming and uplifted spiders across millennia.</description>
          <category>Science Fiction</category>
          <category>813.6 Space Opera</category>
          <category>Staff Picks</category>
          <dc:subject>science-fiction</dc:subject>
        </item>
        <item>
          <title>Untagged Pick</title>
          <author>Jane Roe</author>
          <link>https://books.example.test/untagged-pick</link>
        </item>
      </channel>
    </rss>
    """.strip()
    rss_items = parse_book_items(
        rss_xml.encode("utf-8"),
        "application/rss+xml",
        "https://books.example.test/rss.xml",
    )
    assert len(rss_items) == 2
    assert rss_items[0]["title"] == "Children of Time"
    assert rss_items[0]["genres"] == ["Science Fiction", "Space Opera"]
    assert rss_items[1]["title"] == "Untagged Pick"
    assert rss_items[1]["genres"] == []

    atom_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <feed xmlns="http://www.w3.org/2005/Atom">
      <title>Atom Book Club</title>
      <entry>
        <title>Project Hail Mary</title>
        <author><name>Andy Weir</name></author>
        <link href="https://books.example.test/hail-mary" />
        <summary>Lone astronaut mission to save Sol.</summary>
        <category term="sci-fi" label="Science Fiction" />
        <category term="First Contact" />
      </entry>
    </feed>
    """.strip()
    atom_items = parse_book_items(
        atom_xml.encode("utf-8"),
        "application/atom+xml",
        "https://books.example.test/atom.xml",
    )
    assert len(atom_items) == 1
    assert atom_items[0]["title"] == "Project Hail Mary"
    assert atom_items[0]["author"] == "Andy Weir"
    assert atom_items[0]["genres"] == ["Science Fiction", "sci-fi", "First Contact"]


@respx.mock
def test_preview_source_hydrates_stored_candidate_genres_without_relooking_up_known_books(
    database, monkeypatch
):
    _pin_public_dns(monkeypatch)

    with transaction() as con:
        con.execute(
            "INSERT INTO candidates(title, author, genres, normalized_key, status) "
            "VALUES(?, ?, ?, ?, 'recommended')",
            (
                "Orbiting Suns",
                "Nora Vance",
                json.dumps(["Science Fiction", "Space Opera"]),
                normalize_key("Orbiting Suns", "Nora Vance"),
            ),
        )
        con.execute(
            "INSERT INTO candidates(title, author, genres, normalized_key, status) "
            "VALUES(?, ?, ?, ?, 'new')",
            (
                "Regency Manor",
                "Clara Bell",
                json.dumps(["Historical Romance"]),
                normalize_key("Regency Manor", "Clara Bell"),
            ),
        )

    feed_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0">
      <channel>
        <title>Mixed Untagged Feed</title>
        <item>
          <title>Orbiting Suns</title>
          <author>Nora Vance</author>
          <link>https://books.example.test/orbiting-suns</link>
        </item>
        <item>
          <title>Regency Manor</title>
          <author>Clara Bell</author>
          <link>https://books.example.test/regency-manor</link>
        </item>
        <item>
          <title>Unindexed Nebula</title>
          <author>Kai Chen</author>
          <link>https://books.example.test/unindexed-nebula</link>
        </item>
        <item>
          <title>Silent Star</title>
          <author>Mira Sol</author>
          <link>https://books.example.test/silent-star</link>
        </item>
      </channel>
    </rss>
    """
    feed_route = respx.get("https://93.184.216.34/untagged-feed.xml").mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": "application/rss+xml"},
            text=feed_xml,
        )
    )
    ol_route = respx.get(OPEN_LIBRARY_SEARCH).mock(
        return_value=httpx.Response(200, json={"docs": []})
    )
    gb_route = respx.get(GOOGLE_BOOKS_SEARCH).mock(
        return_value=httpx.Response(200, json={"items": []})
    )

    with TestClient(app, headers=_auth_headers()) as client:
        response = client.post(
            "/api/sources/preview",
            json={
                "url": "https://books.example.test/untagged-feed.xml",
                "filters": {
                    "include_genres": ["Science Fiction"],
                    "exclude_genres": ["Historical Romance"],
                },
            },
        )

    assert response.status_code == 200
    payload = response.json()
    assert feed_route.call_count == 1
    queried_urls = [
        str(call.request.url)
        for route in (ol_route, gb_route)
        for call in route.calls
    ]
    assert not any("Orbiting" in url or "Regency" in url for url in queried_urls)
    assert payload["raw_count"] == 4
    assert payload["count"] == 1
    assert payload["untagged_count"] == 2
    assert [book["title"] for book in payload["sample"]] == ["Orbiting Suns"]


@respx.mock
def test_preview_source_reports_untagged_books_without_creating_uninitialized_profile_db(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    _pin_public_dns(monkeypatch)
    uninitialized_db = tmp_path / "cold-preview.db"
    monkeypatch.setattr(settings, "db", str(uninitialized_db))
    assert not uninitialized_db.exists()

    feed_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0">
      <channel>
        <title>Untagged Cold Feed</title>
        <item>
          <title>Deep Drift</title>
          <author>Avery Lin</author>
          <link>https://books.example.test/deep-drift</link>
        </item>
        <item>
          <title>Far Horizon</title>
          <author>Solenne Park</author>
          <link>https://books.example.test/far-horizon</link>
        </item>
      </channel>
    </rss>
    """
    respx.get("https://93.184.216.34/cold-feed.xml").mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": "application/rss+xml"},
            text=feed_xml,
        )
    )
    respx.get(OPEN_LIBRARY_SEARCH).mock(
        return_value=httpx.Response(200, json={"docs": []})
    )
    respx.get(GOOGLE_BOOKS_SEARCH).mock(
        return_value=httpx.Response(200, json={"items": []})
    )

    result = asyncio.run(
        preview_source(
            "https://books.example.test/cold-feed.xml",
            filters={"include_genres": ["Science Fiction"], "exclude_genres": []},
        )
    )
    assert result["raw_count"] == 2
    assert result["count"] == 0
    assert result["untagged_count"] == 2
    assert not uninitialized_db.exists()


def test_overview_payload_exposes_active_source_sync_and_score_jobs_until_settled(
    database,
):
    with transaction() as con:
        con.executemany(
            "INSERT INTO jobs(id, kind, status) VALUES(?, ?, ?)",
            [
                ("job-src-11", "source:11", "running"),
                ("job-src-5", "source:5", "queued"),
                ("job-sync", "sync_due", "queued"),
                ("job-score", "score", "running"),
                ("job-quality", "candidate_quality_recovery", "running"),
                ("job-digest", "digest", "running"),
                ("job-done", "source:99", "complete"),
                ("job-failed", "sync", "failed"),
            ],
        )

    with TestClient(app, headers=_auth_headers()) as client:
        active_overview = client.get("/api/overview").json()
        assert active_overview["preparation"] == {
            "active": True,
            "scanning": True,
            "scoring": True,
        }
        assert active_overview["jobs"]["active"] is True
        assert active_overview["jobs"]["source_ids"] == [5, 11]
        assert active_overview["jobs"]["sync"] is True
        assert active_overview["jobs"]["score"] is True
        assert set(active_overview["jobs"]["job_ids"]) == {
            "job-src-11",
            "job-src-5",
            "job-sync",
            "job-score",
            "job-quality",
        }
        assert len(active_overview["jobs"]["job_ids"]) == 5

        with transaction() as con:
            con.execute(
                "UPDATE jobs SET status='complete' WHERE status IN ('queued', 'running')"
            )

        settled_overview = client.get("/api/overview").json()
        assert settled_overview["jobs"] == {
            "active": False,
            "source_ids": [],
            "sync": False,
            "score": False,
            "job_ids": [],
        }
