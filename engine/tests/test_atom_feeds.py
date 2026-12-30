"""Tests for revocable Atom 1.0 feeds and feed token management."""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, UTC

from fastapi.testclient import TestClient

from afterword_engine import main, profiles
from afterword_engine.atom_feed import (
    ATOM_NAMESPACE,
    saved_view_query_kwargs,
    serialize_atom_feed,
    shortlist_post_sort_for_preset,
    sort_shortlist_feed_items,
)
from afterword_engine.database import (
    VALID_FILTER_PRESET_SHORTLIST_SORTS,
    initialize,
    profile_scope,
    save_saved_filter_presets,
    transaction,
    validate_saved_filter_preset,
)
from auth_helpers import authenticated_headers

ATOM_NS = {"atom": ATOM_NAMESPACE}


def _seed_profile_books(
    profile_id: str,
    *,
    discover_books: list[dict] | None = None,
    shortlist_books: list[dict] | None = None,
) -> None:
    with profile_scope(profile_id):
        initialize(seed_demo=False)
        with transaction() as con:
            con.execute("DELETE FROM book_awards")
            con.execute("DELETE FROM candidates")
            con.execute("DELETE FROM candidate_quality")
            con.execute("DELETE FROM reads")
            con.execute("DELETE FROM sources")
            cur = con.execute(
                "INSERT INTO sources(name, url, enabled) VALUES(?, ?, 1)",
                ("Bookward Test Source", "https://example.com/books.xml"),
            )
            source_id = int(cur.lastrowid)

            for book in discover_books or []:
                cur = con.execute(
                    """
                    INSERT INTO candidates(
                        source_id, title, author, normalized_key, score, genres,
                        release_date, date_kind, page_count, description,
                        source_url, status, explanation, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'recommended', ?, ?)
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
                        json.dumps(book.get("reasons", ["Matches your taste"])),
                        book.get("created_at", "2026-01-10T12:00:00Z"),
                    ),
                )
                candidate_id = int(cur.lastrowid)
                con.execute(
                    "INSERT OR REPLACE INTO candidate_quality(candidate_id, quality_status) VALUES(?, 'accepted')",
                    (candidate_id,),
                )
                for award in book.get("awards") or []:
                    con.execute(
                        """
                        INSERT INTO book_awards(
                            candidate_id, read_id, award_name, award_year, honor_level, category
                        ) VALUES (?, NULL, ?, ?, ?, ?)
                        """,
                        (
                            candidate_id,
                            award["award_name"],
                            award.get("award_year", 2025),
                            award["honor_level"],
                            award.get("category", "Best Novel"),
                        ),
                    )

            for book in shortlist_books or []:
                cur = con.execute(
                    """
                    INSERT INTO candidates(
                        source_id, title, author, normalized_key, score, genres,
                        release_date, date_kind, page_count, description,
                        source_url, status, explanation, tags, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'saved', ?, ?, ?)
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
                        json.dumps(book.get("reasons", ["Saved to Shortlist"])),
                        json.dumps(book.get("tags", [])),
                        book.get("created_at", "2026-01-10T12:00:00Z"),
                    ),
                )
                candidate_id = int(cur.lastrowid)
                con.execute(
                    "INSERT OR REPLACE INTO candidate_quality(candidate_id, quality_status) VALUES(?, 'accepted')",
                    (candidate_id,),
                )
                for award in book.get("awards") or []:
                    con.execute(
                        """
                        INSERT INTO book_awards(
                            candidate_id, read_id, award_name, award_year, honor_level, category
                        ) VALUES (?, NULL, ?, ?, ?, ?)
                        """,
                        (
                            candidate_id,
                            award["award_name"],
                            award.get("award_year", 2024),
                            award["honor_level"],
                            award.get("category", "Best Novel"),
                        ),
                    )


def _create_user_and_headers(username: str) -> tuple[dict, dict[str, str]]:
    profiles.initialize_auth()
    if profiles.account_count() == 0:
        account = profiles.create_first_admin(username, "StrongPass!123456")
    else:
        account = profiles.create_account(username, "StrongPass!123456")
        profiles.update_password(account["id"], "UpdatedPass!123456")
    session_token, _ = profiles.create_session(account["id"])
    return account, {"x-bookward-session": session_token}


