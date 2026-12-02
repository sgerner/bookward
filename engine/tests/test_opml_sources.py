from __future__ import annotations

import asyncio
import json
from pathlib import Path
import socket
import uuid
import xml.etree.ElementTree as ET

from fastapi.testclient import TestClient
import httpx
import pytest
import respx

from auth_helpers import authenticated_headers

from afterword_engine import profiles
from afterword_engine.config import settings
from afterword_engine.database import initialize, row, rows, transaction
from afterword_engine.main import app, handle_job
from afterword_engine.opml import OPML_MAX_BYTES, OPML_MAX_SKIP_REASONS
from afterword_engine.tenancy import profile_scope


@pytest.fixture()
def database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "opml-test.db"))
    monkeypatch.setattr(settings, "backup_dir", str(tmp_path / "backups"))
    initialize()
    profiles.initialize_auth()
    return settings.db


def _mock_public_dns(monkeypatch: pytest.MonkeyPatch, mapping: dict[str, str]) -> None:
    def fake_getaddrinfo(host: str, port: int, *args, **kwargs):
        ip = mapping.get(host.lower().rstrip("."))
        if not ip:
            raise socket.gaierror("Name or service not known")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)


def test_opml_nested_outlines_lifecycle_filters_and_reupload_dedupe(
    database, monkeypatch: pytest.MonkeyPatch
):
    _mock_public_dns(
        monkeypatch,
        {
            "reactor.example": "93.184.216.34",
            "www.locus.example": "93.184.216.35",
            "bookseller.example": "93.184.216.36",
        },
    )
    opml_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<opml version="2.0">
  <head><title>Book Subscriptions</title></head>
  <body>
    <outline text="Speculative Fiction">
      <outline text="Magazines">
        <outline type="rss" text="Reactor Label" title="Reactor Magazine" xmlUrl="https://reactor.example/feed.xml" htmlUrl="https://reactor.example/" />
        <outline type="rss" text="" xmlUrl="https://www.locus.example/rss" />
      </outline>
      <outline type="rss" text="Duplicate Reactor" xmlUrl="https://REACTOR.example/feed.xml" />
    </outline>
    <outline version="1.0" text="Indie Bookseller" url="https://bookseller.example/new.atom" />
  </body>
