"""Tests for read-only OPDS 1.2 Atom XML catalog and OpenSearch endpoints."""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from afterword_engine import main, profiles
from afterword_engine.atom_feed import ATOM_NAMESPACE, compute_feed_etag
from afterword_engine.custom_lists import (
    add_custom_list_item_in_connection,
    create_custom_list_in_connection,
)
from afterword_engine.database import (
    initialize,
    profile_scope,
    save_saved_filter_presets,
    transaction,
)
from afterword_engine.opds_feed import (
    OPDS_ACQUISITION_LINK_TYPE,
    OPDS_ACQUISITION_MEDIA_TYPE,
    OPDS_IMAGE_REL,
    OPDS_NAVIGATION_MEDIA_TYPE,
    OPDS_THUMBNAIL_REL,
    OPENSEARCH_LINK_TYPE,
    OPENSEARCH_MEDIA_TYPE,
    OPENSEARCH_NAMESPACE,
    OpdsNavigationEntry,
    serialize_opds_acquisition_feed,
    serialize_opds_navigation_feed,
    serialize_opensearch_description,
)
from auth_helpers import authenticated_headers

ATOM_NS = {"atom": ATOM_NAMESPACE}
OS_NS = {"os": OPENSEARCH_NAMESPACE}


def _seed_opds_profile(
    profile_id: str,
    *,
    discover_books: list[dict] | None = None,
    shortlist_books: list[dict] | None = None,
    read_books: list[dict] | None = None,
) -> dict[str, list[int]]:
    candidate_ids: list[int] = []
    read_ids: list[int] = []
    with profile_scope(profile_id):
        initialize(seed_demo=False)
        with transaction() as con:
            con.execute("DELETE FROM custom_list_items")
            con.execute("DELETE FROM custom_lists")
            con.execute("DELETE FROM book_awards")
            con.execute("DELETE FROM recommendation_impressions")
            con.execute("DELETE FROM candidates")
            con.execute("DELETE FROM candidate_quality")
            con.execute("DELETE FROM reads")
            con.execute("DELETE FROM sources")
            cur = con.execute(
                "INSERT INTO sources(name, url, enabled) VALUES(?, ?, 1)",
                ("Bookward OPDS Source", "https://example.com/books.xml"),
            )
            source_id = int(cur.lastrowid)

            for book in discover_books or []:
                cur = con.execute(
                    """
                    INSERT INTO candidates(
                        source_id, title, author, normalized_key, score, genres,
                        release_date, date_kind, page_count, description,
                        source_url, cover_url, status, explanation, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'recommended', ?, ?)
                    """,
                    (
                        source_id,
                        book["title"],
                        book["author"],
                        book["dedupe_key"],
                        book.get("score", 88.0),
                        json.dumps(book.get("genres", ["Science Fiction"])),
                        book.get("release_date", "2025-05-01"),
                        "day",
                        book.get("page_count", 350),
                        book.get("description", "A compelling read."),
                        book.get("url", "https://example.com/book"),
                        book.get("cover_url", ""),
                        json.dumps(book.get("reasons", ["Matches your taste"])),
                        book.get("created_at", "2026-01-10T12:00:00Z"),
                    ),
                )
                cid = int(cur.lastrowid)
                candidate_ids.append(cid)
                con.execute(
                    "INSERT OR REPLACE INTO candidate_quality(candidate_id, quality_status) VALUES(?, 'accepted')",
                    (cid,),
                )

            for book in shortlist_books or []:
                cur = con.execute(
                    """
                    INSERT INTO candidates(
                        source_id, title, author, normalized_key, score, genres,
                        release_date, date_kind, page_count, description,
                        source_url, cover_url, status, explanation, tags, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'saved', ?, ?, ?)
                    """,
                    (
                        source_id,
                        book["title"],
                        book["author"],
                        book["dedupe_key"],
                        book.get("score", 92.0),
                        json.dumps(book.get("genres", ["Fantasy"])),
                        book.get("release_date", "2024-09-10"),
                        "day",
                        book.get("page_count", 410),
                        book.get("description", "Saved for the weekend."),
                        book.get("url", "https://example.com/shortlist-book"),
                        book.get("cover_url", ""),
                        json.dumps(book.get("reasons", ["Saved to Shortlist"])),
                        json.dumps(book.get("tags", [])),
                        book.get("created_at", "2026-01-12T12:00:00Z"),
                    ),
                )
                cid = int(cur.lastrowid)
                candidate_ids.append(cid)
                con.execute(
                    "INSERT OR REPLACE INTO candidate_quality(candidate_id, quality_status) VALUES(?, 'accepted')",
                    (cid,),
                )

            for book in read_books or []:
                cur = con.execute(
                    """
                    INSERT INTO reads(
                        title, author, rating, read_at, isbn, source,
                        review, tags, page_count, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        book["title"],
                        book["author"],
                        book.get("rating", 5.0),
                        book.get("read_at", "2026-01-05"),
                        book.get("isbn", "9780143127550"),
                        book.get("source", "manual"),
                        book.get("review", "Memorable read."),
                        json.dumps(book.get("tags", [])),
                        book.get("page_count", 320),
                        book.get("created_at", "2026-01-06T09:00:00Z"),
                    ),
                )
                read_ids.append(int(cur.lastrowid))

    return {"candidate_ids": candidate_ids, "read_ids": read_ids}


def _create_user_and_headers(username: str) -> tuple[dict, dict[str, str]]:
    profiles.initialize_auth()
    if profiles.account_count() == 0:
        account = profiles.create_first_admin(username, "StrongPass!123456")
    else:
        account = profiles.create_account(username, "StrongPass!123456")
        profiles.update_password(account["id"], "UpdatedPass!123456")
    session_token, _ = profiles.create_session(account["id"])
    return account, {"x-bookward-session": session_token}


def test_opds_serializers_handle_covers_sanitization_and_opensearch():
    nav_xml = serialize_opds_navigation_feed(
        feed_id="urn:bookward:opds:test:root",
        title="Bookward\x00 Catalog",
        subtitle="OPDS\x07 subtitle",
        entries=[
            OpdsNavigationEntry(
                entry_id="urn:bookward:opds:test:nav:discover",
                title="Discover",
                href="/feeds/bkf_demo/opds/discover",
                link_type=OPDS_ACQUISITION_LINK_TYPE,
                summary="Top picks",
            ),
            OpdsNavigationEntry(
                entry_id="urn:bookward:opds:test:nav:bad",
                title="Bad Link",
                href="javascript:alert(1)",
                link_type=OPDS_ACQUISITION_LINK_TYPE,
            ),
        ],
        self_href="/feeds/bkf_demo/opds",
        start_href="/feeds/bkf_demo/opds",
        search_href="/feeds/bkf_demo/opds/opensearch.xml",
    )
    nav_root = ET.fromstring(nav_xml)
    assert nav_root.tag == f"{{{ATOM_NAMESPACE}}}feed"
    assert nav_root.findtext("atom:title", namespaces=ATOM_NS) == "Bookward Catalog"
    nav_entries = nav_root.findall("atom:entry", ATOM_NS)
    assert len(nav_entries) == 1
    assert nav_entries[0].find("atom:link", ATOM_NS).attrib["href"] == "/feeds/bkf_demo/opds/discover"

    acq_xml = serialize_opds_acquisition_feed(
        feed_id="urn:bookward:opds:test:acq",
        title="Bookward — Discover",
        subtitle="Recommendations",
        items=[
            {
                "id": 10,
                "title": "Star\x00light",
                "author": "A. Writer",
                "score": 91.2,
                "genres": ["Science Fiction", "Space Opera"],
                "source_url": "https://example.com/starlight",
                "cover_url": "https://covers.example.com/starlight.png",
                "description": "Control\x02 chars removed.",
                "reasons": ["High similarity"],
                "release_date": "2025-05-01",
                "created_at": "2026-01-10T12:00:00Z",
            },
            {
                "id": 11,
                "title": "Unsafe Cover",
                "author": "B. Writer",
                "cover_url": "javascript:alert(1)",
                "source_url": "data:text/html,hi",
                "rating": 4.5,
                "read_at": "2026-01-05",
                "_opds_entry_kind": "read",
            },
        ],
        self_href="/feeds/bkf_demo/opds/discover",
        start_href="/feeds/bkf_demo/opds",
        up_href="/feeds/bkf_demo/opds",
        search_href="/feeds/bkf_demo/opds/opensearch.xml",
    )
    acq_root = ET.fromstring(acq_xml)
    entries = acq_root.findall("atom:entry", ATOM_NS)
    assert len(entries) == 2

    first_links = entries[0].findall("atom:link", ATOM_NS)
    rels = {link.attrib["rel"]: link.attrib for link in first_links}
    assert rels["alternate"]["href"] == "https://example.com/starlight"
    assert rels[OPDS_IMAGE_REL]["href"] == "https://covers.example.com/starlight.png"
    assert rels[OPDS_IMAGE_REL]["type"] == "image/png"
    assert rels[OPDS_THUMBNAIL_REL]["href"] == "https://covers.example.com/starlight.png"
    assert entries[0].findtext("atom:id", namespaces=ATOM_NS) == "urn:bookward:candidate:10"
    assert "Match score: 91%" in (entries[0].findtext("atom:summary", namespaces=ATOM_NS) or "")

    second_links = entries[1].findall("atom:link", ATOM_NS)
    assert second_links == []
    assert entries[1].findtext("atom:id", namespaces=ATOM_NS) == "urn:bookward:read:11"
    second_summary = entries[1].findtext("atom:summary", namespaces=ATOM_NS) or ""
    assert "Rating: 4.5/5" in second_summary
    assert "Read: 2026-01-05" in second_summary

    # Deterministic ETag
    assert compute_feed_etag(acq_xml) == compute_feed_etag(acq_xml)

    os_xml = serialize_opensearch_description(
        search_template="/feeds/bkf_demo/opds/search?q={searchTerms}"
    )
    os_root = ET.fromstring(os_xml)
    assert os_root.tag == f"{{{OPENSEARCH_NAMESPACE}}}OpenSearchDescription"
    url_el = os_root.find("os:Url", OS_NS)
    assert url_el is not None
    assert url_el.attrib["type"] == OPDS_ACQUISITION_LINK_TYPE
    assert url_el.attrib["template"] == "/feeds/bkf_demo/opds/search?q={searchTerms}"


def test_opds_catalog_routes_end_to_end():
    client = TestClient(main.app)
    headers = authenticated_headers()
    account = profiles.resolve_session(headers["x-bookward-session"])
    assert account is not None
    profile_id = account["profile_id"]

    seeded = _seed_opds_profile(
        profile_id,
        discover_books=[
            {
                "title": "Orbital Drift",
                "author": "Ada Vance",
                "dedupe_key": "orbital-drift::ada-vance",
                "genres": ["Science Fiction", "Space Opera"],
                "description": "Deep space exploration.",
                "url": "https://example.com/orbital-drift",
                "cover_url": "https://covers.openlibrary.org/b/id/12345-L.jpg",
                "page_count": 510,
            },
            {
                "title": "Quiet Harbor",
                "author": "M. Lin",
                "dedupe_key": "quiet-harbor::m-lin",
                "genres": ["Mystery"],
                "description": "A coastal mystery.",
                "url": "https://example.com/quiet-harbor",
                "cover_url": "javascript:alert(1)",
                "page_count": 240,
            },
        ],
        shortlist_books=[
            {
                "title": "The Glass Archive",
                "author": "N. Patel",
                "dedupe_key": "the-glass-archive::n-patel",
                "genres": ["Fantasy"],
                "tags": ["cozy"],
                "url": "https://example.com/glass-archive",
                "cover_url": "https://covers.example.com/glass.webp",
            },
        ],
        read_books=[
            {
                "title": "Winter Citadels",
                "author": "K. Osei",
                "rating": 5.0,
                "read_at": "2026-01-08",
                "tags": ["cozy", "favorites"],
                "review": "Atmospheric winter fantasy.",
            },
        ],
    )

    with profile_scope(profile_id):
        save_saved_filter_presets(
            [
                {
                    "id": "scifi-long",
                    "name": "Long Sci-Fi",
                    "view": "discover",
                    "filters": {"genre": "Science Fiction", "length": "long"},
                },
                {
                    "id": "semantic-vibes",
                    "name": "Semantic Vibes",
                    "view": "discover",
                    "filters": {"q": "dreamy space monastery", "search_mode": "semantic"},
                },
            ]
        )
        with transaction() as con:
            created_list = create_custom_list_in_connection(
                con, "Weekend TBR", "Books for a rainy weekend"
            )
            list_id = int(created_list["id"])
            add_custom_list_item_in_connection(
                con,
                list_id,
                candidate_id=seeded["candidate_ids"][2],
                note="Start with chapter one",
            )
            add_custom_list_item_in_connection(
                con,
                list_id,
                read_id=seeded["read_ids"][0],
                note="Reread favorite",
            )

    created_token = client.post(
        "/api/settings/feed-tokens",
        headers=headers,
        json={"name": "KOReader"},
    )
    assert created_token.status_code == 200, created_token.text
    feed_token = created_token.json()["token"]
    base = f"/feeds/{feed_token}/opds"

    # 1. Root OPDS navigation feed
    root_resp = client.get(base)
    assert root_resp.status_code == 200
    assert root_resp.headers["content-type"] == OPDS_NAVIGATION_MEDIA_TYPE
    assert root_resp.headers["cache-control"] == "private, no-store"
    assert root_resp.headers["referrer-policy"] == "no-referrer"
    root_etag = root_resp.headers["etag"]
    assert root_etag

    root_xml = ET.fromstring(root_resp.content)
    feed_links = {
        link.attrib["rel"]: link.attrib for link in root_xml.findall("atom:link", ATOM_NS)
    }
    assert feed_links["self"]["href"] == base
    assert feed_links["start"]["href"] == base
    assert feed_links["search"]["type"] == OPENSEARCH_LINK_TYPE
    assert feed_links["search"]["href"] == f"{base}/opensearch.xml"

    subsections = {
        entry.findtext("atom:title", namespaces=ATOM_NS): entry.find("atom:link", ATOM_NS).attrib["href"]
        for entry in root_xml.findall("atom:entry", ATOM_NS)
    }
    assert subsections == {
        "Discover": f"{base}/discover",
        "Shortlist": f"{base}/shortlist",
        "Reading History": f"{base}/history",
        "Saved Views": f"{base}/views",
        "Custom Lists": f"{base}/lists",
        "Tags": f"{base}/tags",
    }

    # ETag 304 and HEAD on root
    not_mod = client.get(base, headers={"If-None-Match": root_etag})
    assert not_mod.status_code == 304
    assert not_mod.content == b""
    assert not_mod.headers["etag"] == root_etag

    head_root = client.head(base)
    assert head_root.status_code == 200
    assert head_root.content == b""
    assert head_root.headers["content-type"] == OPDS_NAVIGATION_MEDIA_TYPE
    assert head_root.headers["etag"] == root_etag

    # 2. Discover acquisition feed
    discover_resp = client.get(f"{base}/discover")
    assert discover_resp.status_code == 200
    assert discover_resp.headers["content-type"] == OPDS_ACQUISITION_MEDIA_TYPE
    discover_xml = ET.fromstring(discover_resp.content)
    discover_titles = [
        entry.findtext("atom:title", namespaces=ATOM_NS)
        for entry in discover_xml.findall("atom:entry", ATOM_NS)
    ]
    assert set(discover_titles) == {"Orbital Drift", "Quiet Harbor"}
    orbital_entry = next(
        e
        for e in discover_xml.findall("atom:entry", ATOM_NS)
        if e.findtext("atom:title", namespaces=ATOM_NS) == "Orbital Drift"
    )
    orbital_rels = {
        link.attrib["rel"]: link.attrib for link in orbital_entry.findall("atom:link", ATOM_NS)
    }
    assert orbital_rels[OPDS_IMAGE_REL]["href"] == "https://covers.openlibrary.org/b/id/12345-L.jpg"
    assert (
        orbital_rels[OPDS_THUMBNAIL_REL]["href"]
        == "https://covers.openlibrary.org/b/id/12345-L.jpg"
    )
    assert orbital_rels["alternate"]["href"] == "https://example.com/orbital-drift"

    harbor_entry = next(
        e
        for e in discover_xml.findall("atom:entry", ATOM_NS)
        if e.findtext("atom:title", namespaces=ATOM_NS) == "Quiet Harbor"
    )
    harbor_rels = {link.attrib["rel"] for link in harbor_entry.findall("atom:link", ATOM_NS)}
    assert OPDS_IMAGE_REL not in harbor_rels

    # Verify zero recommendation impressions were tracked
    with profile_scope(profile_id):
        with transaction() as con:
            imp_count = con.execute("SELECT COUNT(*) FROM recommendation_impressions").fetchone()[0]
    assert imp_count == 0

    # 3. Shortlist acquisition feed
    shortlist_resp = client.get(f"{base}/shortlist")
    assert shortlist_resp.status_code == 200
    assert shortlist_resp.headers["content-type"] == OPDS_ACQUISITION_MEDIA_TYPE
    shortlist_xml = ET.fromstring(shortlist_resp.content)
    shortlist_titles = [
        entry.findtext("atom:title", namespaces=ATOM_NS)
        for entry in shortlist_xml.findall("atom:entry", ATOM_NS)
    ]
    assert shortlist_titles == ["The Glass Archive"]

    # 4. Reading History acquisition feed
    history_resp = client.get(f"{base}/history")
    assert history_resp.status_code == 200
    assert history_resp.headers["content-type"] == OPDS_ACQUISITION_MEDIA_TYPE
    history_xml = ET.fromstring(history_resp.content)
    history_entries = history_xml.findall("atom:entry", ATOM_NS)
    assert len(history_entries) == 1
    assert history_entries[0].findtext("atom:title", namespaces=ATOM_NS) == "Winter Citadels"
    assert (history_entries[0].findtext("atom:id", namespaces=ATOM_NS) or "").startswith(
        "urn:bookward:read:"
    )

    # 5. Saved Views index and detail (semantic excluded and rejected)
    views_resp = client.get(f"{base}/views")
    assert views_resp.status_code == 200
    assert views_resp.headers["content-type"] == OPDS_NAVIGATION_MEDIA_TYPE
    views_xml = ET.fromstring(views_resp.content)
    view_titles = [
        entry.findtext("atom:title", namespaces=ATOM_NS)
        for entry in views_xml.findall("atom:entry", ATOM_NS)
    ]
    assert view_titles == ["Long Sci-Fi"]

    view_detail = client.get(f"{base}/views/scifi-long")
    assert view_detail.status_code == 200
    assert view_detail.headers["content-type"] == OPDS_ACQUISITION_MEDIA_TYPE
    view_detail_xml = ET.fromstring(view_detail.content)
    assert [
        entry.findtext("atom:title", namespaces=ATOM_NS)
        for entry in view_detail_xml.findall("atom:entry", ATOM_NS)
    ] == ["Orbital Drift"]

    assert client.get(f"{base}/views/semantic-vibes").status_code == 400
    assert client.get(f"{base}/views/nonexistent").status_code == 404

    # 6. Custom Lists index and detail
    lists_resp = client.get(f"{base}/lists")
    assert lists_resp.status_code == 200
    assert lists_resp.headers["content-type"] == OPDS_NAVIGATION_MEDIA_TYPE
    lists_xml = ET.fromstring(lists_resp.content)
    assert [
        entry.findtext("atom:title", namespaces=ATOM_NS)
        for entry in lists_xml.findall("atom:entry", ATOM_NS)
    ] == ["Weekend TBR"]

    list_detail = client.get(f"{base}/lists/{list_id}")
    assert list_detail.status_code == 200
    assert list_detail.headers["content-type"] == OPDS_ACQUISITION_MEDIA_TYPE
    list_detail_xml = ET.fromstring(list_detail.content)
    list_titles = [
        entry.findtext("atom:title", namespaces=ATOM_NS)
        for entry in list_detail_xml.findall("atom:entry", ATOM_NS)
    ]
    assert list_titles == ["The Glass Archive", "Winter Citadels"]
    assert client.get(f"{base}/lists/99999").status_code == 404

    # 7. Tags index and detail
    tags_resp = client.get(f"{base}/tags")
    assert tags_resp.status_code == 200
    assert tags_resp.headers["content-type"] == OPDS_NAVIGATION_MEDIA_TYPE
    tags_xml = ET.fromstring(tags_resp.content)
    tag_titles = {
        entry.findtext("atom:title", namespaces=ATOM_NS)
        for entry in tags_xml.findall("atom:entry", ATOM_NS)
    }
    assert {"cozy", "favorites"}.issubset(tag_titles)

    tag_detail = client.get(f"{base}/tags/cozy")
    assert tag_detail.status_code == 200
    assert tag_detail.headers["content-type"] == OPDS_ACQUISITION_MEDIA_TYPE
    tag_detail_xml = ET.fromstring(tag_detail.content)
    assert [
        entry.findtext("atom:title", namespaces=ATOM_NS)
        for entry in tag_detail_xml.findall("atom:entry", ATOM_NS)
    ] == ["The Glass Archive", "Winter Citadels"]

    # 8. OpenSearch description and Search endpoint
    os_resp = client.get(f"{base}/opensearch.xml")
    assert os_resp.status_code == 200
    assert os_resp.headers["content-type"] == OPENSEARCH_MEDIA_TYPE
    assert os_resp.headers["cache-control"] == "private, no-store"
    assert os_resp.headers["referrer-policy"] == "no-referrer"
    os_etag = os_resp.headers["etag"]
    assert client.get(f"{base}/opensearch.xml", headers={"If-None-Match": os_etag}).status_code == 304
    assert client.head(f"{base}/opensearch.xml").status_code == 200

    os_xml = ET.fromstring(os_resp.content)
    url_el = os_xml.find("os:Url", OS_NS)
    assert url_el is not None
    assert url_el.attrib["template"] == f"{base}/search?q={{searchTerms}}"

    search_discover = client.get(f"{base}/search", params={"q": "Orbital"})
    assert search_discover.status_code == 200
    assert search_discover.headers["content-type"] == OPDS_ACQUISITION_MEDIA_TYPE
    search_discover_xml = ET.fromstring(search_discover.content)
    assert [
        entry.findtext("atom:title", namespaces=ATOM_NS)
        for entry in search_discover_xml.findall("atom:entry", ATOM_NS)
    ] == ["Orbital Drift"]
    search_etag = search_discover.headers["etag"]
    assert (
        client.get(
            f"{base}/search", params={"q": "Orbital"}, headers={"If-None-Match": search_etag}
        ).status_code
        == 304
    )

    search_read = client.get(f"{base}/search", params={"q": "Winter"})
    assert search_read.status_code == 200
    search_read_xml = ET.fromstring(search_read.content)
    assert [
        entry.findtext("atom:title", namespaces=ATOM_NS)
        for entry in search_read_xml.findall("atom:entry", ATOM_NS)
    ] == ["Winter Citadels"]

    search_empty = client.get(f"{base}/search")
    assert search_empty.status_code == 200
    assert ET.fromstring(search_empty.content).findall("atom:entry", ATOM_NS) == []


def test_opds_auth_revocation_expiration_methods_and_profile_isolation():
    client = TestClient(main.app)
    account_a, headers_a = _create_user_and_headers("opds_reader_a")
    account_b, headers_b = _create_user_and_headers("opds_reader_b")

    _seed_opds_profile(
        account_a["profile_id"],
        discover_books=[
            {
                "title": "Alpha Only Book",
                "author": "Author A",
                "dedupe_key": "alpha-only::author-a",
            }
        ],
    )
    _seed_opds_profile(
        account_b["profile_id"],
        discover_books=[
            {
                "title": "Beta Only Book",
                "author": "Author B",
                "dedupe_key": "beta-only::author-b",
            }
        ],
    )

    tok_a = client.post(
        "/api/settings/feed-tokens", headers=headers_a, json={"name": "Device A"}
    ).json()
    tok_b = client.post(
        "/api/settings/feed-tokens", headers=headers_b, json={"name": "Device B"}
    ).json()

    # Profile isolation
    resp_b = client.get(f"/feeds/{tok_b['token']}/opds/discover")
    assert resp_b.status_code == 200
    titles_b = [
        e.findtext("atom:title", namespaces=ATOM_NS)
        for e in ET.fromstring(resp_b.content).findall("atom:entry", ATOM_NS)
    ]
    assert titles_b == ["Beta Only Book"]

    # Non-GET/HEAD methods rejected with 405
    for method in ("post", "put", "delete", "patch"):
        res = getattr(client, method)(f"/feeds/{tok_a['token']}/opds")
        assert res.status_code == 405
        assert res.headers["allow"] == "GET, HEAD"

    # Invalid token rejected with 401
    assert client.get("/feeds/not-a-valid-token/opds").status_code == 401
    assert client.get("/feeds/bkf_nonexistenttoken1234567890/opds/opensearch.xml").status_code == 401

    # Revoking token immediately blocks OPDS access
    revoke = client.post(f"/api/settings/feed-tokens/{tok_a['id']}/revoke", headers=headers_a)
    assert revoke.status_code == 200
    for path in (
        f"/feeds/{tok_a['token']}/opds",
        f"/feeds/{tok_a['token']}/opds/discover",
        f"/feeds/{tok_a['token']}/opds/opensearch.xml",
        f"/feeds/{tok_a['token']}/opds/search?q=Alpha",
    ):
        assert client.get(path).status_code == 401

    # Expired token rejected with 401
    expired = profiles.create_profile_feed_token(
        account_a["profile_id"],
        "Expired Device",
        expiration="7d",
        now=datetime.now(UTC) - timedelta(days=10),
    )
    assert client.get(f"/feeds/{expired['token']}/opds").status_code == 401


def test_opds_saved_view_shortlist_post_sort_applies_after_tag_filter_and_before_limit():
    client = TestClient(main.app)
    headers = authenticated_headers()
    account = profiles.resolve_session(headers["x-bookward-session"])
    assert account is not None
    profile_id = account["profile_id"]

    with profile_scope(profile_id):
        initialize(seed_demo=False)
        with transaction() as con:
            con.execute("DELETE FROM book_awards")
            con.execute("DELETE FROM feedback")
            con.execute("DELETE FROM candidates")
            con.execute("DELETE FROM candidate_quality")
            con.execute("DELETE FROM reads")
            con.execute("DELETE FROM sources")
            cur = con.execute(
                "INSERT INTO sources(name, url, enabled) VALUES(?, ?, 1)",
                ("OPDS Shortlist Sort Source", "https://example.com/opds-shortlist-sorts.xml"),
            )
            source_id = int(cur.lastrowid)

            # Seed 4 matching shortlisted books where score order (Zephyr 96, Harbor 88, Amber 82, Drift 75)
            # intentionally disagrees with shortest, title, custom, and newest_saved order.
            books = [
                {
                    "title": "Zephyr",
                    "author": "Clara Moss",
                    "key": "zephyr::clara-moss",
                    "score": 96.0,
                    "release_date": "2024-03-10",
                    "date_kind": "day",
                    "page_count": 480,
                    "shortlist_position": 3,
                    "tags": ["cozy"],
                    "saved_at": "2026-01-15T10:00:00Z",
                    "created_at": "2026-01-01T00:00:00Z",
                },
                {
                    "title": "Harbor",
                    "author": "Bram Lee",
                    "key": "harbor::bram-lee",
                    "score": 88.0,
                    "release_date": "2025-06-01",
                    "date_kind": "day",
                    "page_count": 320,
                    "shortlist_position": 2,
                    "tags": ["club"],
                    "saved_at": "2026-01-25T10:00:00Z",
                    "created_at": "2026-01-01T00:00:00Z",
                },
                {
                    "title": "Amber",
                    "author": "Bram Lee",
                    "key": "amber::bram-lee",
                    "score": 82.0,
                    "release_date": "2026-08-20",
                    "date_kind": "day",
                    "page_count": 210,
                    "shortlist_position": 1,
                    "tags": ["cozy"],
                    "saved_at": "2026-01-05T10:00:00Z",
                    "created_at": "2026-01-01T00:00:00Z",
                },
                {
                    "title": "Drift",
                    "author": "Ada Vance",
                    "key": "drift::ada-vance",
                    "score": 75.0,
                    "release_date": None,
                    "date_kind": "",
                    "page_count": None,
                    "shortlist_position": None,
                    "tags": ["cozy"],
                    "saved_at": None,
                    "created_at": "",
                },
            ]

            for book in books:
                cur = con.execute(
                    """
                    INSERT INTO candidates(
                        source_id, title, author, normalized_key, score, genres,
                        release_date, date_kind, page_count, description,
                        source_url, status, explanation, tags, shortlist_position, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'saved', ?, ?, ?, ?)
                    """,
                    (
                        source_id,
                        book["title"],
                        book["author"],
                        book["key"],
                        book["score"],
                        json.dumps(["Fiction"]),
                        book["release_date"],
                        book["date_kind"],
                        book["page_count"],
                        "OPDS shortlist post-sort test book.",
                        f"https://example.com/{book['title'].lower()}",
                        json.dumps(["Saved to Shortlist"]),
                        json.dumps(book["tags"]),
                        book["shortlist_position"],
                        book["created_at"],
                    ),
                )
                candidate_id = int(cur.lastrowid)
                con.execute(
                    "INSERT OR REPLACE INTO candidate_quality(candidate_id, quality_status) VALUES(?, 'accepted')",
                    (candidate_id,),
                )
                if book["saved_at"] is not None:
                    con.execute(
                        "INSERT INTO feedback(candidate_id, action, created_at) VALUES(?, 'save', ?)",
                        (candidate_id, book["saved_at"]),
                    )

        save_saved_filter_presets(
            [
                {
                    "id": "shortlist-shortest",
                    "name": "Shortest Shortlist",
                    "view": "saved",
                    "filters": {"sort": "shortest"},
                },
                {
                    "id": "shortlist-title",
                    "name": "Shortlist By Title",
                    "view": "saved",
                    "filters": {"sort": "title"},
                },
                {
                    "id": "shortlist-custom",
                    "name": "Custom Shortlist Order",
                    "view": "saved",
                    "filters": {"sort": "custom"},
                },
                {
                    "id": "shortlist-newest-saved",
                    "name": "Newest Saved",
                    "view": "saved",
                    "filters": {"sort": "newest_saved"},
                },
                {
                    "id": "cozy-shortest",
                    "name": "Cozy Shortest",
                    "view": "saved",
                    "filters": {"tag": "cozy", "sort": "shortest"},
                },
                {
                    "id": "cozy-title",
                    "name": "Cozy By Title",
                    "view": "saved",
                    "filters": {"tag": "cozy", "sort": "title"},
                },
            ]
        )

    feed_token = client.post(
        "/api/settings/feed-tokens",
        headers=headers,
        json={"name": "OPDS Sort Reader"},
    ).json()["token"]

    def _entry_titles(preset_id: str, *, limit: int | None = None) -> list[str]:
        url = f"/feeds/{feed_token}/opds/views/{preset_id}"
        if limit is not None:
            url = f"{url}?limit={limit}"
        resp = client.get(url)
        assert resp.status_code == 200, f"{preset_id} failed: {resp.status_code} {resp.text}"
        assert resp.headers["content-type"] == OPDS_ACQUISITION_MEDIA_TYPE
        root = ET.fromstring(resp.content)
        return [
            entry.findtext("atom:title", namespaces=ATOM_NS) or ""
            for entry in root.findall("atom:entry", ATOM_NS)
        ]

    # Full post-sorted order (4 matching books)
    assert _entry_titles("shortlist-shortest") == ["Amber", "Harbor", "Zephyr", "Drift"]
    assert _entry_titles("shortlist-title") == ["Amber", "Drift", "Harbor", "Zephyr"]
    assert _entry_titles("shortlist-custom") == ["Amber", "Harbor", "Zephyr", "Drift"]
    assert _entry_titles("shortlist-newest-saved") == ["Harbor", "Zephyr", "Amber", "Drift"]

    # More matching books than limit: post-sort MUST run before slicing to limit
    # (otherwise score order would have returned Zephyr/Harbor or unbounded 4 items).
    assert _entry_titles("shortlist-shortest", limit=2) == ["Amber", "Harbor"]
    assert _entry_titles("shortlist-title", limit=2) == ["Amber", "Drift"]
    assert _entry_titles("shortlist-custom", limit=2) == ["Amber", "Harbor"]
    assert _entry_titles("shortlist-newest-saved", limit=2) == ["Harbor", "Zephyr"]

    # Tag filtering + post-sorting + limit slicing (3 cozy books -> top 2 after sort)
    assert _entry_titles("cozy-shortest") == ["Amber", "Zephyr", "Drift"]
    assert _entry_titles("cozy-shortest", limit=2) == ["Amber", "Zephyr"]
    assert _entry_titles("cozy-title", limit=2) == ["Amber", "Drift"]


def test_opds_live_and_direct_summaries_consume_series_label_and_explanation_with_fallbacks():
    client = TestClient(main.app)
    headers = authenticated_headers()
    account = profiles.resolve_session(headers["x-bookward-session"])
    assert account is not None
    profile_id = account["profile_id"]

    _seed_opds_profile(
        profile_id,
        discover_books=[
            {
                "title": "The Nebula Gate (Starfall, #2)",
                "author": "A. Vance",
                "dedupe_key": "nebula-gate::a-vance",
                "genres": ["Science Fiction", "Space Opera"],
                "page_count": 480,
                "description": "Second volume of the Starfall sequence.",
                "reasons": [
                    "Matches your Space Opera taste",
                    "From an author\x00 you enjoyed\x07",
                    "matches your space opera taste",
                ],
            },
            {
                "title": "Quiet Harbor",
                "author": "M. Lin",
                "dedupe_key": "quiet-harbor::m-lin",
                "genres": ["Mystery"],
                "page_count": 260,
                "description": "Standalone coastal mystery.",
                "reasons": [],
            },
        ],
        shortlist_books=[
            {
                "title": "The Glass Archive (Archive Cycle, Book 1)",
                "author": "N. Patel",
                "dedupe_key": "glass-archive::n-patel",
                "genres": ["Fantasy"],
                "tags": ["cozy"],
                "description": "First book in the Archive Cycle.",
                "reasons": [
                    "Saved from your autumn TBR",
                    "Strong fantasy worldbuilding",
                ],
            },
        ],
    )

    with profile_scope(profile_id):
        save_saved_filter_presets(
            [
                {
                    "id": "discover-space-opera",
                    "name": "Space Opera",
                    "view": "discover",
                    "filters": {"genre": "Space Opera"},
                },
                {
                    "id": "shortlist-cozy",
                    "name": "Cozy Shortlist",
                    "view": "saved",
                    "filters": {"tag": "cozy"},
                },
            ]
        )

    feed_token = client.post(
        "/api/settings/feed-tokens",
        headers=headers,
        json={"name": "OPDS Summary Reader"},
    ).json()["token"]
    base = f"/feeds/{feed_token}/opds"

    def _entry_summaries(path: str) -> dict[str, str]:
        resp = client.get(path)
        assert resp.status_code == 200, resp.text
        assert resp.headers["content-type"] == OPDS_ACQUISITION_MEDIA_TYPE
        assert "\x00" not in resp.text
        assert "\x07" not in resp.text
        root = ET.fromstring(resp.content)
        return {
            (entry.findtext("atom:title", namespaces=ATOM_NS) or ""): (
                entry.findtext("atom:summary", namespaces=ATOM_NS) or ""
            )
            for entry in root.findall("atom:entry", ATOM_NS)
        }

    discover_summaries = _entry_summaries(f"{base}/discover")
    nebula_summary = discover_summaries["The Nebula Gate (Starfall, #2)"]
    assert "Series: Starfall #2" in nebula_summary
    assert "Series: Starfall #2 #2" not in nebula_summary
    assert (
        "Why it matched: Matches your Space Opera taste; From an author you enjoyed"
        in nebula_summary
    )
    assert nebula_summary.count("Space Opera taste") == 1

    quiet_summary = discover_summaries["Quiet Harbor"]
    assert "Series:" not in quiet_summary
    assert "Why it matched:" not in quiet_summary

    shortlist_summaries = _entry_summaries(f"{base}/shortlist")
    glass_summary = shortlist_summaries["The Glass Archive (Archive Cycle, Book 1)"]
    assert "Series: Archive Cycle #1" in glass_summary
    assert (
        "Why it matched: Saved from your autumn TBR; Strong fantasy worldbuilding"
        in glass_summary
    )

    view_summaries = _entry_summaries(f"{base}/views/discover-space-opera")
    assert list(view_summaries.keys()) == ["The Nebula Gate (Starfall, #2)"]
    assert "Series: Starfall #2" in view_summaries["The Nebula Gate (Starfall, #2)"]
    assert (
        "Why it matched: Matches your Space Opera taste; From an author you enjoyed"
        in view_summaries["The Nebula Gate (Starfall, #2)"]
    )

    # Direct serializer checks for live fields + legacy fallbacks
    direct_xml = serialize_opds_acquisition_feed(
        feed_id="urn:bookward:opds:test:summary-variants",
        title="Bookward — Summary Variants",
        subtitle="Direct OPDS summary serialization tests.",
        items=[
            {
                "id": 1,
                "title": "Live Series Label",
                "author": "A. Author",
                "series_label": "Starfall\x00 #2",
                "series_name": "Starfall",
                "series_volume": "2",
                "explanation": [
                    "Reason one\x07",
                    "reason one",
                    "Reason two",
                    "Reason three",
                    "Reason four",
                    "Reason five",
                ],
                "reasons": ["Legacy reason ignored"],
            },
            {
                "id": 2,
                "title": "Volume Only Label",
                "author": "B. Author",
                "series_label": "Vol. 2",
                "series_name": None,
                "series_volume": "2",
                "explanation": [],
            },
            {
                "id": 3,
                "title": "Live Name And Volume Fallback",
                "author": "C. Author",
                "series_label": "  \x00 ",
                "series_name": "Wayfarers",
                "series_volume": 3,
                "explanation": [],
                "reasons": ["Legacy fallback reason"],
            },
            {
                "id": 4,
                "title": "Legacy Series Keys",
                "author": "D. Author",
                "series": "Culture",
                "series_position": "4",
                "reasons": ["Classic space opera", "Recommended by club"],
            },
        ],
    )
    assert "\x00" not in direct_xml.decode("utf-8")
    assert "\x07" not in direct_xml.decode("utf-8")
    direct_root = ET.fromstring(direct_xml)
    direct_summaries = {
        (entry.findtext("atom:title", namespaces=ATOM_NS) or ""): (
            entry.findtext("atom:summary", namespaces=ATOM_NS) or ""
        )
        for entry in direct_root.findall("atom:entry", ATOM_NS)
    }

    assert "Series: Starfall #2" in direct_summaries["Live Series Label"]
    assert "Series: Starfall #2 #2" not in direct_summaries["Live Series Label"]
    assert (
        "Why it matched: Reason one; Reason two; Reason three; Reason four"
        in direct_summaries["Live Series Label"]
    )
    assert "Reason five" not in direct_summaries["Live Series Label"]
    assert "Legacy reason ignored" not in direct_summaries["Live Series Label"]

    assert "Series: Vol. 2" in direct_summaries["Volume Only Label"]
    assert "Why it matched:" not in direct_summaries["Volume Only Label"]

    assert "Series: Wayfarers #3" in direct_summaries["Live Name And Volume Fallback"]
    assert (
        "Why it matched: Legacy fallback reason"
        in direct_summaries["Live Name And Volume Fallback"]
    )

    assert "Series: Culture #4" in direct_summaries["Legacy Series Keys"]
    assert (
        "Why it matched: Classic space opera; Recommended by club"
        in direct_summaries["Legacy Series Keys"]
    )


def test_opds_saved_views_index_omits_history_and_keeps_discover_and_shortlist_reachable():
    client = TestClient(main.app)
    account, headers = _create_user_and_headers("opds_views_filter")
    profile_id = account["profile_id"]

    _seed_opds_profile(
        profile_id,
        discover_books=[
            {
                "title": "Orbital Drift",
                "author": "Elena Vance",
                "dedupe_key": "orbital-drift::elena-vance",
                "score": 91.0,
                "genres": ["Science Fiction"],
                "page_count": 510,
            },
            {
                "title": "Quiet Harbor",
                "author": "Tomas Reed",
                "dedupe_key": "quiet-harbor::tomas-reed",
                "score": 72.0,
                "genres": ["Mystery"],
                "page_count": 210,
            },
        ],
        shortlist_books=[
            {
                "title": "The Glass Archive",
                "author": "Maren Sol",
                "dedupe_key": "the-glass-archive::maren-sol",
                "score": 86.0,
                "genres": ["Fantasy"],
                "page_count": 380,
                "tags": ["cozy"],
            }
        ],
        read_books=[
            {
                "title": "Winter Citadels",
                "author": "Nora Klein",
                "rating": 5,
                "read_at": "2025-11-15",
            }
        ],
    )

    with profile_scope(profile_id):
        save_saved_filter_presets(
            [
                {
                    "id": "discover-scifi",
                    "name": "Long Sci-Fi",
                    "view": "discover",
                    "filters": {"genre": "Science Fiction", "length": "long"},
                },
                {
                    "id": "shortlist-cozy",
                    "name": "Cozy Shortlist",
                    "view": "saved",
                    "filters": {"tag": "cozy"},
                },
                {
                    "id": "history-five-star",
                    "name": "Five-Star Reads",
                    "view": "history",
                    "filters": {"rating": "5"},
                },
                {
                    "id": "discover-semantic",
                    "name": "Semantic Vibes",
                    "view": "discover",
                    "filters": {"q": "dreamlike cities", "search_mode": "semantic"},
                },
            ]
        )

    feed_token = client.post(
        "/api/settings/feed-tokens",
        headers=headers,
        json={"name": "OPDS Views Reader"},
    ).json()["token"]
    base = f"/feeds/{feed_token}/opds"

    views_resp = client.get(f"{base}/views")
    assert views_resp.status_code == 200, views_resp.text
    assert views_resp.headers["content-type"] == OPDS_NAVIGATION_MEDIA_TYPE
    views_xml = ET.fromstring(views_resp.content)
    entries = views_xml.findall("atom:entry", ATOM_NS)

    titles = [entry.findtext("atom:title", namespaces=ATOM_NS) for entry in entries]
    assert titles == ["Long Sci-Fi", "Cozy Shortlist"]

    summaries = {
        (entry.findtext("atom:title", namespaces=ATOM_NS) or ""): (
            entry.findtext("atom:content", namespaces=ATOM_NS) or ""
        )
        for entry in entries
    }
    assert summaries["Long Sci-Fi"] == "Saved Discover view from Bookward."
    assert summaries["Cozy Shortlist"] == "Saved Shortlist view from Bookward."

    hrefs = {
        (entry.findtext("atom:title", namespaces=ATOM_NS) or ""): (
            entry.find("atom:link", ATOM_NS).attrib["href"]
            if entry.find("atom:link", ATOM_NS) is not None
            else ""
        )
        for entry in entries
    }
    assert hrefs["Long Sci-Fi"] == f"{base}/views/discover-scifi"
    assert hrefs["Cozy Shortlist"] == f"{base}/views/shortlist-cozy"

    # Both advertised Discover and Shortlist saved views remain reachable
    discover_view_resp = client.get(hrefs["Long Sci-Fi"])
    assert discover_view_resp.status_code == 200, discover_view_resp.text
    assert discover_view_resp.headers["content-type"] == OPDS_ACQUISITION_MEDIA_TYPE
    discover_titles = [
        entry.findtext("atom:title", namespaces=ATOM_NS)
        for entry in ET.fromstring(discover_view_resp.content).findall("atom:entry", ATOM_NS)
    ]
    assert discover_titles == ["Orbital Drift"]

    shortlist_view_resp = client.get(hrefs["Cozy Shortlist"])
    assert shortlist_view_resp.status_code == 200, shortlist_view_resp.text
    assert shortlist_view_resp.headers["content-type"] == OPDS_ACQUISITION_MEDIA_TYPE
    shortlist_titles = [
        entry.findtext("atom:title", namespaces=ATOM_NS)
        for entry in ET.fromstring(shortlist_view_resp.content).findall("atom:entry", ATOM_NS)
    ]
    assert shortlist_titles == ["The Glass Archive"]

    # History and semantic presets are omitted from the index and rejected if requested directly
    history_view_resp = client.get(f"{base}/views/history-five-star")
    assert history_view_resp.status_code == 400
    assert "discover and shortlist" in history_view_resp.json()["detail"].lower()
    assert client.get(f"{base}/views/discover-semantic").status_code == 400

def test_opds_saved_view_multi_tag_exclusion_does_not_displace_match_at_limit_one():
    client = TestClient(main.app)
    headers = authenticated_headers()
    account = profiles.resolve_session(headers["x-bookward-session"])
    assert account is not None
    profile_id = account["profile_id"]

    with profile_scope(profile_id):
        initialize(seed_demo=False)
        with transaction() as con:
            con.execute("DELETE FROM book_awards")
            con.execute("DELETE FROM feedback")
            con.execute("DELETE FROM candidates")
            con.execute("DELETE FROM candidate_quality")
            con.execute("DELETE FROM reads")
            con.execute("DELETE FROM sources")
            cur = con.execute(
                "INSERT INTO sources(name, url, enabled) VALUES(?, ?, 1)",
                ("OPDS Multi-Tag Source", "https://example.com/opds-multi-tag.xml"),
            )
            source_id = int(cur.lastrowid)

            books = [
                {
                    "title": "Excluded Top Ranked",
                    "author": "A. First",
                    "key": "excluded-top-ranked::a-first",
                    "score": 99.0,
                    "page_count": 100,
                    "shortlist_position": 1,
                    "tags": ["France", "cozy", "DNF"],
                },
                {
                    "title": "Missing Second Tag",
                    "author": "B. Second",
                    "key": "missing-second-tag::b-second",
                    "score": 95.0,
                    "page_count": 120,
                    "shortlist_position": 4,
                    "tags": ["france"],
                },
                {
                    "title": "Matching Longer",
                    "author": "C. Third",
                    "key": "matching-longer::c-third",
                    "score": 84.0,
                    "page_count": 420,
                    "shortlist_position": 3,
                    "tags": ["france", "cozy"],
                },
                {
                    "title": "Matching Shorter",
                    "author": "D. Fourth",
                    "key": "matching-shorter::d-fourth",
                    "score": 72.0,
                    "page_count": 190,
                    "shortlist_position": 2,
                    "tags": ["COZY", "france"],
                },
            ]

            for book in books:
                cur = con.execute(
                    """
                    INSERT INTO candidates(
                        source_id, title, author, normalized_key, score, genres,
                        release_date, date_kind, page_count, description,
                        source_url, status, explanation, tags, shortlist_position, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, '2025-05-01', 'day', ?, ?, ?, 'saved', ?, ?, ?, '2026-01-01T00:00:00Z')
                    """,
                    (
                        source_id,
                        book["title"],
                        book["author"],
                        book["key"],
                        book["score"],
                        json.dumps(["Fiction"]),
                        book["page_count"],
                        "OPDS multi-tag exclusion test book.",
                        f"https://example.com/{book['key'].split('::')[0]}",
                        json.dumps(["Saved to Shortlist"]),
                        json.dumps(book["tags"]),
                        book["shortlist_position"],
                    ),
                )
                candidate_id = int(cur.lastrowid)
                con.execute(
                    "INSERT OR REPLACE INTO candidate_quality(candidate_id, quality_status) VALUES(?, 'accepted')",
                    (candidate_id,),
                )

        save_saved_filter_presets(
            [
                {
                    "id": "opds-exclude-only-score",
                    "name": "Exclude DNF By Score",
                    "view": "saved",
                    "filters": {
                        "tags": [],
                        "exclude_tags": ["dnf"],
                        "sort": "score",
                    },
                },
                {
                    "id": "opds-multi-tag-exclude-score",
                    "name": "France Cozy Not DNF By Score",
                    "view": "saved",
                    "filters": {
                        "tags": ["france", "cozy"],
                        "exclude_tags": ["dnf"],
                        "sort": "score",
                    },
                },
                {
                    "id": "opds-multi-tag-exclude-shortest",
                    "name": "France Cozy Not DNF Shortest",
                    "view": "saved",
                    "filters": {
                        "tags": ["france", "cozy"],
                        "exclude_tags": ["dnf"],
                        "sort": "shortest",
                    },
                },
            ]
        )

    feed_token = client.post(
        "/api/settings/feed-tokens",
        headers=headers,
        json={"name": "OPDS Multi-Tag Reader"},
    ).json()["token"]

    def _entry_titles(preset_id: str, *, limit: int | None = None) -> list[str]:
        url = f"/feeds/{feed_token}/opds/views/{preset_id}"
        if limit is not None:
            url = f"{url}?limit={limit}"
        resp = client.get(url)
        assert resp.status_code == 200, f"{preset_id} failed: {resp.status_code} {resp.text}"
        assert resp.headers["content-type"] == OPDS_ACQUISITION_MEDIA_TYPE
        root = ET.fromstring(resp.content)
        return [
            entry.findtext("atom:title", namespaces=ATOM_NS) or ""
            for entry in root.findall("atom:entry", ATOM_NS)
        ]

    # Excluded #1 high-ranked book must not displace matching books at limit=1.
    assert _entry_titles("opds-exclude-only-score", limit=1) == ["Missing Second Tag"]
    assert _entry_titles("opds-multi-tag-exclude-score", limit=1) == ["Matching Longer"]
    assert _entry_titles("opds-multi-tag-exclude-shortest") == [
        "Matching Shorter",
        "Matching Longer",
    ]
    assert _entry_titles("opds-multi-tag-exclude-shortest", limit=1) == [
        "Matching Shorter"
    ]