def test_discover_shortlist_and_saved_view_atom_feeds():
    client = TestClient(main.app)
    headers = authenticated_headers()
    account = profiles.resolve_session(headers["x-bookward-session"])
    assert account is not None
    profile_id = account["profile_id"]

    _seed_profile_books(
        profile_id,
        discover_books=[
            {
                "title": "Orbital\x00 Drift\x07",
                "author": "Ada\x0b Vance",
                "dedupe_key": "orbital-drift::ada-vance",
                "genres": ["Science Fiction", "Space Opera"],
                "description": "Control chars \x01\x02 stripped cleanly.",
                "url": "https://example.com/orbital-drift",
                "page_count": 510,
            },
            {
                "title": "Quiet Harbor",
                "author": "M. Lin",
                "dedupe_key": "quiet-harbor::m-lin",
                "genres": ["Mystery"],
                "description": "A coastal mystery.",
                "url": "https://example.com/quiet-harbor",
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
            },
            {
                "title": "Iron Meridian",
                "author": "R. Chen",
                "dedupe_key": "iron-meridian::r-chen",
                "genres": ["Science Fiction"],
                "tags": ["club"],
                "url": "https://example.com/iron-meridian",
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
                    "id": "cozy-shortlist",
                    "name": "Cozy Shortlist",
                    "view": "saved",
                    "filters": {"tag": "cozy"},
                },
                {
                    "id": "semantic-vibes",
                    "name": "Semantic Vibes",
                    "view": "discover",
                    "filters": {"q": "dreamy space monastery", "search_mode": "semantic"},
                },
            ]
        )

    created = client.post(
        "/api/settings/feed-tokens",
        headers=headers,
        json={"name": "NetNewsWire"},
    )
    assert created.status_code == 200, created.text
    payload = created.json()
    feed_token = payload["token"]
    assert feed_token.startswith("bkf_")
    assert payload["token_prefix"] == feed_token[:12]

    listed = client.get("/api/settings/feed-tokens", headers=headers)
    assert listed.status_code == 200
    assert len(listed.json()["tokens"]) == 1
    assert "token" not in listed.json()["tokens"][0]

    # Discover Atom feed
    discover_resp = client.get(f"/feeds/{feed_token}/discover.atom")
    assert discover_resp.status_code == 200
    assert discover_resp.headers["content-type"].startswith("application/atom+xml")
    assert discover_resp.headers["cache-control"] == "private, no-store"
    assert discover_resp.headers["referrer-policy"] == "no-referrer"
    etag = discover_resp.headers["etag"]
    assert etag
    assert feed_token not in discover_resp.text

    root = ET.fromstring(discover_resp.content)
    assert root.tag == f"{{{ATOM_NAMESPACE}}}feed"
    assert root.findtext("atom:title", namespaces=ATOM_NS) == "Bookward — Discover"
    assert root.findtext("atom:id", namespaces=ATOM_NS) == f"urn:bookward:feed:{profile_id}:discover"
    entries = root.findall("atom:entry", ATOM_NS)
    titles = [entry.findtext("atom:title", namespaces=ATOM_NS) for entry in entries]
    assert "Orbital Drift" in titles
    assert "Quiet Harbor" in titles
    assert "The Glass Archive" not in titles
    orbital = next(e for e in entries if e.findtext("atom:title", namespaces=ATOM_NS) == "Orbital Drift")
    assert orbital.findtext("atom:author/atom:name", namespaces=ATOM_NS) == "Ada Vance"
    assert "\x00" not in discover_resp.text
    assert "\x07" not in discover_resp.text

    # HEAD request returns 200 with headers and empty body
    head_resp = client.head(f"/feeds/{feed_token}/discover.atom")
    assert head_resp.status_code == 200
    assert head_resp.content == b""
    assert head_resp.headers["etag"] == etag
    assert head_resp.headers["cache-control"] == "private, no-store"
    assert head_resp.headers["referrer-policy"] == "no-referrer"

    # ETag conditional request returns 304 Not Modified
    not_modified = client.get(
        f"/feeds/{feed_token}/discover.atom",
        headers={"If-None-Match": etag},
    )
    assert not_modified.status_code == 304
    assert not_modified.content == b""
    assert not_modified.headers["etag"] == etag
    assert not_modified.headers["cache-control"] == "private, no-store"
    assert not_modified.headers["referrer-policy"] == "no-referrer"

    # Shortlist Atom feed
    shortlist_resp = client.get(f"/feeds/{feed_token}/shortlist.atom")
    assert shortlist_resp.status_code == 200
    shortlist_root = ET.fromstring(shortlist_resp.content)
    shortlist_titles = [
        entry.findtext("atom:title", namespaces=ATOM_NS)
        for entry in shortlist_root.findall("atom:entry", ATOM_NS)
    ]
    assert shortlist_titles == ["The Glass Archive", "Iron Meridian"] or set(shortlist_titles) == {
        "The Glass Archive",
        "Iron Meridian",
    }

    # Saved Discover view feed
    scifi_resp = client.get(f"/feeds/{feed_token}/views/scifi-long.atom")
    assert scifi_resp.status_code == 200
    scifi_root = ET.fromstring(scifi_resp.content)
    assert scifi_root.findtext("atom:title", namespaces=ATOM_NS) == "Bookward — Long Sci-Fi"
    scifi_titles = [
        entry.findtext("atom:title", namespaces=ATOM_NS)
        for entry in scifi_root.findall("atom:entry", ATOM_NS)
    ]
    assert scifi_titles == ["Orbital Drift"]

    # Saved Shortlist view with tag filter
    cozy_resp = client.get(f"/feeds/{feed_token}/views/cozy-shortlist.atom")
    assert cozy_resp.status_code == 200
    cozy_root = ET.fromstring(cozy_resp.content)
    cozy_titles = [
        entry.findtext("atom:title", namespaces=ATOM_NS)
        for entry in cozy_root.findall("atom:entry", ATOM_NS)
    ]
    assert cozy_titles == ["The Glass Archive"]

    # Unknown preset returns 404
    missing_resp = client.get(f"/feeds/{feed_token}/views/does-not-exist.atom")
    assert missing_resp.status_code == 404

    # Semantic search preset returns 400
    semantic_resp = client.get(f"/feeds/{feed_token}/views/semantic-vibes.atom")
    assert semantic_resp.status_code == 400


def test_feed_token_scope_isolation_revocation_and_expiration():
    client = TestClient(main.app)
    headers = authenticated_headers()
    account = profiles.resolve_session(headers["x-bookward-session"])
    assert account is not None
    profile_id = account["profile_id"]
    _seed_profile_books(profile_id)

    api_tok = client.post(
        "/api/settings/api-tokens",
        headers=headers,
        json={"name": "Automation", "scope": "read"},
    ).json()["token"]
    feed_created = client.post(
        "/api/settings/feed-tokens",
        headers=headers,
        json={"name": "Miniflux"},
    ).json()
    feed_tok = feed_created["token"]
    feed_tok_id = feed_created["id"]

    # bkw_ API token is rejected on /feeds/*
    assert client.get(f"/feeds/{api_tok}/discover.atom").status_code == 401

    # bkf_ feed token is rejected on /api/v1/*
    assert (
        client.get(
            "/api/v1/recommendations",
            headers={"Authorization": f"Bearer {feed_tok}"},
        ).status_code
        == 401
    )
    assert (
        client.get(
            "/api/v1/recommendations",
            headers={"X-API-Key": feed_tok},
        ).status_code
        == 401
    )

    # Non-GET/HEAD methods are rejected on /feeds/*
    post_resp = client.post(f"/feeds/{feed_tok}/discover.atom")
    assert post_resp.status_code == 405
    assert post_resp.headers["referrer-policy"] == "no-referrer"

    # Valid feed token works before revocation
    assert client.get(f"/feeds/{feed_tok}/discover.atom").status_code == 200

    # Revocation immediately invalidates the feed token (including cached digest)
    revoked = client.delete(f"/api/settings/feed-tokens/{feed_tok_id}", headers=headers)
    assert revoked.status_code == 200
    assert revoked.json()["revoked"] is True
    assert client.get(f"/feeds/{feed_tok}/discover.atom").status_code == 401

    # Expired feed token returns 401
    past_now = datetime.now(UTC) - timedelta(days=10)
    expired_record = profiles.create_profile_feed_token(
        profile_id,
        "Expired Feed",
        expiration="7d",
        now=past_now,
    )
    assert client.get(f"/feeds/{expired_record['token']}/discover.atom").status_code == 401