</opml>
"""

    headers = authenticated_headers()
    with TestClient(app) as client:
        first = client.post(
            "/api/sources/opml",
            headers=headers,
            files={"file": ("feeds.opml", opml_xml, "text/x-opml")},
            data={
                "lifecycle": "one_time",
                "filters": json.dumps(
                    {
                        "include_genres": ["science fiction", "fantasy"],
                        "exclude_genres": ["romance"],
                    }
                ),
            },
        )
        assert first.status_code == 200, first.text
        payload = first.json()
        assert payload["imported"] == 3
        assert payload["duplicates"] == 1
        assert payload["skipped"] == 0
        assert payload["skip_reasons"] == []
        assert payload["lifecycle"] == "one_time"
        assert payload["filters"] == {
            "include_genres": ["science fiction", "fantasy"],
            "exclude_genres": ["romance"],
        }
        assert payload["job_id"] is not None

        queued_jobs = rows("SELECT id, kind, status FROM jobs WHERE kind='sync'")
        assert len(queued_jobs) == 1
        assert queued_jobs[0]["id"] == payload["job_id"]
        assert queued_jobs[0]["status"] == "queued"

        inserted = rows(
            "SELECT name, url, enabled, lifecycle, filters FROM sources WHERE id IN (?,?,?) ORDER BY id",
            tuple(payload["source_ids"]),
        )
        assert [item["name"] for item in inserted] == [
            "Reactor Magazine",
            "locus.example",
            "Indie Bookseller",
        ]
        assert [item["url"] for item in inserted] == [
            "https://reactor.example/feed.xml",
            "https://www.locus.example/rss",
            "https://bookseller.example/new.atom",
        ]
        assert all(item["enabled"] == 1 for item in inserted)
        assert all(item["lifecycle"] == "one_time" for item in inserted)
        assert all(
            json.loads(item["filters"])
            == {
                "include_genres": ["science fiction", "fantasy"],
                "exclude_genres": ["romance"],
            }
            for item in inserted
        )

        # Clear queued job so we verify re-uploading queues zero new sync jobs.
        with transaction() as con:
            con.execute("DELETE FROM jobs")

        second = client.post(
            "/api/sources/opml",
            headers=headers,
            files={"file": ("feeds.opml", opml_xml, "text/x-opml")},
        )
        assert second.status_code == 200, second.text
        repeat = second.json()
        assert repeat["imported"] == 0
        assert repeat["duplicates"] == 4
        assert repeat["skipped"] == 0
        assert repeat["job_id"] is None
        assert rows("SELECT id FROM jobs WHERE kind='sync'") == []


def test_opml_skips_http_ssrf_inline_nyt_and_missing_urls_with_bounded_reasons(
    database, monkeypatch: pytest.MonkeyPatch
):
    _mock_public_dns(
        monkeypatch,
        {
            "valid.example": "93.184.216.34",
            "private.example": "10.0.0.25",
            "loopback.example": "127.0.0.1",
            "linklocal.example": "169.254.169.254",
        },
    )

    extra_invalid = "\n".join(
        f'<outline type="rss" text="HTTP {idx}" xmlUrl="http://plain-{idx}.example/feed.xml" />'
        for idx in range(30)
    )
    opml_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<opml version="1.0">
  <body>
    <outline type="rss" text="Valid Feed" xmlUrl="https://valid.example/books.xml?token=secret123" />
    <outline type="rss" text="HTTP Feed" xmlUrl="http://valid.example/insecure.xml" />
    <outline type="rss" text="Private IP" xmlUrl="https://private.example/internal.xml" />
    <outline type="rss" text="Loopback IP" xmlUrl="https://loopback.example/local.xml" />
    <outline type="rss" text="Metadata SSRF" xmlUrl="https://linklocal.example/meta.xml" />
    <outline type="rss" text="Localhost" xmlUrl="https://localhost/feed.xml" />
    <outline type="rss" text="Inline NYT Key" xmlUrl="https://api.nytimes.com/svc/books/v3/lists/overview.json?api-key=SUPER_SECRET_NYT_KEY" />
    <outline type="rss" text="Missing URL" />
    {extra_invalid}
  </body>
</opml>
""".encode("utf-8")

    headers = authenticated_headers()
    with TestClient(app) as client:
        res = client.post(
            "/api/sources/opml",
            headers=headers,
            files={"file": ("mixed.xml", opml_xml, "application/xml")},
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["imported"] == 1
        assert body["duplicates"] == 0
        assert body["skipped"] == 37
        assert len(body["skip_reasons"]) == OPML_MAX_SKIP_REASONS
        serialized = json.dumps(body)
        assert "SUPER_SECRET_NYT_KEY" not in serialized
        reasons_text = " | ".join(item["reason"] for item in body["skip_reasons"])
        assert "HTTPS" in reasons_text
        assert "Private, loopback, and link-local" in reasons_text
        assert "Local addresses" in reasons_text
        assert "NYT credentials" in reasons_text
        assert "Missing feed URL" in reasons_text


@pytest.mark.parametrize(
    ("payload", "expected_status", "expected_fragment"),
    [
        (b"", 400, "empty"),
        (b"   \n\t  ", 400, "empty"),
        (b"<opml version='2.0'><body><outline", 400, "Malformed"),
        (b"<rss version='2.0'><channel/></rss>", 400, "Invalid OPML"),
        (b"<opml version='2.0'><head/></opml>", 400, "Invalid OPML"),
        (b"<opml version='2.0'><body><outline text='Empty Folder'/></body></opml>", 400, "No feed URLs"),
        (
            b'<?xml version="1.0"?><!DOCTYPE opml [<!ELEMENT opml ANY>]><opml version="2.0"><body><outline xmlUrl="https://a.example/rss"/></body></opml>',
            400,
            "DOCTYPE or ENTITY",
        ),
        (
            b'<?xml version="1.0"?><!entity lol "lol"><opml version="2.0"><body><outline xmlUrl="https://a.example/rss"/></body></opml>',
            400,
            "DOCTYPE or ENTITY",
        ),
        (
            '<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE opml><opml version="2.0"><body><outline xmlUrl="https://a.example/rss"/></body></opml>'.encode(
                "utf-16"
            ),
            400,
            "DOCTYPE or ENTITY",
        ),
        (
            b'<?xml version="1.0"?><opml version="2.0"><body>'
            + (b"<!-- pad -->" * 200_000)
            + b"</body></opml>",
            413,
            "2 MB",
        ),
    ],
)
def test_opml_rejects_malformed_dtd_entity_empty_and_oversized_payloads(
    database,
    payload: bytes,
    expected_status: int,
    expected_fragment: str,
):
    if expected_status == 413:
        assert len(payload) > OPML_MAX_BYTES
    headers = authenticated_headers()
    with TestClient(app) as client:
        res = client.post(
            "/api/sources/opml",
            headers=headers,
            files={"file": ("bad.opml", payload, "application/xml")},
        )
        assert res.status_code == expected_status, res.text
        assert expected_fragment.lower() in res.json()["detail"].lower()


def test_opml_enforces_250_unique_feed_cap(database, monkeypatch: pytest.MonkeyPatch):
    _mock_public_dns(
        monkeypatch,
        {f"feed-{idx}.example": "93.184.216.34" for idx in range(255)},
    )
    headers = authenticated_headers()

    too_many = (
        '<?xml version="1.0"?><opml version="2.0"><body>'
        + "".join(
            f'<outline type="rss" text="Feed {idx}" xmlUrl="https://feed-{idx}.example/rss" />'
            for idx in range(251)
        )
        + "</body></opml>"
    ).encode("utf-8")

    exactly_250 = (
        '<?xml version="1.0"?><opml version="2.0"><body>'
        + "".join(
            f'<outline type="rss" text="Feed {idx}" xmlUrl="https://feed-{idx}.example/rss" />'
            for idx in range(250)
        )
        + "</body></opml>"
    ).encode("utf-8")

    with TestClient(app) as client:
        over = client.post(
            "/api/sources/opml",
            headers=headers,
            files={"file": ("251.opml", too_many, "application/xml")},
        )
        assert over.status_code == 400
        assert "250" in over.json()["detail"]

        ok = client.post(
            "/api/sources/opml",
            headers=headers,
            files={"file": ("250.opml", exactly_250, "application/xml")},
        )
        assert ok.status_code == 200, ok.text
        assert ok.json()["imported"] == 250


def test_opml_export_and_v1_profile_isolation(database, monkeypatch: pytest.MonkeyPatch):
    _mock_public_dns(
        monkeypatch,
        {
            "alpha-books.example": "93.184.216.34",
            "disabled-books.example": "93.184.216.35",
            "beta-books.example": "93.184.216.36",
        },
    )

    admin_headers = authenticated_headers()
    second_account = profiles.create_account(
        "reader-two", "second-reader-strong-password", role="user"
    )
    profiles.update_password(second_account["id"], f"cred-{uuid.uuid4().hex}")
    second_profile_id = second_account["profile_id"]
    with profile_scope(second_profile_id):
        initialize()
    second_session, _ = profiles.create_session(second_account["id"])
    second_session_headers = {"x-bookward-session": second_session}

    alpha_opml = b"""<?xml version="1.0" encoding="UTF-8"?>
<opml version="2.0">
  <body>
    <outline text="Alpha Sci-Fi &amp; Fantasy" xmlUrl="https://alpha-books.example/feed.xml" />
    <outline text="Disabled Custom" xmlUrl="https://disabled-books.example/feed.xml" />
  </body>
</opml>
"""

    with TestClient(app) as client:
        admin_token = client.post(
            "/api/settings/api-tokens",
            headers=admin_headers,
            json={"name": "admin-opml-cli"},
        ).json()["token"]
        second_token = client.post(
            "/api/settings/api-tokens",
            headers=second_session_headers,
            json={"name": "opml-cli"},
        ).json()["token"]

        unauth = client.get("/api/v1/sources/opml")
        assert unauth.status_code == 401

        imported_alpha = client.post(
            "/api/sources/opml",
            headers=admin_headers,
            files={"file": ("alpha.opml", alpha_opml, "text/x-opml")},
        )
        assert imported_alpha.status_code == 200
        disabled_id = imported_alpha.json()["source_ids"][1]

        # Disable the second custom source; export should include only enabled custom sources
        # and exclude default, builtin, association, and disabled sources.
        toggled = client.put(f"/api/sources/{disabled_id}/toggle", headers=admin_headers)
        assert toggled.status_code == 200

        exported_internal = client.get("/api/sources/opml", headers=admin_headers)
        assert exported_internal.status_code == 200
        assert "xml" in exported_internal.headers["content-type"]
        assert "bookward-sources.opml" in exported_internal.headers.get(
            "content-disposition", ""
        )

        exported_v1 = client.get(
            "/api/v1/sources/opml",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert exported_v1.status_code == 200
        root = ET.fromstring(exported_v1.content)
        assert root.tag == "opml"
        assert root.attrib.get("version") == "2.0"
        outlines = root.findall("./body/outline")
        assert len(outlines) == 1
        assert outlines[0].attrib["xmlUrl"] == "https://alpha-books.example/feed.xml"
        assert outlines[0].attrib["title"] == "Alpha Sci-Fi & Fantasy"

        # Second profile starts with zero custom sources in its OPML export.
        second_initial_export = client.get(
            "/api/v1/sources/opml",
            headers={"Authorization": f"Bearer {second_token}"},
        )
        assert second_initial_export.status_code == 200
        assert ET.fromstring(second_initial_export.content).findall("./body/outline") == []

        # Import exported OPML + a profile-specific feed into second profile via raw XML body (Miniflux style).
        raw_opml = b"""<?xml version="1.0" encoding="UTF-8"?>
<opml version="2.0">
  <body>
    <outline text="Alpha Sci-Fi &amp; Fantasy" xmlUrl="https://alpha-books.example/feed.xml" />
    <outline text="Beta Only" xmlUrl="https://beta-books.example/rss.xml" />
  </body>
</opml>
"""
        v1_import = client.post(
            "/api/v1/sources/opml?lifecycle=one_time&include_genres=mystery",
            headers={
                "Authorization": f"Bearer {second_token}",
                "Content-Type": "application/xml",
            },
            content=raw_opml,
        )
        assert v1_import.status_code == 200, v1_import.text
        v1_body = v1_import.json()
        assert v1_body["imported"] == 2
        assert v1_body["lifecycle"] == "one_time"
        assert v1_body["filters"] == {
            "include_genres": ["mystery"],
            "exclude_genres": [],
        }

        # Admin profile still does not see Beta Only.
        admin_reexport = client.get("/api/sources/opml", headers=admin_headers)
        admin_urls = [
            el.attrib["xmlUrl"]
            for el in ET.fromstring(admin_reexport.content).findall("./body/outline")
        ]
        assert admin_urls == ["https://alpha-books.example/feed.xml"]

        # Second profile exports both Alpha and Beta.
        second_reexport = client.get(
            "/api/v1/sources/opml",
            headers={"Authorization": f"Bearer {second_token}"},
        )
        second_urls = [
            el.attrib["xmlUrl"]
            for el in ET.fromstring(second_reexport.content).findall("./body/outline")
        ]
        assert second_urls == [
            "https://alpha-books.example/feed.xml",
            "https://beta-books.example/rss.xml",
        ]


@respx.mock
def test_opml_batch_sync_job_scans_and_scores_imported_feeds(
    database, monkeypatch: pytest.MonkeyPatch
):
    _mock_public_dns(
        monkeypatch,
        {
            "feed-one.example": "93.184.216.34",
            "feed-two.example": "93.184.216.35",
        },
    )
    # Disable pre-seeded default web sources so the sync pass scans only our newly imported OPML feeds.
    with transaction() as con:
        con.execute("UPDATE sources SET enabled=0 WHERE kind='web'")

    # Pinned source fetches connect to the resolved IP with the Host header preserved.
    respx.get(url__regex=r"^https://93\.184\.216\.34/rss\.xml$").mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": "application/rss+xml"},
            content=b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>Feed One</title>
  <item>
    <title>The Mountain in the Sea by Ray Nayler</title>
    <link>https://feed-one.example/books/mountain-in-the-sea</link>
    <description>A speculative novel about consciousness, octopuses, and marine biology.</description>
  </item>
</channel></rss>""",
        )
    )
    respx.get(url__regex=r"^https://93\.184\.216\.35/rss\.xml$").mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": "application/rss+xml"},
            content=b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>Feed Two</title>
  <item>
    <title>Translation State by Ann Leckie</title>
    <link>https://feed-two.example/books/translation-state</link>
    <description>An interstellar mystery exploring identity, diplomacy, and belonging.</description>
  </item>
</channel></rss>""",
        )
    )
    # Stub catalog lookups during post-scan metadata/quality passes.
    respx.route(host="openlibrary.org").mock(
        return_value=httpx.Response(200, json={"docs": [], "numFound": 0})
    )
    respx.route(host="www.googleapis.com").mock(
        return_value=httpx.Response(200, json={"items": [], "totalItems": 0})
    )

    opml_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<opml version="2.0">
  <body>
    <outline text="Feed One" xmlUrl="https://feed-one.example/rss.xml" />
    <outline text="Feed Two" xmlUrl="https://feed-two.example/rss.xml" />
  </body>
</opml>
"""

    headers = authenticated_headers()
    with TestClient(app) as client:
        res = client.post(
            "/api/sources/opml",
            headers=headers,
            files={"file": ("batch.opml", opml_xml, "text/x-opml")},
            data={"lifecycle": "one_time"},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["imported"] == 2
        assert body["job_id"] is not None
        assert len(rows("SELECT id FROM jobs WHERE kind='sync' AND status='queued'")) == 1

    sync_result = asyncio.run(handle_job("sync"))
    assert sync_result["collected"] >= 2
    assert sync_result["scored"] >= 2
    scanned = rows(
        "SELECT last_scanned_at, last_status FROM sources WHERE id IN (?,?)",
        tuple(body["source_ids"]),
    )
    assert all(item["last_scanned_at"] is not None for item in scanned)
