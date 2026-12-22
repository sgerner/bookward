from __future__ import annotations

import asyncio
import hashlib
import socket
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import pytest

from afterword_engine import ingestion, main
from afterword_engine.config import settings
from afterword_engine.database import connect, initialize, transaction
from afterword_engine.identity import read_metadata_identity_hash
from afterword_engine.ingestion import (
    _apply_goodreads_read_rss,
    _parse_goodreads_shelf_rows,
    import_csv,
    import_goodreads_csv,
    import_goodreads_rss,
    import_goodreads_shelves,
)


def test_goodreads_rss_preserves_canonical_isbn13_and_verified_metadata_on_asin_or_isbn10(
    tmp_path: Path, monkeypatch
) -> None:
    db_path = tmp_path / "goodreads_rss_asin_isbn10.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)

    initial_csv = (
        "Title,Author,Additional Authors,My Rating,Date Read,Date Added,Exclusive Shelf,ISBN13\n"
        'Good Omens,Neil Gaiman,Terry Pratchett,4,2025/05/01,2025/04/01,read,="9780060853983"\n'
    ).encode("utf-8")
    assert import_goodreads_csv(initial_csv) == 1

    attempted_at = "2026-03-10T08:30:00+00:00"
    checked_at = "2026-03-10T08:31:00+00:00"
    with transaction() as con:
        con.execute(
            "UPDATE reads SET openlibrary_work_id='/works/OL262458W', "
            "openlibrary_lookup_attempted_at=? WHERE title='Good Omens'",
            (attempted_at,),
        )
        seeded = dict(
            con.execute("SELECT * FROM reads WHERE title='Good Omens'").fetchone()
        )
        read_id = int(seeded["id"])
        expected_hash = read_metadata_identity_hash(seeded)
        con.execute(
            "INSERT INTO read_metadata("
            "read_id, verified_work_id, identity_provider, identity_provider_id, "
            "identity_evidence, metadata_provenance, identity_hash, description, "
            "description_kind, genres, metadata_checked_at"
            ") VALUES(?, '/works/OL262458W', 'openlibrary', '9780060853983', "
            '\'{"matched_by":"isbn"}\', \'{"description":"openlibrary"}\', ?, '
            "'Verified synopsis.', 'work_description', '[\"Fantasy\"]', ?)",
            (read_id, expected_hash, checked_at),
        )
        con.execute(
            "INSERT INTO metadata_field_provenance("
            "entity_type, entity_id, field, provider, provider_id, confidence, source_payload"
            ") VALUES('read', ?, 'description', 'openlibrary', '/works/OL262458W', 0.99, '{}')",
            (read_id,),
        )

    rss_url = "https://www.goodreads.com/review/list_rss/12345?key=secret&shelf=read"
    for isbn_tags, expected_rating, expected_date in (
        ("<isbn>B000XUBFE2</isbn><isbn13></isbn13>", 5.0, "2025/06/01"),
        ("<isbn13>B000XUBFE2</isbn13>", 5.0, "2025/06/02"),
        ("<isbn>0060853980</isbn>", 5.0, "2025/06/03"),
        ("<isbn>0060853972</isbn><isbn13></isbn13>", 4.0, "2025/06/04"),
        ("", 5.0, "2025/06/05"),
    ):
        rss_payload = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<rss version="2.0"><channel>'
            "<item>"
            "<title>Good Omens</title>"
            "<author_name>Neil Gaiman</author_name>"
            f"<user_rating>{int(expected_rating)}</user_rating>"
            f"<user_read_at>{expected_date}</user_read_at>"
            f"{isbn_tags}"
            "</item>"
            "<item>"
            "<title>Kindle Only Entry</title>"
            "<author_name>Store Author</author_name>"
            "<user_rating>3</user_rating>"
            "<user_read_at>2025/06/05</user_read_at>"
            "<isbn>B001234567</isbn>"
            "</item>"
            "<item>"
            "<title>Converted Ten Entry</title>"
            "<author_name>Ten Author</author_name>"
            "<user_rating>4</user_rating>"
            "<user_read_at>2025/06/06</user_read_at>"
            "<isbn>0593135202</isbn>"
            "</item>"
            "</channel></rss>"
        ).encode("utf-8")

        async def fake_rss(url: str, payload: bytes = rss_payload, **kwargs):
            return payload, "application/rss+xml"

        monkeypatch.setattr(ingestion, "fetch_bytes", fake_rss)
        assert asyncio.run(import_goodreads_rss(rss_url)) == 3

        with connect() as con:
            current = dict(
                con.execute("SELECT * FROM reads WHERE id=?", (read_id,)).fetchone()
            )
            meta_count = con.execute(
                "SELECT COUNT(*) FROM read_metadata WHERE read_id=?", (read_id,)
            ).fetchone()[0]
            prov_count = con.execute(
                "SELECT COUNT(*) FROM metadata_field_provenance "
                "WHERE entity_type='read' AND entity_id=?",
                (read_id,),
            ).fetchone()[0]
            kindle_isbn = con.execute(
                "SELECT isbn FROM reads WHERE title='Kindle Only Entry'"
            ).fetchone()[0]
            converted_isbn = con.execute(
                "SELECT isbn FROM reads WHERE title='Converted Ten Entry'"
            ).fetchone()[0]

        assert current["isbn"] == "9780060853983"
        assert current["additional_authors"] == "Terry Pratchett"
        assert current["openlibrary_work_id"] == "/works/OL262458W"
        assert current["openlibrary_lookup_attempted_at"] == attempted_at
        assert current["rating"] == expected_rating
        assert current["read_at"] == expected_date
        assert meta_count == 1
        assert prov_count == 1
        assert kindle_isbn is None
        assert converted_isbn == "9780593135204"

    # Explicit changed valid 13-digit <isbn13> updates reads.isbn and resets work linkage.
    explicit_change_payload = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Good Omens</title>
        <author_name>Neil Gaiman</author_name>
        <user_rating>5</user_rating>
        <user_read_at>2025/06/10</user_read_at>
        <isbn13>9780060853976</isbn13>
      </item>
    </channel></rss>"""

    async def fake_explicit_change(url: str, **kwargs):
        return explicit_change_payload, "application/rss+xml"

    monkeypatch.setattr(ingestion, "fetch_bytes", fake_explicit_change)
    assert asyncio.run(import_goodreads_rss(rss_url)) == 1
    with connect() as con:
        updated = dict(
            con.execute("SELECT * FROM reads WHERE id=?", (read_id,)).fetchone()
        )
        meta_after_change = con.execute(
            "SELECT COUNT(*) FROM read_metadata WHERE read_id=?", (read_id,)
        ).fetchone()[0]
    assert updated["isbn"] == "9780060853976"
    assert updated["openlibrary_work_id"] == ""
    assert meta_after_change == 0


def test_goodreads_companion_shelves_canonicalize_isbn10_and_preserve_existing_isbn_over_asin(
    tmp_path: Path, monkeypatch
) -> None:
    db_path = tmp_path / "goodreads_companion_shelf_isbn.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)

    shelf_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Shelf ISBN10 Book</title>
        <author_name>Shelf Author</author_name>
        <isbn>0593135202</isbn>
      </item>
      <item>
        <title>Shelf ASIN Book</title>
        <author_name>Shelf Author</author_name>
        <isbn>B082BHJMFF</isbn>
      </item>
    </channel></rss>"""
    parsed_shelf = _parse_goodreads_shelf_rows("to-read", shelf_xml)
    assert [(row[1], row[3]) for row in parsed_shelf] == [
        ("Shelf ISBN10 Book", "9780593135204"),
        ("Shelf ASIN Book", None),
    ]

    with transaction() as con:
        con.execute(
            "INSERT INTO goodreads_shelf_items("
            "shelf, source, title, author, isbn, openlibrary_work_id"
            ") VALUES('currently-reading', 'goodreads_rss', 'Hyperion', 'Dan Simmons', "
            "'9780553283686', '/works/OL1963268W')"
        )

    to_read_asin_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Hyperion</title>
        <author_name>Dan Simmons</author_name>
        <isbn>B000XUBFE2</isbn>
      </item>
    </channel></rss>"""
    empty_reading_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel></channel></rss>"""

    async def fake_shelf_fetch(url: str, **kwargs):
        if "shelf=to-read" in url:
            return to_read_asin_xml, "application/rss+xml"
        return empty_reading_xml, "application/rss+xml"

    monkeypatch.setattr(ingestion, "fetch_bytes", fake_shelf_fetch)
    counts = asyncio.run(
        import_goodreads_shelves(
            "https://www.goodreads.com/review/list_rss/12345?key=secret&shelf=read"
        )
    )
    assert counts == {"to-read": 1, "currently-reading": 0}
    with connect() as con:
        hyperion_row = dict(
            con.execute(
                "SELECT shelf, isbn, openlibrary_work_id FROM goodreads_shelf_items "
                "WHERE title='Hyperion'"
            ).fetchone()
        )
    assert hyperion_row == {
        "shelf": "to-read",
        "isbn": "9780553283686",
        "openlibrary_work_id": "/works/OL1963268W",
    }