def test_feed_token_profile_isolation_and_account_deactivation():
    client = TestClient(main.app)
    alice, alice_headers = _create_user_and_headers("alice_feeds")
    bob, bob_headers = _create_user_and_headers("bob_feeds")

    _seed_profile_books(
        alice["profile_id"],
        discover_books=[
            {
                "title": "Alice Secret Book",
                "author": "A. Author",
                "dedupe_key": "alice-secret::a-author",
            }
        ],
    )
    _seed_profile_books(
        bob["profile_id"],
        discover_books=[
            {
                "title": "Bob Private Book",
                "author": "B. Author",
                "dedupe_key": "bob-private::b-author",
            }
        ],
    )

    alice_token = client.post(
        "/api/settings/feed-tokens",
        headers=alice_headers,
        json={"name": "Alice Reader"},
    ).json()["token"]
    bob_token = client.post(
        "/api/settings/feed-tokens",
        headers=bob_headers,
        json={"name": "Bob Reader"},
    ).json()["token"]

    alice_feed = client.get(f"/feeds/{alice_token}/discover.atom")
    assert alice_feed.status_code == 200
    assert "Alice Secret Book" in alice_feed.text
    assert "Bob Private Book" not in alice_feed.text

    bob_feed = client.get(f"/feeds/{bob_token}/discover.atom")
    assert bob_feed.status_code == 200
    assert "Bob Private Book" in bob_feed.text
    assert "Alice Secret Book" not in bob_feed.text

    # Disabling Bob's account immediately invalidates Bob's feed token
    profiles.set_account_status(bob["id"], "disabled")
    assert client.get(f"/feeds/{bob_token}/discover.atom").status_code == 401
    # Alice's feed token still works
    assert client.get(f"/feeds/{alice_token}/discover.atom").status_code == 200

    # Deleting an account immediately invalidates its feed token
    charlie, charlie_headers = _create_user_and_headers("charlie_feeds")
    _seed_profile_books(charlie["profile_id"])
    charlie_token = client.post(
        "/api/settings/feed-tokens",
        headers=charlie_headers,
        json={"name": "Charlie Reader"},
    ).json()["token"]
    assert client.get(f"/feeds/{charlie_token}/discover.atom").status_code == 200
    profiles.delete_account(charlie["id"], actor_account_id=alice["id"])
    assert client.get(f"/feeds/{charlie_token}/discover.atom").status_code == 401


def test_uvicorn_access_log_redacts_feed_tokens(caplog):
    import logging

    from uvicorn.logging import AccessFormatter

    main.install_access_log_redaction()
    main.install_access_log_redaction()  # idempotent
    access_logger = logging.getLogger("uvicorn.access")
    assert len([f for f in access_logger.filters if type(f).__name__ == "RedactSetupLinkTokensFilter"]) == 1

    synthetic_token = "bkf_synthetic_feed_token_do_not_log_9876543210"
    previous_propagate = access_logger.propagate
    access_logger.propagate = True
    try:
        with caplog.at_level(logging.INFO, logger="uvicorn.access"):
            # Standard uvicorn tuple-argument access log records
            access_logger.info(
                '%s - "%s %s HTTP/%s" %d',
                "127.0.0.1:1234",
                "GET",
                f"/feeds/{synthetic_token}/discover.atom",
                "1.1",
                200,
            )
            access_logger.info(
                '%s - "%s %s HTTP/%s" %d',
                "127.0.0.1:1234",
                "GET",
                f"/feeds/{synthetic_token}/shortlist.atom?tag=sci-fi",
                "1.1",
                200,
            )
            access_logger.info(
                '%s - "%s %s HTTP/%s" %d',
                "127.0.0.1:1234",
                "HEAD",
                f"/feeds/{synthetic_token}/views/preset-1.atom",
                "1.1",
                304,
            )
            # Pre-formatted message (no tuple arguments)
            access_logger.info(
                f'127.0.0.1:1234 - "GET /feeds/{synthetic_token}/discover.atom HTTP/1.1" 200'
            )
            # Split format string where token is passed separately
            access_logger.info(
                '127.0.0.1:1234 - "GET /feeds/%s/discover.atom HTTP/1.1" %d',
                synthetic_token,
                200,
            )
            # Dict-formatted arguments
            access_logger.info(
                '127.0.0.1:1234 - "GET %(path)s HTTP/1.1" 200',
                {"path": f"/feeds/{synthetic_token}/views/preset-2.atom"},
            )
            # Non-feed route remains intact
            access_logger.info(
                '%s - "%s %s HTTP/%s" %d',
                "127.0.0.1:1234",
                "GET",
                "/api/health",
                "1.1",
                200,
            )
    finally:
        access_logger.propagate = previous_propagate

    messages = [record.getMessage() for record in caplog.records]
    assert len(messages) == 7
    assert synthetic_token not in "\n".join(messages)
    assert "/feeds/[redacted]/discover.atom" in messages[0]
    assert "/feeds/[redacted]/shortlist.atom?tag=sci-fi" in messages[1]
    assert "/feeds/[redacted]/views/preset-1.atom" in messages[2]
    assert "/feeds/[redacted]/discover.atom" in messages[3]
    assert "/feeds/[redacted]/discover.atom" in messages[4]
    assert "/feeds/[redacted]/views/preset-2.atom" in messages[5]
    assert "/api/health" in messages[6]

    # Verify uvicorn's AccessFormatter still formats tuple-arg records cleanly and without leaking the token
    formatter = AccessFormatter(fmt='%(client_addr)s - "%(request_line)s" %(status_code)s', use_colors=False)
    for record in caplog.records[:3]:
        formatted = formatter.format(record)
        assert synthetic_token not in formatted
        assert "/feeds/[redacted]/" in formatted

    # Also verify _sanitize_log_path redacts feed tokens for warning logs
    sanitized = main._sanitize_log_path(f"/feeds/{synthetic_token}/discover.atom")
    assert synthetic_token not in sanitized
    assert sanitized == "/feeds/[redacted]/discover.atom"


