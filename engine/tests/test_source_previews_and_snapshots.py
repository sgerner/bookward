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
from afterword_engine.database import initialize, normalize_key, row, transaction
from afterword_engine.ingestion import parse_book_items
from afterword_engine.main import app, handle_job
from afterword_engine.quality import APPLE_BOOKS_SEARCH


@pytest.fixture()
def database(tmp_path: Path):
    settings.db = str(tmp_path / "previews-and-snapshots.db")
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
def test_completed_one_time_snapshot_reenable_preserves_scan_timestamp_and_restores_candidates_when_url_returns_404(
    database, monkeypatch
):
    _pin_public_dns(monkeypatch)

    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title, author, rating, source) VALUES(?, ?, 5, 'manual')",
            ("Hyperion", "Dan Simmons"),
        )
        source_id = con.execute(
            "INSERT INTO sources(name, url, enabled, lifecycle) "
            "VALUES(?, ?, 1, 'one_time')",
            (
                "2026 Nebula Finalists",
                "https://books.example.test/snapshot.xml",
            ),
        ).lastrowid

    snapshot_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0">
      <channel>
        <title>Snapshot Award List</title>
        <item>
          <title>Starlight Archive</title>
          <author>Elena Rostova</author>
          <description>Deep space archaeology and interstellar diplomacy.</description>
          <category>Science Fiction</category>
          <link>https://books.example.test/starlight-archive</link>
        </item>
        <item>
          <title>Orbital Choir</title>
          <author>Marcus Sterling</author>
          <description>Generation ship mystery among singing habitats.</description>
          <category>Space Opera</category>
          <link>https://books.example.test/orbital-choir</link>
        </item>
      </channel>
    </rss>
    """
    initial_route = respx.get("https://93.184.216.34/snapshot.xml").mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": "application/rss+xml"},
            text=snapshot_xml,
        )
    )
    respx.get(OPEN_LIBRARY_SEARCH).mock(
        return_value=httpx.Response(
            200,
            json={
                "docs": [
                    {
                        "key": "/works/OL900001W",
                        "title": "Starlight Archive",
                        "author_name": ["Elena Rostova"],
                    },
                    {
                        "key": "/works/OL900002W",
                        "title": "Orbital Choir",
                        "author_name": ["Marcus Sterling"],
                    },
                ]
            },
        )
    )
    respx.get(GOOGLE_BOOKS_SEARCH).mock(
        return_value=httpx.Response(200, json={"items": []})
    )
    respx.get(APPLE_BOOKS_SEARCH).mock(
        return_value=httpx.Response(200, json={"results": []})
    )

    scan_result = asyncio.run(handle_job(f"source:{source_id}"))
    assert scan_result["collected"] == 2
    assert initial_route.call_count == 1

    scanned_source = row("SELECT * FROM sources WHERE id=?", (source_id,))
    assert scanned_source["last_scanned_at"] is not None
    assert scanned_source["last_attempted_at"] is not None
    assert scanned_source["last_status"] == "ok:2"
    original_scanned_at = scanned_source["last_scanned_at"]
    original_attempted_at = scanned_source["last_attempted_at"]

    # Upstream snapshot page now goes offline (HTTP 404).
    offline_route = respx.get("https://93.184.216.34/snapshot.xml").mock(
        return_value=httpx.Response(404, text="Not Found")
    )
    offline_route.calls.clear()

    with TestClient(app, headers=_auth_headers()) as client:
        before_disable = client.get("/api/overview").json()
        assert {
            book["title"] for book in before_disable["recommendations"]
        } == {"Starlight Archive", "Orbital Choir"}

        # Disable completed one-time snapshot -> hides books while keeping snapshot metadata.
        disabled_resp = client.put(f"/api/sources/{source_id}/toggle")
        assert disabled_resp.status_code == 200
        disabled_payload = disabled_resp.json()
        assert disabled_payload["id"] == source_id
        assert disabled_payload["enabled"] == 0
        assert disabled_payload["job_id"] is None
        assert disabled_payload["demoted_candidates"] == 2
        assert disabled_payload["affected_recommended"] == 2
        assert disabled_payload["purged_demo"] == 0
        assert disabled_payload["source"]["last_scanned_at"] == original_scanned_at
        assert disabled_payload["source"]["last_attempted_at"] == original_attempted_at
        after_disable_source = row("SELECT * FROM sources WHERE id=?", (source_id,))
        assert after_disable_source["enabled"] == 0
        assert after_disable_source["last_scanned_at"] == original_scanned_at
        assert after_disable_source["last_attempted_at"] == original_attempted_at
        assert client.get("/api/overview").json()["recommendations"] == []

        # Re-enable completed one-time snapshot -> preserves last_scanned_at and queues 'score', NOT 'source:{id}'.
        reenabled_resp = client.put(f"/api/sources/{source_id}/toggle")
        assert reenabled_resp.status_code == 200
        reenabled_payload = reenabled_resp.json()
        assert reenabled_payload["id"] == source_id
        assert reenabled_payload["job_id"] is not None

        queued_job = row(
            "SELECT kind, status FROM jobs WHERE id=?",
            (reenabled_payload["job_id"],),
        )
        assert queued_job == {"kind": "score", "status": "queued"}

        reenabled_source = row("SELECT * FROM sources WHERE id=?", (source_id,))
        assert reenabled_source["enabled"] == 1
        assert reenabled_source["last_scanned_at"] == original_scanned_at
        assert reenabled_source["last_attempted_at"] == original_attempted_at
        assert reenabled_source["last_status"] == "ok:2"

        # Running the queued score job restores the retained snapshot candidates without touching the 404 URL.
        asyncio.run(handle_job("score"))
        assert offline_route.call_count == 0
        restored_overview = client.get("/api/overview").json()
        assert {
            book["title"] for book in restored_overview["recommendations"]
        } == {"Starlight Archive", "Orbital Choir"}
        post_score_source = row("SELECT * FROM sources WHERE id=?", (source_id,))
        assert not str(post_score_source["last_status"] or "").startswith("error:")
        assert post_score_source["last_status"] == "ok:2"

        # Explicit manual refresh still clears last_scanned_at and queues a fresh source scan.
        refreshed_resp = client.post(f"/api/sources/{source_id}/refresh")
        assert refreshed_resp.status_code == 200
        refresh_job = row(
            "SELECT kind FROM jobs WHERE id=?",
            (refreshed_resp.json()["job_id"],),
        )
        assert refresh_job == {"kind": f"source:{source_id}"}
        assert row("SELECT last_scanned_at FROM sources WHERE id=?", (source_id,)) == {
            "last_scanned_at": None
        }

        # Restore timestamp and confirm filter edits on update_source also clear last_scanned_at and rescan.
        with transaction() as con:
            con.execute(
                "UPDATE sources SET last_scanned_at=? WHERE id=?",
                (original_scanned_at, source_id),
            )
            con.execute("UPDATE jobs SET status='completed' WHERE status='queued'")

        edited_resp = client.put(
            f"/api/sources/{source_id}",
            json={
                "filters": {
                    "include_genres": ["Science Fiction"],
                    "exclude_genres": [],
                }
            },
        )
        assert edited_resp.status_code == 200
        edit_job = row(
            "SELECT kind FROM jobs WHERE id=?",
            (edited_resp.json()["job_id"],),
        )
        assert edit_job == {"kind": f"source:{source_id}"}
        assert row("SELECT last_scanned_at FROM sources WHERE id=?", (source_id,)) == {
            "last_scanned_at": None
        }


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
                ("job-digest", "digest", "running"),
                ("job-done", "source:99", "completed"),
                ("job-failed", "sync", "failed"),
            ],
        )

    with TestClient(app, headers=_auth_headers()) as client:
        active_overview = client.get("/api/overview").json()
        assert active_overview["jobs"]["active"] is True
        assert active_overview["jobs"]["source_ids"] == [5, 11]
        assert active_overview["jobs"]["sync"] is True
        assert active_overview["jobs"]["score"] is True
        assert set(active_overview["jobs"]["job_ids"]) == {
            "job-src-11",
            "job-src-5",
            "job-sync",
            "job-score",
        }
        assert len(active_overview["jobs"]["job_ids"]) == 4

        with transaction() as con:
            con.execute(
                "UPDATE jobs SET status='completed' WHERE status IN ('queued', 'running')"
            )

        settled_overview = client.get("/api/overview").json()
        assert settled_overview["jobs"] == {
            "active": False,
            "source_ids": [],
            "sync": False,
            "score": False,
            "job_ids": [],
        }