def test_series_suffixed_goodreads_rss_reconciles_reads_partial_dates_shelves_and_outcomes(
    tmp_path: Path, monkeypatch
) -> None:
    from afterword_engine.decision_evidence import archive_served_exposures

    db_path = tmp_path / "series_goodreads_rss_reconcile.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)

    # Seed StoryGraph partial-date read (#411 compatibility) and Goodreads CSV read.
    storygraph_csv = (
        "Title,Authors,Contributors,ISBN/UID,Read Status,Last Date Read,Dates Read,Star Rating\n"
        "Piranesi,Susanna Clarke,,9781635575637,read,2025/05,,4.5\n"
        "The Left Hand of Darkness,Ursula K. Le Guin,,9780441478125,read,2024,,4.0\n"
    ).encode("utf-8")
    assert import_csv(storygraph_csv)["imported"] == 2

    with transaction() as con:
        con.executemany(
            "INSERT INTO goodreads_shelf_items(shelf, source, title, author, isbn) "
            "VALUES(?, ?, ?, ?, ?)",
            [
                ("to-read", "goodreads_rss", "Piranesi", "Susanna Clarke", "9781635575637"),
                (
                    "currently-reading",
                    "goodreads_csv",
                    "The Tombs of Atuan",
                    "Ursula K. Le Guin",
                    None,
                ),
                (
                    "to-read",
                    "goodreads_rss",
                    "Dune (Dune Chronicles, #1)",
                    "Frank Herbert",
                    "9780441172719",
                ),
                (
                    "to-read",
                    "storygraph_csv",
                    "Dune (Dune Chronicles, #1)",
                    "Frank Herbert",
                    "9780441172719",
                ),
                (
                    "currently-reading",
                    "bookwyrm_csv",
                    "Ancillary Justice",
                    "Ann Leckie",
                    "9780316246620",
                ),
            ],
        )
        con.execute(
            "INSERT OR IGNORE INTO sources(id, name, url, kind, enabled) "
            "VALUES(999, 'Feed', 'https://example.com/feed.xml', 'rss', 1)"
        )
        con.execute(
            "INSERT INTO candidates(id, source_id, title, author, isbn13, status, normalized_key) "
            "VALUES(501, 999, 'Dune', 'Frank Herbert', '9780441172719', 'recommended', 'dune|frank herbert')"
        )
        con.execute(
            "INSERT INTO recommendation_runs(id, policy, policy_version, candidate_count) "
            "VALUES('run-dune-promo', 'default', 'v1', 1)"
        )
        con.execute(
            "INSERT INTO recommendation_impressions("
            "run_id, candidate_id, rank, score, propensity, presented_at"
            ") VALUES('run-dune-promo', 501, 1, 91.0, 1.0, '2026-01-15T00:00:00Z')"
        )
        archive_served_exposures(
            con,
            run_id="run-dune-promo",
            recommendations=[
                {
                    "id": 501,
                    "source_id": 999,
                    "title": "Dune",
                    "author": "Frank Herbert",
                    "isbn13": "9780441172719",
                    "score": 91.0,
                    "explanation": ["On your Goodreads to-read shelf"],
                }
            ],
            presented_at="2026-01-15T00:00:00Z",
            identity_hashes={501: hashlib.sha256(b"dune-501").hexdigest()},
        )

    goodreads_rss_payload = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Piranesi (Halls, #1)</title>
        <author_name>Susanna Clarke</author_name>
        <user_rating>0</user_rating>
        <user_read_at></user_read_at>
        <isbn>B082BHJMFF</isbn>
      </item>
      <item>
        <title>The Left Hand of Darkness (Hainish Cycle, #4)</title>
        <author_name>Ursula K. Le Guin</author_name>
        <user_rating>5</user_rating>
        <user_read_at></user_read_at>
        <isbn>0441478123</isbn>
      </item>
      <item>
        <title>The Tombs of Atuan (Earthsea Cycle, #2)</title>
        <author_name>Ursula K. Le Guin</author_name>
        <user_rating>5</user_rating>
        <user_read_at>2026/02/02</user_read_at>
      </item>
      <item>
        <title>Dune</title>
        <author_name>Frank Herbert</author_name>
        <user_rating>4</user_rating>
        <user_read_at>2026/01/20</user_read_at>
        <isbn>0441013597</isbn>
      </item>
      <item>
        <title>Dune (Dune Chronicles, #1)</title>
        <author_name>Frank Herbert</author_name>
        <user_rating>5</user_rating>
        <user_read_at>2026/02/03</user_read_at>
        <isbn13>9780441172719</isbn13>
      </item>
    </channel></rss>"""

    async def fake_gr_rss(url: str, **kwargs):
        return goodreads_rss_payload, "application/rss+xml"

    monkeypatch.setattr(ingestion, "fetch_bytes", fake_gr_rss)
    assert (
        asyncio.run(
            import_goodreads_rss(
                "https://www.goodreads.com/review/list_rss/12345?key=secret&shelf=read"
            )
        )
        == 4
    )

    with connect() as con:
        reads_rows = [
            tuple(r)
            for r in con.execute(
                "SELECT title, author, rating, read_at, isbn FROM reads ORDER BY title"
            ).fetchall()
        ]
        remaining_shelves = [
            tuple(r)
            for r in con.execute(
                "SELECT shelf, source, title, author FROM goodreads_shelf_items "
                "ORDER BY source, title"
            ).fetchall()
        ]
        run_exists = con.execute(
            "SELECT COUNT(*) FROM recommendation_runs WHERE id='run-dune-promo'"
        ).fetchone()[0]
        event_rows = [
            tuple(r)
            for r in con.execute(
                "SELECT run_id, candidate_id, event_type, value FROM recommendation_events"
            ).fetchall()
        ]
        outcome_rows = [
            tuple(r)
            for r in con.execute(
                "SELECT label, label_kind FROM recommendation_outcomes"
            ).fetchall()
        ]

    assert reads_rows == [
        ("Dune", "Frank Herbert", 5.0, "2026/02/03", "9780441172719"),
        ("Piranesi", "Susanna Clarke", 4.5, "2025/05", "9781635575637"),
        ("The Left Hand of Darkness", "Ursula K. Le Guin", 5.0, "2024", "9780441478125"),
        ("The Tombs of Atuan (Earthsea Cycle, #2)", "Ursula K. Le Guin", 5.0, "2026/02/02", None),
    ]
    assert remaining_shelves == [
        ("currently-reading", "bookwyrm_csv", "Ancillary Justice", "Ann Leckie"),
        ("to-read", "storygraph_csv", "Dune (Dune Chronicles, #1)", "Frank Herbert"),
    ]
    assert run_exists == 1
    assert event_rows == [("run-dune-promo", 501, "read", 5.0)]
    assert outcome_rows == [(1.0, "rating_positive")]


def test_goodreads_rss_sync_handles_redirects_and_worker_thread_execution(
    tmp_path: Path, monkeypatch
) -> None:
    db_path = tmp_path / "goodreads_rss_redirect_worker.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )

    read_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Project Hail Mary (Hail Mary, #1)</title>
        <author_name>Andy Weir</author_name>
        <user_rating>5</user_rating>
        <user_read_at>2026/03/01</user_read_at>
        <isbn>0593135202</isbn>
      </item>
    </channel></rss>"""
    to_read_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Artemis</title>
        <author_name>Andy Weir</author_name>
        <isbn>B06Y55SB48</isbn>
      </item>
    </channel></rss>"""

    seen_urls: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        shelf = request.url.params.get("shelf")
        seen_urls.append(f"{request.url.scheme}://{request.headers.get('Host')}{request.url.path}?shelf={shelf}")
        if request.url.scheme == "http":
            https_location = f"https://www.goodreads.com{request.url.path}?key=secret&shelf={shelf}"
            return httpx.Response(301, headers={"location": https_location})
        if shelf == "read":
            return httpx.Response(200, content=read_xml, headers={"content-type": "application/rss+xml"})
        if shelf == "to-read":
            return httpx.Response(200, content=to_read_xml, headers={"content-type": "application/rss+xml"})
        return httpx.Response(404, content=b"Not Found", headers={"content-type": "text/plain"})

    monkeypatch.setattr(
        ingestion,
        "_source_client",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            timeout=settings.source_timeout_seconds,
            follow_redirects=False,
            trust_env=False,
        ),
    )

    sync_result = asyncio.run(
        main._sync_goodreads_rss(
            "http://goodreads.com/review/list_rss/12345?key=secret&shelf=read"
        )
    )
    assert sync_result["imported"] == 1
    assert sync_result["shelves"] == {"to-read": 1, "currently-reading": 0}
    assert any(u.startswith("https://www.goodreads.com/") for u in seen_urls)

    # Verify synchronous worker-callable boundary (#419 compatibility).
    worker_rss = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Project Hail Mary</title>
        <author_name>Andy Weir</author_name>
        <user_rating>5</user_rating>
        <user_read_at>2026/03/02</user_read_at>
        <isbn>B08FHBV4ZX</isbn>
      </item>
    </channel></rss>"""
    with ThreadPoolExecutor(max_workers=1) as pool:
        parsed_shelf = pool.submit(_parse_goodreads_shelf_rows, "to-read", to_read_xml).result()
        worker_count = pool.submit(_apply_goodreads_read_rss, worker_rss).result()

    assert parsed_shelf == [("to-read", "Artemis", "Andy Weir", None, None)]
    assert worker_count == 1

    with connect() as con:
        reads = [
            tuple(r)
            for r in con.execute(
                "SELECT title, author, rating, read_at, isbn FROM reads"
            ).fetchall()
        ]
        shelves = [
            tuple(r)
            for r in con.execute(
                "SELECT shelf, title, isbn FROM goodreads_shelf_items"
            ).fetchall()
        ]
    assert reads == [
        ("Project Hail Mary (Hail Mary, #1)", "Andy Weir", 5.0, "2026/03/02", "9780593135204")
    ]
    assert shelves == [("to-read", "Artemis", None)]


def _widget_book(title: str, author: str, stars: str | None) -> str:
    rating = f'<span class=\\"staticStars\\" title=\\"{stars}\\"><\\/span>' if stars else ""
    return (
        '<div class=\\"gr_custom_each_container_\\">\\n'
        f'<div class=\\"gr_custom_rating_\\">{rating}<\\/div>'
        f'<div class=\\"gr_custom_title_\\"><a href=\\"#\\">{title}<\\/a><\\/div>'
        f'<div class=\\"gr_custom_author_\\">by <a href=\\"#\\">{author}<\\/a><\\/div>'
        "<\\/div>\\n"
    )


def test_retired_goodreads_rss_falls_back_to_public_widget(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr(settings, "db", str(tmp_path / "goodreads_widget.db"))
    initialize(seed_demo=False)
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source) "
            "VALUES('Kept Date','A. Writer',3,'2026/01/02','goodreads_csv')"
        )
    books = (
        _widget_book("Kept Date", "A. Writer", None)
        + _widget_book("A Family\\'s Search &amp; Truth", "B. Writer", "it was amazing")
        + _widget_book("Not Yet Rated", "C. Writer", None)
    )
    widget = f"var widget_code = '{books}'\nvar widget_div = document.getElementById('x')"
    requested: list[httpx.URL] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(request.url)
        if request.url.path.startswith("/review/custom_widget/"):
            return httpx.Response(
                200, text=widget, headers={"content-type": "text/javascript"}
            )
        return httpx.Response(404, text="Page not found")

    monkeypatch.setattr(
        ingestion,
        "_source_client",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(handler), follow_redirects=False, trust_env=False
        ),
    )
    url = "https://www.goodreads.com/review/list_rss/12345?key=secret&shelf=read"
    # A nightly repeat must not duplicate rows.
    for _ in range(2):
        assert asyncio.run(main._sync_goodreads_rss(url))["imported"] == 3
    widget_requests = [u for u in requested if "custom_widget" in u.path]
    assert widget_requests and all("key" not in u.params for u in widget_requests)
    with connect() as con:
        reads = [
            tuple(row)
            for row in con.execute("SELECT title,rating,read_at FROM reads ORDER BY id")
        ]
    assert reads == [
        ("Kept Date", 3, "2026/01/02"),
        ("A Family's Search & Truth", 5, None),
        ("Not Yet Rated", None, None),
    ]

    # Changed markup or a private shelf is a failure, not an empty success.
    widget = "var widget_code = '<div>Sign in<\\/div>'"
    with pytest.raises(ValueError, match="no books"):
        asyncio.run(main._sync_goodreads_rss(url))
    with connect() as con:
        status = con.execute(
            "SELECT value FROM settings WHERE key='goodreads_rss_last_status'"
        ).fetchone()[0]
    assert status == "failed"


@pytest.mark.parametrize("status_code", [404, 410])
def test_retired_goodreads_rss_preserves_shelves_hidden_candidates_and_records_warning(
    tmp_path: Path, monkeypatch, status_code: int
) -> None:
    from afterword_engine.quality import normalize_key

    monkeypatch.setattr(settings, "db", str(tmp_path / f"goodreads_retired_{status_code}.db"))
    initialize(seed_demo=False)
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )

    with transaction() as con:
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf, source, title, author) "
            "VALUES('currently-reading', 'goodreads_rss', 'Hyperion', 'Dan Simmons')"
        )
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf, source, title, author) "
            "VALUES('to-read', 'goodreads_rss', 'Piranesi', 'Susanna Clarke')"
        )
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf, source, title, author) "
            "VALUES('to-read', 'goodreads_csv', 'The Left Hand of Darkness', 'Ursula K. Le Guin')"
        )
        con.execute(
            "INSERT OR IGNORE INTO sources(id, name, url, kind, enabled) "
            "VALUES(901, 'Curated Feed', 'https://example.com/feed', 'rss', 1)"
        )
        con.execute(
            "INSERT INTO candidates(id, source_id, title, author, status, normalized_key) "
            "VALUES(201, 901, 'Hyperion', 'Dan Simmons', 'hidden', ?)",
            (normalize_key("Hyperion", "Dan Simmons"),),
        )

    widget = (
        f"var widget_code = '{_widget_book('Dune', 'Frank Herbert', 'it was amazing')}'\n"
        "var widget_div = document.getElementById('x')"
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.startswith("/review/custom_widget/"):
            return httpx.Response(
                200, text=widget, headers={"content-type": "text/javascript"}
            )
        return httpx.Response(status_code, text="Gone" if status_code == 410 else "Not Found")

    monkeypatch.setattr(
        ingestion,
        "_source_client",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(handler), follow_redirects=False, trust_env=False
        ),
    )

    url = "https://www.goodreads.com/review/list_rss/12345?key=secret&shelf=read"
    result = asyncio.run(main._sync_goodreads_rss(url))
    assert result["imported"] == 1
    assert result["shelves"] == {"to-read": 0, "currently-reading": 0}

    with connect() as con:
        shelf_rows = [
            tuple(row)
            for row in con.execute(
                "SELECT shelf, source, title, author FROM goodreads_shelf_items "
                "ORDER BY shelf, source, title"
            ).fetchall()
        ]
        candidate_status = con.execute(
            "SELECT status FROM candidates WHERE id=201"
        ).fetchone()[0]
        sync_settings = dict(
            con.execute(
                "SELECT key, value FROM settings "
                "WHERE key IN ('goodreads_rss_last_status', 'goodreads_rss_last_error')"
            ).fetchall()
        )

    assert shelf_rows == [
        ("currently-reading", "goodreads_rss", "Hyperion", "Dan Simmons"),
        ("to-read", "goodreads_csv", "The Left Hand of Darkness", "Ursula K. Le Guin"),
        ("to-read", "goodreads_rss", "Piranesi", "Susanna Clarke"),
    ]
    assert candidate_status == "hidden"
    assert sync_settings["goodreads_rss_last_status"] == "succeeded"
    warning = sync_settings["goodreads_rss_last_error"]
    assert "retired" in warning.casefold()
    assert "to-read" in warning
    assert "currently-reading" in warning
    assert "csv" in warning.casefold()
    # CSV imports keep RSS rows, so the advice must name the action that clears them.
    assert "Remove saved feed" in warning