def test_saved_view_atom_feeds_forward_award_and_honor_level_filters():
    client = TestClient(main.app)
    headers = authenticated_headers()
    account = profiles.resolve_session(headers["x-bookward-session"])
    assert account is not None
    profile_id = account["profile_id"]

    _seed_profile_books(
        profile_id,
        discover_books=[
            {
                "title": "Hugo Winner & Nebula Finalist",
                "author": "A. Martine",
                "dedupe_key": "hugo-winner::a-martine",
                "awards": [
                    {"award_name": "Hugo Award", "honor_level": "winner"},
                    {"award_name": "Nebula Award", "honor_level": "finalist"},
                ],
            },
            {
                "title": "Hugo Finalist Only",
                "author": "B. Chambers",
                "dedupe_key": "hugo-finalist::b-chambers",
                "awards": [
                    {"award_name": "Hugo Award", "honor_level": "finalist"},
                ],
            },
            {
                "title": "Booker Winner",
                "author": "P. Lynch",
                "dedupe_key": "booker-winner::p-lynch",
                "awards": [
                    {"award_name": "Booker Prize", "honor_level": "winner"},
                ],
            },
            {
                "title": "Unrecognized Gem",
                "author": "C. Indie",
                "dedupe_key": "unrecognized-gem::c-indie",
            },
        ],
        shortlist_books=[
            {
                "title": "Shortlist Hugo Winner Cozy",
                "author": "D. Wells",
                "dedupe_key": "shortlist-hugo-cozy::d-wells",
                "tags": ["cozy"],
                "awards": [
                    {"award_name": "Hugo Award", "honor_level": "winner"},
                ],
            },
            {
                "title": "Shortlist Hugo Winner Club",
                "author": "E. Jemisin",
                "dedupe_key": "shortlist-hugo-club::e-jemisin",
                "tags": ["club"],
                "awards": [
                    {"award_name": "Hugo Award", "honor_level": "winner"},
                ],
            },
            {
                "title": "Shortlist Hugo Finalist Cozy",
                "author": "F. Tchaikovsky",
                "dedupe_key": "shortlist-hugo-finalist::f-tchaikovsky",
                "tags": ["cozy"],
                "awards": [
                    {"award_name": "Hugo Award", "honor_level": "finalist"},
                ],
            },
            {
                "title": "Shortlist Booker Winner Cozy",
                "author": "G. Mantel",
                "dedupe_key": "shortlist-booker-cozy::g-mantel",
                "tags": ["cozy"],
                "awards": [
                    {"award_name": "Booker Prize", "honor_level": "winner"},
                ],
            },
        ],
    )

    with profile_scope(profile_id):
        save_saved_filter_presets(
            [
                {
                    "id": "discover-award-only",
                    "name": "Discover Hugo",
                    "view": "discover",
                    "filters": {"award": "Hugo"},
                },
                {
                    "id": "discover-honor-only",
                    "name": "Discover Winners",
                    "view": "discover",
                    "filters": {"honor_level": "winner"},
                },
                {
                    "id": "discover-award-and-honor",
                    "name": "Discover Hugo Winners",
                    "view": "discover",
                    "filters": {"award": "Hugo", "honor_level": "winner"},
                },
                {
                    "id": "shortlist-award-only",
                    "name": "Shortlist Hugo",
                    "view": "saved",
                    "filters": {"award": "Hugo"},
                },
                {
                    "id": "shortlist-honor-only",
                    "name": "Shortlist Finalists",
                    "view": "saved",
                    "filters": {"honor_level": "finalist"},
                },
                {
                    "id": "shortlist-award-honor-tag",
                    "name": "Shortlist Cozy Hugo Winners",
                    "view": "saved",
                    "filters": {
                        "award": "Hugo",
                        "honor_level": "winner",
                        "tag": "cozy",
                    },
                },
            ]
        )

    feed_token = client.post(
        "/api/settings/feed-tokens",
        headers=headers,
        json={"name": "Awards Reader"},
    ).json()["token"]

    def _entry_titles(preset_id: str) -> list[str]:
        resp = client.get(f"/feeds/{feed_token}/views/{preset_id}.atom")
        assert resp.status_code == 200, resp.text
        root = ET.fromstring(resp.content)
        return [
            entry.findtext("atom:title", namespaces=ATOM_NS) or ""
            for entry in root.findall("atom:entry", ATOM_NS)
        ]

    assert set(_entry_titles("discover-award-only")) == {
        "Hugo Winner & Nebula Finalist",
        "Hugo Finalist Only",
    }
    assert set(_entry_titles("discover-honor-only")) == {
        "Hugo Winner & Nebula Finalist",
        "Booker Winner",
    }
    assert _entry_titles("discover-award-and-honor") == [
        "Hugo Winner & Nebula Finalist"
    ]

    assert set(_entry_titles("shortlist-award-only")) == {
        "Shortlist Hugo Winner Cozy",
        "Shortlist Hugo Winner Club",
        "Shortlist Hugo Finalist Cozy",
    }
    assert _entry_titles("shortlist-honor-only") == [
        "Shortlist Hugo Finalist Cozy"
    ]
    assert _entry_titles("shortlist-award-honor-tag") == [
        "Shortlist Hugo Winner Cozy"
    ]


def test_saved_view_query_kwargs_covers_all_preset_filter_keys_and_normalizes_awards():
    discover_preset = validate_saved_filter_preset(
        {
            "id": "all-discover-keys",
            "name": "All Discover Keys",
            "view": "discover",
            "filters": {
                "q": "orbital",
                "genre": "Science Fiction",
                "exclude_genres": ["Horror"],
                "published_after": 2010,
                "published_before": 2026,
                "length": "long",
                "series_mode": "standalone",
                "author_familiarity": "new_authors",
                "release_status": "published",
                "source_id": 7,
                "sort": "release_asc",
                "search_mode": "literal",
                "award": "  Hugo Award  ",
                "honor_level": "  Winner ",
            },
        },
        index=0,
    )
    saved_preset = validate_saved_filter_preset(
        {
            "id": "all-saved-keys",
            "name": "All Saved Keys",
            "view": "saved",
            "filters": {
                "q": "archive",
                "genre": "Fantasy",
                "exclude_genres": ["Romance"],
                "published_after": 2005,
                "published_before": 2025,
                "length": "medium",
                "series_mode": "series_starter",
                "author_familiarity": "read_authors",
                "release_status": "upcoming",
                "sort": "score",
                "tag": "cozy",
                "tags": ["cozy", "france"],
                "exclude_tags": ["dnf"],
                "owned_only": True,
                "book_format": "ebook",
                "search_mode": "literal",
                "award": "Booker Prize",
                "honor_level": "shortlist",
            },
        },
        index=1,
    )

    # Every key emitted by validate_saved_filter_preset must be explicitly accounted for.
    expected_preset_filter_keys = {
        "q",
        "genre",
        "genres",
        "exclude_genres",
        "published_after",
        "published_before",
        "length",
        "series_mode",
        "author_familiarity",
        "release_status",
        "source_id",
        "sort",
        "tag",
        "tags",
        "exclude_tags",
        "owned_only",
        "book_format",
        "search_mode",
        "award",
        "honor_level",
    }
    assert set(discover_preset["filters"].keys()) == expected_preset_filter_keys
    assert set(saved_preset["filters"].keys()) == expected_preset_filter_keys

    discover_kwargs, discover_tags, discover_exclude_tags = saved_view_query_kwargs(
        discover_preset, limit=25
    )
    assert discover_tags == []
    assert discover_exclude_tags == []
    assert discover_kwargs["status"] == "recommended"
    assert discover_kwargs["limit"] == 25
    assert discover_kwargs["search"] == "orbital"
    assert discover_kwargs["search_mode"] == "literal"
    assert discover_kwargs["genre"] == "Science Fiction"
    assert discover_kwargs["genres"] == ["Science Fiction"]
    assert discover_kwargs["exclude_genres"] == ["Horror"]
    assert discover_kwargs["published_after"] == 2010
    assert discover_kwargs["published_before"] == 2026
    assert discover_kwargs["length"] == "long"
    assert discover_kwargs["series_mode"] == "standalone"
    assert discover_kwargs["author_familiarity"] == "new_authors"
    assert discover_kwargs["release_status"] == "published"
    assert discover_kwargs["source_id"] == 7
    assert discover_kwargs["sort"] == "release_asc"
    assert discover_kwargs["award"] == "Hugo Award"
    assert discover_kwargs["honor_level"] == "winner"

    saved_kwargs, saved_tags, saved_exclude_tags = saved_view_query_kwargs(
        saved_preset, limit=25
    )
    assert saved_tags == ["cozy", "france"]
    assert saved_exclude_tags == ["dnf"]
    assert saved_kwargs["status"] == "saved"
    assert saved_kwargs["limit"] is None
    assert saved_kwargs["owned_only"] is True
    assert saved_kwargs["book_format"] == "ebook"
    assert saved_kwargs["award"] == "Booker Prize"
    assert saved_kwargs["honor_level"] == "shortlist"

    # Legacy single-tag fallback, exclude-only presets, and conflict deduplication.
    legacy_kwargs, legacy_tags, legacy_exclude = saved_view_query_kwargs(
        {"id": "legacy", "name": "Legacy", "view": "saved", "filters": {"tag": "cozy"}},
        limit=25,
    )
    assert legacy_tags == ["cozy"]
    assert legacy_exclude == []
    assert legacy_kwargs["limit"] is None

    exclude_only_kwargs, exclude_only_tags, exclude_only_exclude = (
        saved_view_query_kwargs(
            {
                "id": "exclude-only",
                "name": "Exclude Only",
                "view": "saved",
                "filters": {"tags": [], "exclude_tags": ["dnf"]},
            },
            limit=25,
        )
    )
    assert exclude_only_tags == []
    assert exclude_only_exclude == ["dnf"]
    assert exclude_only_kwargs["limit"] is None

    conflict_kwargs, conflict_tags, conflict_exclude = saved_view_query_kwargs(
        {
            "id": "conflict",
            "name": "Conflict",
            "view": "saved",
            "filters": {"tags": ["cozy"], "exclude_tags": ["COZY", "dnf"]},
        },
        limit=25,
    )
    assert conflict_tags == ["cozy"]
    assert conflict_exclude == ["dnf"]
    assert conflict_kwargs["limit"] is None

    # Empty, whitespace-only, and "all" award/honor_level values normalize to None.
    for raw_award, raw_honor in [
        ("", ""),
        ("   ", "   "),
        ("all", "all"),
        ("  ALL  ", "  ALL "),
        (None, None),
    ]:
        normalized_kwargs, _, _ = saved_view_query_kwargs(
            {
                "id": "norm-test",
                "name": "Norm Test",
                "view": "discover",
                "filters": {"award": raw_award, "honor_level": raw_honor},
            },
            limit=10,
        )
        assert normalized_kwargs["award"] is None
        assert normalized_kwargs["honor_level"] is None


def test_atom_saved_view_feed_rejects_history_preset():
    with TestClient(main.app) as client:
        headers = authenticated_headers()
        added = client.post(
            "/api/settings/filter-presets",
            headers=headers,
            json={
                "operation": "add",
                "name": "Missing covers",
                "view": "history",
                "filters": {
                    "owned_only": True,
                    "missing_metadata": "cover_url",
                },
            },
        )
        assert added.status_code == 200, added.text
        preset_id = added.json()["preset"]["id"]

        feed_token = client.post(
            "/api/settings/feed-tokens",
            headers=headers,
            json={"name": "Feed Reader"},
        ).json()["token"]

        resp = client.get(f"/feeds/{feed_token}/views/{preset_id}.atom")
        assert resp.status_code == 400
        assert "discover and shortlist" in resp.json()["detail"].lower()