@pytest.mark.parametrize("status_code", [401, 403])
def test_goodreads_private_shelf_401_403_still_clears_stale_rss_rows(
    tmp_path: Path, monkeypatch, status_code: int
) -> None:
    from afterword_engine.quality import normalize_key

    monkeypatch.setattr(settings, "db", str(tmp_path / f"goodreads_private_{status_code}.db"))
    initialize(seed_demo=False)
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )

    with transaction() as con:
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf, source, title, author) "
            "VALUES('currently-reading', 'goodreads_rss', 'Hyperion', 'Dan Simmons')"
        )
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf, source, title, author) "
            "VALUES('to-read', 'goodreads_csv', 'The Left Hand of Darkness', 'Ursula K. Le Guin')"
        )
        con.execute(
            "INSERT OR IGNORE INTO sources(id, name, url, kind, enabled) "
            "VALUES(901, 'Curated Feed', 'https://example.com/feed', 'rss', 1)"
        )
        con.execute(
            "INSERT INTO candidates(id, source_id, title, author, status, normalized_key) "
            "VALUES(201, 901, 'Hyperion', 'Dan Simmons', 'hidden', ?)",
            (normalize_key("Hyperion", "Dan Simmons"),),
        )

    read_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Dune</title>
        <author_name>Frank Herbert</author_name>
        <user_rating>5</user_rating>
      </item>
    </channel></rss>"""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("shelf") == "read":
            return httpx.Response(
                200, content=read_xml, headers={"content-type": "application/rss+xml"}
            )
        return httpx.Response(status_code, text="Access denied")

    def make_client() -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=httpx.MockTransport(handler), follow_redirects=False, trust_env=False
        )

    monkeypatch.setattr(ingestion, "_source_client", make_client)
    url = "https://www.goodreads.com/review/list_rss/12345?key=secret&shelf=read"

    async def check_direct_fetch() -> str | list | None:
        async with make_client() as client:
            return await ingestion._fetch_goodreads_shelf(url, "currently-reading", client)

    assert asyncio.run(check_direct_fetch()) == ingestion._PRIVATE_GOODREADS_SHELF

    result = asyncio.run(main._sync_goodreads_rss(url))
    assert result["imported"] == 1
    assert result["shelves"] == {"to-read": 0, "currently-reading": 0}

    with connect() as con:
        shelf_rows = [
            tuple(row)
            for row in con.execute(
                "SELECT shelf, source, title FROM goodreads_shelf_items ORDER BY shelf, source"
            ).fetchall()
        ]
        candidate_status = con.execute(
            "SELECT status FROM candidates WHERE id=201"
        ).fetchone()[0]
        sync_settings = dict(
            con.execute(
                "SELECT key, value FROM settings "
                "WHERE key IN ('goodreads_rss_last_status', 'goodreads_rss_last_error')"
            ).fetchall()
        )

    assert shelf_rows == [("to-read", "goodreads_csv", "The Left Hand of Darkness")]
    assert candidate_status == "new"
    assert sync_settings == {
        "goodreads_rss_last_status": "succeeded",
        "goodreads_rss_last_error": "",
    }