def test_atom_saved_view_feed_supports_multi_tag_intersections_and_exclusions():
    client = TestClient(main.app)
    headers = authenticated_headers()
    account = profiles.resolve_session(headers["x-bookward-session"])
    assert account is not None
    profile_id = account["profile_id"]

    _seed_profile_books(
        profile_id,
        discover_books=[],
        shortlist_books=[
            {
                "title": "France Cozy Match",
                "author": "A. One",
                "dedupe_key": "france-cozy-match::a-one",
                "score": 82.0,
                "page_count": 200,
                "tags": ["France", "cozy"],
            },
            {
                "title": "France Cozy Longer",
                "author": "D. Four",
                "dedupe_key": "france-cozy-longer::d-four",
                "score": 90.0,
                "page_count": 440,
                "tags": ["france", "cozy"],
            },
            {
                "title": "France Cozy Excluded",
                "author": "B. Two",
                "dedupe_key": "france-cozy-excluded::b-two",
                "score": 99.0,
                "page_count": 110,
                "tags": ["france", "COZY", "DNF"],
            },
            {
                "title": "France Only",
                "author": "C. Three",
                "dedupe_key": "france-only::c-three",
                "score": 95.0,
                "page_count": 140,
                "tags": ["france"],
            },
        ],
    )
    with profile_scope(profile_id):
        save_saved_filter_presets(
            [
                {
                    "id": "multi-tag-intersect-exclude",
                    "name": "France Cozy Not DNF",
                    "view": "saved",
                    "filters": {
                        "tags": ["france", "cozy"],
                        "exclude_tags": ["dnf"],
                    },
                },
                {
                    "id": "multi-tag-intersect-exclude-shortest",
                    "name": "France Cozy Not DNF Shortest",
                    "view": "saved",
                    "filters": {
                        "tags": ["france", "cozy"],
                        "exclude_tags": ["dnf"],
                        "sort": "shortest",
                    },
                },
                {
                    "id": "exclude-only-dnf",
                    "name": "Shortlist Without DNF",
                    "view": "saved",
                    "filters": {
                        "tags": [],
                        "exclude_tags": ["dnf"],
                    },
                },
            ]
        )

    token = client.post(
        "/api/settings/feed-tokens",
        headers=headers,
        json={"name": "Multi-Tag Reader"},
    ).json()["token"]

    intersect_resp = client.get(
        f"/feeds/{token}/views/multi-tag-intersect-exclude.atom"
    )
    assert intersect_resp.status_code == 200
    intersect_root = ET.fromstring(intersect_resp.content)
    intersect_titles = [
        entry.findtext("atom:title", namespaces=ATOM_NS)
        for entry in intersect_root.findall("atom:entry", ATOM_NS)
    ]
    assert intersect_titles == ["France Cozy Longer", "France Cozy Match"]

    shortest_limit_resp = client.get(
        f"/feeds/{token}/views/multi-tag-intersect-exclude-shortest.atom?limit=1"
    )
    assert shortest_limit_resp.status_code == 200
    shortest_limit_root = ET.fromstring(shortest_limit_resp.content)
    shortest_limit_titles = [
        entry.findtext("atom:title", namespaces=ATOM_NS)
        for entry in shortest_limit_root.findall("atom:entry", ATOM_NS)
    ]
    assert shortest_limit_titles == ["France Cozy Match"]

    exclude_resp = client.get(f"/feeds/{token}/views/exclude-only-dnf.atom")
    assert exclude_resp.status_code == 200
    exclude_root = ET.fromstring(exclude_resp.content)
    exclude_titles = {
        entry.findtext("atom:title", namespaces=ATOM_NS)
        for entry in exclude_root.findall("atom:entry", ATOM_NS)
    }
    assert exclude_titles == {
        "France Cozy Match",
        "France Cozy Longer",
        "France Only",
    }

    exclude_limit_resp = client.get(
        f"/feeds/{token}/views/exclude-only-dnf.atom?limit=1"
    )
    assert exclude_limit_resp.status_code == 200
    exclude_limit_root = ET.fromstring(exclude_limit_resp.content)
    exclude_limit_titles = [
        entry.findtext("atom:title", namespaces=ATOM_NS)
        for entry in exclude_limit_root.findall("atom:entry", ATOM_NS)
    ]
    assert exclude_limit_titles == ["France Only"]


def test_saved_view_query_kwargs_normalizes_all_shortlist_sorts():
    backend_sorts = {"score", "release_asc"}
    post_sorts = set(VALID_FILTER_PRESET_SHORTLIST_SORTS) - backend_sorts
    assert len(VALID_FILTER_PRESET_SHORTLIST_SORTS) == 11
    assert len(post_sorts) == 9

    for sort_name in VALID_FILTER_PRESET_SHORTLIST_SORTS:
        preset = validate_saved_filter_preset(
            {
                "id": f"shortlist-{sort_name}",
                "name": f"Shortlist {sort_name}",
                "view": "saved",
                "filters": {"sort": sort_name},
            },
            index=0,
        )
        kwargs, included, excluded = saved_view_query_kwargs(preset, limit=15)
        post_sort = shortlist_post_sort_for_preset(preset)
        assert not included and not excluded
        assert kwargs["status"] == "saved"
        if sort_name in backend_sorts:
            assert kwargs["sort"] == sort_name
            assert kwargs["limit"] == 15
            assert post_sort is None
        else:
            assert kwargs["sort"] == "score"
            assert kwargs["limit"] is None
            assert post_sort == sort_name

    # Whitespace/uppercase Shortlist-only sort normalizes cleanly.
    spaced_preset = {
        "id": "spaced-custom",
        "name": "Spaced Custom",
        "view": "saved",
        "filters": {"sort": "  CUSTOM  "},
    }
    spaced_kwargs, _, _ = saved_view_query_kwargs(spaced_preset, limit=10)
    assert spaced_kwargs["sort"] == "score"
    assert spaced_kwargs["limit"] is None
    assert shortlist_post_sort_for_preset(spaced_preset) == "custom"

    # Unrecognized or Discover-only sorts on a Shortlist preset fall back to score.
    for unknown_sort in ("", "   ", None, "contrast", "future_sort_order"):
        fallback_preset = {
            "id": "fallback-shortlist",
            "name": "Fallback Shortlist",
            "view": "saved",
            "filters": {"sort": unknown_sort},
        }
        fb_kwargs, _, _ = saved_view_query_kwargs(fallback_preset, limit=12)
        assert fb_kwargs["sort"] == "score"
        assert fb_kwargs["limit"] == 12
        assert shortlist_post_sort_for_preset(fallback_preset) is None

    # Discover presets keep existing sort passthrough behavior.
    for discover_sort in ("score", "release_asc", "contrast"):
        discover_preset = {
            "id": f"discover-{discover_sort}",
            "name": f"Discover {discover_sort}",
            "view": "discover",
            "filters": {"sort": discover_sort},
        }
        d_kwargs, _, _ = saved_view_query_kwargs(discover_preset, limit=20)
        assert d_kwargs["sort"] == discover_sort
        assert d_kwargs["limit"] == 20
        assert shortlist_post_sort_for_preset(discover_preset) is None


def test_sort_shortlist_feed_items_missing_values_and_tie_breakers():
    items = [
        {
            "title": "Beta",
            "author": "Z. Author",
            "score": 80.0,
            "shortlist_position": 2,
            "saved_at": "2026-01-10 10:00:00",
            "release_date": "2024-05",
            "page_count": 300,
        },
        {
            "title": "Alpha",
            "author": "A. Author",
            "score": 80.0,
            "shortlist_position": None,
            "saved_at": None,
            "release_date": None,
            "page_count": None,
        },
        {
            "title": "Gamma",
            "author": "A. Author",
            "score": 95.0,
            "shortlist_position": 0,  # invalid (< 1) -> treated as missing
            "saved_at": "not-a-timestamp",
            "release_date": "2025-02-30",  # invalid calendar date -> treated as missing
            "page_count": 0,  # non-positive -> treated as missing
        },
        {
            "title": "Delta",
            "author": "M. Author",
            "score": 70.0,
            "shortlist_position": 1,
            "saved_at": "2026-02-01T12:00:00Z",
            "release_date": "2024",
            "page_count": 180,
        },
        {
            "title": "Epsilon",
            "author": "m. author",
            "score": 60.0,
            "shortlist_position": True,  # bool -> treated as missing
            "saved_at": "2026-01-01T08:00:00Z",
            "release_date": "2024-05-15",
            "page_count": True,  # bool -> treated as missing
        },
    ]

    def _titles(sort_order: str) -> list[str]:
        return [item["title"] for item in sort_shortlist_feed_items(items, sort_order)]

    # Missing shortlist_position placed after valid positions, broken by score desc then title asc.
    assert _titles("custom") == ["Delta", "Beta", "Gamma", "Alpha", "Epsilon"]
    # Missing saved_at placed last for both oldest_saved and newest_saved.
    assert _titles("oldest_saved") == ["Epsilon", "Beta", "Delta", "Gamma", "Alpha"]
    assert _titles("newest_saved") == ["Delta", "Beta", "Epsilon", "Gamma", "Alpha"]
    # Missing/invalid release_date placed last; partial dates use YYYY*10000 + MM*100 + DD.
    assert _titles("published_oldest") == ["Delta", "Beta", "Epsilon", "Gamma", "Alpha"]
    assert _titles("published_newest") == ["Epsilon", "Beta", "Delta", "Gamma", "Alpha"]
    # Missing/non-positive/bool page_count placed last.
    assert _titles("shortest") == ["Delta", "Beta", "Gamma", "Alpha", "Epsilon"]
    assert _titles("longest") == ["Beta", "Delta", "Gamma", "Alpha", "Epsilon"]
    assert _titles("title") == ["Alpha", "Beta", "Delta", "Epsilon", "Gamma"]
    assert _titles("author") == ["Alpha", "Gamma", "Delta", "Epsilon", "Beta"]
    # Unknown sort order returns input order unchanged.
    assert _titles("unknown_sort") == [item["title"] for item in items]


def test_shortlist_saved_view_atom_feeds_support_all_11_sorts_tags_and_limits(monkeypatch):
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
                ("Shortlist Sort Source", "https://example.com/shortlist-sorts.xml"),
            )
            source_id = int(cur.lastrowid)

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
                        "Shortlist sort test book.",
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

        presets = [
            {
                "id": f"sort-{sort_name}",
                "name": f"Shortlist {sort_name}",
                "view": "saved",
                "filters": {"sort": sort_name},
            }
            for sort_name in VALID_FILTER_PRESET_SHORTLIST_SORTS
        ]
        presets.append(
            {
                "id": "cozy-shortest",
                "name": "Cozy Shortest",
                "view": "saved",
                "filters": {"tag": "cozy", "sort": "shortest"},
            }
        )
        save_saved_filter_presets(presets)

    feed_token = client.post(
        "/api/settings/feed-tokens",
        headers=headers,
        json={"name": "Shortlist Sort Reader"},
    ).json()["token"]

    def _entry_titles(preset_id: str, *, limit: int | None = None) -> list[str]:
        url = f"/feeds/{feed_token}/views/{preset_id}.atom"
        if limit is not None:
            url = f"{url}?limit={limit}"
        resp = client.get(url)
        assert resp.status_code == 200, f"{preset_id} failed: {resp.status_code} {resp.text}"
        root = ET.fromstring(resp.content)
        return [
            entry.find("atom:title", ATOM_NS).text
            for entry in root.findall("atom:entry", ATOM_NS)
        ]

    expected_by_sort = {
        "score": ["Zephyr", "Harbor", "Amber", "Drift"],
        "release_asc": ["Zephyr", "Harbor", "Amber", "Drift"],
        "custom": ["Amber", "Harbor", "Zephyr", "Drift"],
        "oldest_saved": ["Amber", "Zephyr", "Harbor", "Drift"],
        "newest_saved": ["Harbor", "Zephyr", "Amber", "Drift"],
        "published_newest": ["Amber", "Harbor", "Zephyr", "Drift"],
        "published_oldest": ["Zephyr", "Harbor", "Amber", "Drift"],
        "shortest": ["Amber", "Harbor", "Zephyr", "Drift"],
        "longest": ["Zephyr", "Harbor", "Amber", "Drift"],
        "title": ["Amber", "Drift", "Harbor", "Zephyr"],
        "author": ["Drift", "Amber", "Harbor", "Zephyr"],
    }
    assert set(expected_by_sort.keys()) == set(VALID_FILTER_PRESET_SHORTLIST_SORTS)
    for sort_name, expected_titles in expected_by_sort.items():
        assert _entry_titles(f"sort-{sort_name}") == expected_titles, sort_name

    # Limit slicing runs AFTER Shortlist post-sorting (not before).
    assert _entry_titles("sort-shortest", limit=2) == ["Amber", "Harbor"]
    assert _entry_titles("sort-title", limit=2) == ["Amber", "Drift"]

    # Tag filtering + Shortlist post-sorting + limit slicing compose cleanly.
    assert _entry_titles("cozy-shortest") == ["Amber", "Zephyr", "Drift"]
    assert _entry_titles("cozy-shortest", limit=2) == ["Amber", "Zephyr"]

    # Unrecognized sort value stored on a Shortlist preset falls back to score instead of HTTP 400.
    monkeypatch.setattr(
        main,
        "saved_filter_presets_list",
        lambda: [
            {
                "id": "unknown-sort-view",
                "name": "Unknown Sort View",
                "view": "saved",
                "filters": {"sort": "unsupported_future_sort"},
            }
        ],
    )
    assert _entry_titles("unknown-sort-view") == ["Zephyr", "Harbor", "Amber", "Drift"]



def test_live_atom_feeds_include_series_and_explanation_summaries():
    client = TestClient(main.app)
    headers = authenticated_headers()
    account = profiles.resolve_session(headers["x-bookward-session"])
    assert account is not None
    profile_id = account["profile_id"]

    _seed_profile_books(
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
        json={"name": "Summary Reader"},
    ).json()["token"]

    def _entry_summaries(path: str) -> dict[str, str]:
        resp = client.get(path)
        assert resp.status_code == 200, resp.text
        assert "\x00" not in resp.text
        assert "\x07" not in resp.text
        root = ET.fromstring(resp.content)
        return {
            (entry.findtext("atom:title", namespaces=ATOM_NS) or ""): (
                entry.findtext("atom:summary", namespaces=ATOM_NS) or ""
            )
            for entry in root.findall("atom:entry", ATOM_NS)
        }

    discover_summaries = _entry_summaries(f"/feeds/{feed_token}/discover.atom")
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

    shortlist_summaries = _entry_summaries(f"/feeds/{feed_token}/shortlist.atom")
    glass_summary = shortlist_summaries["The Glass Archive (Archive Cycle, Book 1)"]
    assert "Series: Archive Cycle #1" in glass_summary
    assert (
        "Why it matched: Saved from your autumn TBR; Strong fantasy worldbuilding"
        in glass_summary
    )

    discover_view_summaries = _entry_summaries(
        f"/feeds/{feed_token}/views/discover-space-opera.atom"
    )
    assert list(discover_view_summaries.keys()) == ["The Nebula Gate (Starfall, #2)"]
    assert "Series: Starfall #2" in discover_view_summaries["The Nebula Gate (Starfall, #2)"]
    assert (
        "Why it matched: Matches your Space Opera taste; From an author you enjoyed"
        in discover_view_summaries["The Nebula Gate (Starfall, #2)"]
    )

    shortlist_view_summaries = _entry_summaries(
        f"/feeds/{feed_token}/views/shortlist-cozy.atom"
    )
    assert list(shortlist_view_summaries.keys()) == [
        "The Glass Archive (Archive Cycle, Book 1)"
    ]
    assert (
        "Series: Archive Cycle #1"
        in shortlist_view_summaries["The Glass Archive (Archive Cycle, Book 1)"]
    )
    assert (
        "Why it matched: Saved from your autumn TBR; Strong fantasy worldbuilding"
        in shortlist_view_summaries["The Glass Archive (Archive Cycle, Book 1)"]
    )


def test_serialize_atom_feed_summary_series_and_explanation_variants():
    xml_bytes = serialize_atom_feed(
        feed_id="urn:bookward:feed:test:variants",
        title="Bookward — Variants",
        subtitle="Direct serialization summary tests.",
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
            {
                "id": 5,
                "title": "Standalone Book",
                "author": "E. Author",
                "series_label": None,
                "series_name": None,
                "series_volume": None,
                "explanation": [],
                "reasons": [],
                "description": "Pure standalone novel.",
            },
        ],
    )

    xml_text = xml_bytes.decode("utf-8")
    assert "\x00" not in xml_text
    assert "\x07" not in xml_text
    root = ET.fromstring(xml_bytes)
    summaries = {
        (entry.findtext("atom:title", namespaces=ATOM_NS) or ""): (
            entry.findtext("atom:summary", namespaces=ATOM_NS) or ""
        )
        for entry in root.findall("atom:entry", ATOM_NS)
    }

    assert "Series: Starfall #2" in summaries["Live Series Label"]
    assert "Series: Starfall #2 #2" not in summaries["Live Series Label"]
    assert (
        "Why it matched: Reason one; Reason two; Reason three; Reason four"
        in summaries["Live Series Label"]
    )
    assert "Reason five" not in summaries["Live Series Label"]
    assert "Legacy reason ignored" not in summaries["Live Series Label"]

    assert "Series: Vol. 2" in summaries["Volume Only Label"]
    assert "Why it matched:" not in summaries["Volume Only Label"]

    assert "Series: Wayfarers #3" in summaries["Live Name And Volume Fallback"]
    assert (
        "Why it matched: Legacy fallback reason"
        in summaries["Live Name And Volume Fallback"]
    )

    assert "Series: Culture #4" in summaries["Legacy Series Keys"]
    assert (
        "Why it matched: Classic space opera; Recommended by club"
        in summaries["Legacy Series Keys"]
    )

    assert "Series:" not in summaries["Standalone Book"]
    assert "Why it matched:" not in summaries["Standalone Book"]
    assert "Pure standalone novel." in summaries["Standalone Book"]
