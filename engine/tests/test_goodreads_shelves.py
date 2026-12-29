import asyncio
from pathlib import Path
import socket
import sqlite3
import sys

from fastapi.testclient import TestClient
import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from auth_helpers import authenticated_headers
from afterword_engine import database as db_module
from afterword_engine import ingestion
from afterword_engine.config import settings
from afterword_engine.database import (
    MIGRATIONS,
    _execute_migration_script,
    initialize,
    normalize_key,
)
from afterword_engine.ingestion import (
    goodreads_shelf_rss_url,
    import_goodreads_csv,
    import_goodreads_rss,
    import_goodreads_shelves,
    validate_goodreads_rss_url,
)
from afterword_engine.main import app
from afterword_engine.scoring import score_all
from afterword_engine.secrets import seal
from afterword_engine.tenancy import profile_scope


def test_goodreads_shelf_rss_url_rewrites_shelf_param() -> None:
    read_url = "https://www.goodreads.com/review/list_rss/12345?key=secret&shelf=read"
    assert (
        goodreads_shelf_rss_url(read_url, "to-read")
        == "https://www.goodreads.com/review/list_rss/12345?key=secret&shelf=to-read"
    )
    assert (
        goodreads_shelf_rss_url(read_url, "currently-reading")
        == "https://www.goodreads.com/review/list_rss/12345?key=secret&shelf=currently-reading"
    )


def test_goodreads_read_feed_uses_only_the_read_shelf() -> None:
    url = "https://www.goodreads.com/review/list_rss/12345?key=secret"
    assert validate_goodreads_rss_url(url) == f"{url}&shelf=read"
    with pytest.raises(ValueError, match="read shelf"):
        validate_goodreads_rss_url(f"{url}&shelf=read&shelf=to-read")


def test_import_goodreads_shelves_stores_separately_from_reads(tmp_path: Path, monkeypatch) -> None:
    db_path = tmp_path / "shelves.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)

    to_read_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Project Hail Mary</title>
        <author_name>Andy Weir</author_name>
        <isbn13>9780593135204</isbn13>
      </item>
    </channel></rss>"""
    reading_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Piranesi</title>
        <author_name>Susanna Clarke</author_name>
      </item>
    </channel></rss>"""

    async def fake_fetch_bytes(url: str, **kwargs):
        if "shelf=to-read" in url:
            return to_read_xml, "application/xml"
        if "shelf=currently-reading" in url:
            return reading_xml, "application/xml"
        raise AssertionError(f"Unexpected url: {url}")

    monkeypatch.setattr("afterword_engine.ingestion.fetch_bytes", fake_fetch_bytes)

    counts = asyncio.run(
        import_goodreads_shelves("https://www.goodreads.com/review/list_rss/12345?key=secret&shelf=read")
    )
    assert counts == {"to-read": 1, "currently-reading": 1}

    con = sqlite3.connect(db_path)
    try:
        reads_count = con.execute("SELECT COUNT(*) FROM reads").fetchone()[0]
        shelf_rows = con.execute(
            "SELECT shelf, source, title, author FROM goodreads_shelf_items ORDER BY shelf"
        ).fetchall()
    finally:
        con.close()

    assert reads_count == 0
    assert shelf_rows == [
        ("currently-reading", "goodreads_rss", "Piranesi", "Susanna Clarke"),
        ("to-read", "goodreads_rss", "Project Hail Mary", "Andy Weir"),
    ]


def test_score_all_hides_currently_reading_and_boosts_to_read(tmp_path: Path, monkeypatch) -> None:
    from afterword_engine.scoring import score_all

    db_path = tmp_path / "score_shelves.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)

    con = sqlite3.connect(db_path)
    try:
        con.execute(
            "INSERT OR IGNORE INTO sources(id, name, url, kind, enabled) "
            "VALUES(999, 'List', 'https://example.com', 'rss', 1)"
        )
        con.execute(
            "INSERT INTO reads(title, author, rating, source) "
            "VALUES('The Martian', 'Andy Weir', 5, 'goodreads_rss')"
        )
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf, title, author) "
            "VALUES('to-read', 'Project Hail Mary', 'Andy Weir')"
        )
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf, title, author) "
            "VALUES('currently-reading', 'Piranesi', 'Susanna Clarke')"
        )
        for cid, title, author in [
            (10, "Project Hail Mary", "Andy Weir"),
            (11, "Piranesi", "Susanna Clarke"),
        ]:
            con.execute(
                "INSERT INTO candidates(id, source_id, title, author, status, normalized_key) "
                "VALUES(?, 999, ?, ?, 'new', ?)",
                (cid, title, author, f"{title.lower()}|{author.lower()}"),
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted', metadata_confidence=1.0 "
                "WHERE candidate_id=?",
                (cid,),
            )
        con.commit()
    finally:
        con.close()

    asyncio.run(score_all())

    con = sqlite3.connect(db_path)
    try:
        rows = con.execute(
            "SELECT id, status, explanation FROM candidates WHERE id IN (10, 11) ORDER BY id"
        ).fetchall()
    finally:
        con.close()

    assert rows[0][1] == "recommended"
    assert "On your Goodreads to-read shelf" in rows[0][2]
    assert rows[1][1] == "hidden"


def test_import_goodreads_csv_populates_and_clears_shelf_items(tmp_path: Path, monkeypatch) -> None:
    from afterword_engine.ingestion import import_goodreads_csv

    db_path = tmp_path / "csv_shelves.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)

    csv_data = (
        "Title,Author,My Rating,Date Read,Date Added,Exclusive Shelf,ISBN13\n"
        "Project Hail Mary,Andy Weir,0,,2026/01/10,to-read,=\"9780593135204\"\n"
        "Piranesi,Susanna Clarke,0,,2026/02/01,currently-reading,=\"9781635575637\"\n"
        "The Martian,Andy Weir,5,2025/05/01,2025/04/01,read,=\"9780804139021\"\n"
    ).encode("utf-8")

    count = import_goodreads_csv(csv_data)
    assert count == 1

    con = sqlite3.connect(db_path)
    try:
        shelves = con.execute(
            "SELECT shelf, title, author, isbn FROM goodreads_shelf_items ORDER BY shelf"
        ).fetchall()
    finally:
        con.close()

    assert shelves == [
        ("currently-reading", "Piranesi", "Susanna Clarke", "9781635575637"),
        ("to-read", "Project Hail Mary", "Andy Weir", "9780593135204"),
    ]


def test_goodreads_imports_delete_matching_items_from_both_shelves_using_title_author_index(
    tmp_path: Path, monkeypatch
) -> None:
    from afterword_engine import ingestion
    from afterword_engine.ingestion import import_goodreads_csv, import_goodreads_rss

    db_path = tmp_path / "shelf_delete_index.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)

    con = sqlite3.connect(db_path)
    try:
        plan_details = [
            row[3]
            for row in con.execute(
                "EXPLAIN QUERY PLAN DELETE FROM goodreads_shelf_items WHERE title=? AND author=?",
                ("Project Hail Mary", "Andy Weir"),
            ).fetchall()
        ]
        shelf_plan_details = [
            row[3]
            for row in con.execute(
                "EXPLAIN QUERY PLAN DELETE FROM goodreads_shelf_items WHERE shelf=?",
                ("to-read",),
            ).fetchall()
        ]
        con.executemany(
            "INSERT INTO goodreads_shelf_items(shelf, source, title, author, isbn) VALUES(?, ?, ?, ?, ?)",
            [
                ("to-read", "goodreads_csv", "Project Hail Mary", "Andy Weir", "9780593135204"),
                ("currently-reading", "goodreads_rss", "Project Hail Mary", "Andy Weir", "9780593135204"),
                ("to-read", "goodreads_csv", "project hail mary", "Andy Weir", None),
                ("to-read", "goodreads_csv", "Piranesi", "Susanna Clarke", "9781635575637"),
                ("currently-reading", "goodreads_rss", "Piranesi", "Susanna Clarke", "9781635575637"),
                ("to-read", "goodreads_csv", "Dune", "Frank Herbert", "9780441172719"),
            ],
        )
        con.commit()
    finally:
        con.close()

    assert any(
        "SEARCH goodreads_shelf_items USING INDEX idx_goodreads_shelf_items_title_author" in detail
        for detail in plan_details
    )
    assert any(
        "SEARCH goodreads_shelf_items USING INDEX idx_goodreads_shelf_items_shelf" in detail
        for detail in shelf_plan_details
    )

    csv_promotion = (
        "Title,Author,My Rating,Date Read,Date Added,ISBN13\n"
        "Project Hail Mary,Andy Weir,5,2026/03/10,2026/01/10,=\"9780593135204\"\n"
    ).encode("utf-8")
    assert import_goodreads_csv(csv_promotion) == 1

    rss_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Piranesi</title>
        <author_name>Susanna Clarke</author_name>
        <user_rating>5</user_rating>
        <user_read_at>2026/03/15</user_read_at>
        <isbn13>9781635575637</isbn13>
      </item>
    </channel></rss>"""

    async def fake_fetch_bytes(url: str, **kwargs):
        return rss_xml, "application/rss+xml"

    monkeypatch.setattr(ingestion, "fetch_bytes", fake_fetch_bytes)
    assert (
        asyncio.run(
            import_goodreads_rss("https://www.goodreads.com/review/list_rss/12345?key=secret&shelf=read")
        )
        == 1
    )

    con = sqlite3.connect(db_path)
    try:
        remaining = con.execute(
            "SELECT shelf, title, author FROM goodreads_shelf_items ORDER BY title, shelf"
        ).fetchall()
    finally:
        con.close()

    # AsymmetricIdentityLookup deletes promoted read variants (including case/edition variants)
    # across both to-read and currently-reading shelves while keeping unrelated shelf items.
    assert remaining == [
        ("to-read", "Dune", "Frank Herbert"),
    ]

    # Cross-shelf RSS moves preserve ISBN, added_at, additional_authors, and work ID
    # when moving from currently-reading to to-read (per-shelf delete+upsert order),
    # and subsequent read promotion clears the moved RSS shelf item.
    con = sqlite3.connect(db_path)
    try:
        con.execute(
            "INSERT INTO goodreads_shelf_items("
            "shelf, source, title, author, additional_authors, isbn, openlibrary_work_id, added_at"
            ") VALUES(?, 'goodreads_rss', ?, ?, ?, ?, ?, ?)",
            (
                "currently-reading",
                "Hyperion",
                "Dan Simmons",
                "Coauthor Keep",
                "9780553283686",
                "/works/OL1963268W",
                "2026/01/05",
            ),
        )
        con.execute(
            "INSERT INTO goodreads_shelf_items("
            "shelf, source, title, author, isbn, added_at"
            ") VALUES('to-read', 'goodreads_rss', 'Neuromancer', 'William Gibson', '9780441569595', '2026/01/06')"
        )
        con.commit()
    finally:
        con.close()

    moved_to_read_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Hyperion</title>
        <author_name>Dan Simmons</author_name>
      </item>
    </channel></rss>"""
    moved_reading_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Neuromancer</title>
        <author_name>William Gibson</author_name>
      </item>
    </channel></rss>"""

    async def fake_move_fetch_bytes(url: str, **kwargs):
        if "shelf=to-read" in url:
            return moved_to_read_xml, "application/rss+xml"
        if "shelf=currently-reading" in url:
            return moved_reading_xml, "application/rss+xml"
        raise AssertionError(f"Unexpected url: {url}")

    monkeypatch.setattr(ingestion, "fetch_bytes", fake_move_fetch_bytes)
    assert asyncio.run(
        import_goodreads_shelves("https://www.goodreads.com/review/list_rss/12345?key=secret&shelf=read")
    ) == {"to-read": 1, "currently-reading": 1}

    con = sqlite3.connect(db_path)
    try:
        moved_rss_rows = con.execute(
            "SELECT shelf, title, additional_authors, isbn, openlibrary_work_id, added_at "
            "FROM goodreads_shelf_items WHERE source='goodreads_rss' ORDER BY title"
        ).fetchall()
    finally:
        con.close()

    assert moved_rss_rows == [
        (
            "to-read",
            "Hyperion",
            "Coauthor Keep",
            "9780553283686",
            "/works/OL1963268W",
            "2026/01/05",
        ),
        ("currently-reading", "Neuromancer", "", None, None, None),
    ]

    promote_hyperion_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Hyperion</title>
        <author_name>Dan Simmons</author_name>
        <user_rating>5</user_rating>
        <user_read_at>2026/03/20</user_read_at>
      </item>
    </channel></rss>"""

    async def fake_promote_hyperion_fetch(url: str, **kwargs):
        return promote_hyperion_xml, "application/rss+xml"

    monkeypatch.setattr(ingestion, "fetch_bytes", fake_promote_hyperion_fetch)
    assert (
        asyncio.run(
            import_goodreads_rss("https://www.goodreads.com/review/list_rss/12345?key=secret&shelf=read")
        )
        == 1
    )

    con = sqlite3.connect(db_path)
    try:
        after_rss_promotion = con.execute(
            "SELECT shelf, source, title FROM goodreads_shelf_items ORDER BY source, title"
        ).fetchall()
    finally:
        con.close()

    assert after_rss_promotion == [
        ("to-read", "goodreads_csv", "Dune"),
        ("currently-reading", "goodreads_rss", "Neuromancer"),
    ]


def test_import_goodreads_shelves_shares_client_fetches_concurrently_and_writes_in_order(
    tmp_path: Path, monkeypatch
) -> None:
    db_path = tmp_path / "concurrent_shelves.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)

    to_read_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Project Hail Mary</title>
        <author_name>Andy Weir</author_name>
      </item>
    </channel></rss>"""
    reading_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Piranesi</title>
        <author_name>Susanna Clarke</author_name>
      </item>
    </channel></rss>"""

    created_clients: list[httpx.AsyncClient] = []
    seen_clients: list[httpx.AsyncClient | None] = []
    in_flight = 0
    max_in_flight = 0
    original_source_client = ingestion._source_client

    def tracking_source_client() -> httpx.AsyncClient:
        client = original_source_client()
        created_clients.append(client)
        return client

    async def fake_fetch_bytes(url: str, allow_goodreads_http: bool = False, client=None):
        nonlocal in_flight, max_in_flight
        seen_clients.append(client)
        in_flight += 1
        max_in_flight = max(max_in_flight, in_flight)
        try:
            if "shelf=to-read" in url:
                # Finish after currently-reading so rowid order verifies deterministic SQLite writes.
                await asyncio.sleep(0.06)
                return to_read_xml, "application/xml"
            if "shelf=currently-reading" in url:
                await asyncio.sleep(0.02)
                return reading_xml, "application/xml"
            raise AssertionError(f"Unexpected url: {url}")
        finally:
            in_flight -= 1

    monkeypatch.setattr(ingestion, "_source_client", tracking_source_client)
    monkeypatch.setattr(ingestion, "fetch_bytes", fake_fetch_bytes)

    counts = asyncio.run(
        import_goodreads_shelves("https://www.goodreads.com/review/list_rss/12345?key=secret&shelf=read")
    )
    assert counts == {"to-read": 1, "currently-reading": 1}
    assert len(created_clients) == 1
    assert seen_clients == [created_clients[0], created_clients[0]]
    assert max_in_flight == 2

    con = sqlite3.connect(db_path)
    try:
        ordered_shelves = [
            shelf
            for (shelf,) in con.execute(
                "SELECT shelf FROM goodreads_shelf_items ORDER BY id ASC"
            ).fetchall()
        ]
    finally:
        con.close()

    assert ordered_shelves == ["to-read", "currently-reading"]


def test_import_goodreads_shelves_preserves_existing_rows_on_http_404(
    tmp_path: Path, monkeypatch
) -> None:
    db_path = tmp_path / "private_shelves.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )

    con = sqlite3.connect(db_path)
    try:
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf, title, author) "
            "VALUES('to-read', 'Kept To Read', 'Author One')"
        )
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf, source, title, author) "
            "VALUES('currently-reading', 'goodreads_rss', 'Old Reading', 'Author Two')"
        )
        con.commit()
    finally:
        con.close()

    reading_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>New Reading</title>
        <author_name>Author Three</author_name>
      </item>
    </channel></rss>"""

    async def handler(request: httpx.Request) -> httpx.Response:
        shelf = request.url.params.get("shelf")
        if shelf == "to-read":
            return httpx.Response(404, content=b"Not Found", headers={"content-type": "text/plain"})
        if shelf == "currently-reading":
            return httpx.Response(200, content=reading_xml, headers={"content-type": "application/rss+xml"})
        raise AssertionError(f"Unexpected shelf: {shelf}")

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

    counts = asyncio.run(
        import_goodreads_shelves("https://www.goodreads.com/review/list_rss/12345?key=secret&shelf=read")
    )
    assert counts == {"to-read": 0, "currently-reading": 1}

    con = sqlite3.connect(db_path)
    try:
        shelf_rows = con.execute(
            "SELECT shelf, title, author FROM goodreads_shelf_items ORDER BY shelf"
        ).fetchall()
    finally:
        con.close()

    assert shelf_rows == [
        ("currently-reading", "New Reading", "Author Three"),
        ("to-read", "Kept To Read", "Author One"),
    ]


def test_import_goodreads_csv_stores_and_updates_additional_authors_preserving_metadata(
    tmp_path: Path, monkeypatch
) -> None:
    from afterword_engine.identity import read_metadata_identity_hash
    from afterword_engine.ingestion import import_goodreads_csv
    from afterword_engine.scoring import score_all

    db_path = tmp_path / "csv_coauthors.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)

    initial_csv = (
        "Title,Author,Additional Authors,My Rating,Date Read,Date Added,Exclusive Shelf,ISBN13\n"
        "Good Omens,Neil Gaiman,,4,2025/05/01,2025/04/01,read,=\"9780060853983\"\n"
        "This Is How You Lose the Time War,Amal El-Mohtar,,0,,2026/01/10,to-read,=\"9781534431003\"\n"
        "The Talisman,Stephen King,,0,,2026/02/01,currently-reading,=\"9781982115524\"\n"
    ).encode("utf-8")
    assert import_goodreads_csv(initial_csv) == 1

    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    try:
        con.execute(
            "UPDATE reads SET openlibrary_work_id='/works/OL262458W' WHERE title='Good Omens'"
        )
        read_row = dict(con.execute("SELECT * FROM reads WHERE title='Good Omens'").fetchone())
        con.execute(
            "INSERT INTO read_metadata(read_id,verified_work_id,identity_provider,"
            "identity_provider_id,identity_hash,description) VALUES(?,?,?,?,?,?)",
            (
                read_row["id"],
                "/works/OL262458W",
                "openlibrary",
                "/works/OL262458W",
                read_metadata_identity_hash(read_row),
                "Cached synopsis that must survive additional_authors updates.",
            ),
        )
        con.commit()
    finally:
        con.close()

    updated_csv = (
        "Title,Author,Additional Authors,My Rating,Date Read,Date Added,Exclusive Shelf,ISBN13\n"
        "Good Omens,Neil Gaiman,Terry Pratchett,5,2025/05/01,2025/04/01,read,=\"9780060853983\"\n"
        "This Is How You Lose the Time War,Amal El-Mohtar,Max Gladstone,0,,2026/01/10,to-read,=\"9781534431003\"\n"
        "The Talisman,Stephen King,Peter Straub,0,,2026/02/01,currently-reading,=\"9781982115524\"\n"
    ).encode("utf-8")
    assert import_goodreads_csv(updated_csv) == 1

    con = sqlite3.connect(db_path)
    try:
        reads = con.execute(
            "SELECT title, author, additional_authors, rating, openlibrary_work_id FROM reads"
        ).fetchall()
        cached_meta = con.execute(
            "SELECT verified_work_id, description FROM read_metadata"
        ).fetchall()
        shelves = con.execute(
            "SELECT shelf, title, author, additional_authors FROM goodreads_shelf_items ORDER BY shelf"
        ).fetchall()
        con.execute(
            "INSERT OR IGNORE INTO sources(id, name, url, kind, enabled) "
            "VALUES(999, 'List', 'https://example.com', 'rss', 1)"
        )
        for cid, title, author in [
            (20, "This Is How You Lose the Time War", "Max Gladstone"),
            (21, "The Talisman", "Peter Straub"),
        ]:
            con.execute(
                "INSERT INTO candidates(id, source_id, title, author, status, normalized_key) "
                "VALUES(?, 999, ?, ?, 'new', ?)",
                (cid, title, author, f"{title.lower()}|{author.lower()}"),
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted', metadata_confidence=1.0 "
                "WHERE candidate_id=?",
                (cid,),
            )
        con.commit()
    finally:
        con.close()

    assert reads == [
        ("Good Omens", "Neil Gaiman", "Terry Pratchett", 5.0, "/works/OL262458W")
    ]
    assert cached_meta == [
        ("/works/OL262458W", "Cached synopsis that must survive additional_authors updates.")
    ]
    assert shelves == [
        ("currently-reading", "The Talisman", "Stephen King", "Peter Straub"),
        ("to-read", "This Is How You Lose the Time War", "Amal El-Mohtar", "Max Gladstone"),
    ]

    asyncio.run(score_all())
    con = sqlite3.connect(db_path)
    try:
        scored = con.execute(
            "SELECT id, status, explanation FROM candidates WHERE id IN (20, 21) ORDER BY id"
        ).fetchall()
    finally:
        con.close()
    assert scored[0][1] == "recommended"
    assert "On your Goodreads to-read shelf" in scored[0][2]
    assert scored[1][1] == "hidden"

    # RSS read sync (which carries no additional_authors) preserves CSV co-authors
    # and cached read_metadata when ISBN matches or is omitted, then clears
    # openlibrary_work_id and read_metadata when a non-null ISBN changes.
    rss_url = "https://www.goodreads.com/review/list_rss/12345?key=secret&shelf=read"
    rss_same_isbn = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Good Omens</title>
        <author_name>Neil Gaiman</author_name>
        <user_rating>4</user_rating>
        <user_read_at>2025/05/02</user_read_at>
        <isbn13>9780060853983</isbn13>
      </item>
    </channel></rss>"""

    async def fake_rss_same_isbn(url: str, **kwargs):
        return rss_same_isbn, "application/rss+xml"

    monkeypatch.setattr(ingestion, "fetch_bytes", fake_rss_same_isbn)
    assert asyncio.run(import_goodreads_rss(rss_url)) == 1

    con = sqlite3.connect(db_path)
    try:
        after_same_isbn_read = con.execute(
            "SELECT additional_authors, rating, isbn, openlibrary_work_id FROM reads WHERE title='Good Omens'"
        ).fetchone()
        after_same_isbn_meta = con.execute(
            "SELECT verified_work_id, description FROM read_metadata"
        ).fetchall()
    finally:
        con.close()

    assert after_same_isbn_read == (
        "Terry Pratchett",
        4.0,
        "9780060853983",
        "/works/OL262458W",
    )
    assert after_same_isbn_meta == [
        ("/works/OL262458W", "Cached synopsis that must survive additional_authors updates.")
    ]

    rss_changed_isbn = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Good Omens</title>
        <author_name>Neil Gaiman</author_name>
        <user_rating>5</user_rating>
        <user_read_at>2025/05/03</user_read_at>
        <isbn13>9780060853976</isbn13>
      </item>
    </channel></rss>"""

    async def fake_rss_changed_isbn(url: str, **kwargs):
        return rss_changed_isbn, "application/rss+xml"

    monkeypatch.setattr(ingestion, "fetch_bytes", fake_rss_changed_isbn)
    assert asyncio.run(import_goodreads_rss(rss_url)) == 1

    con = sqlite3.connect(db_path)
    try:
        after_changed_isbn_read = con.execute(
            "SELECT additional_authors, rating, isbn, openlibrary_work_id, openlibrary_lookup_attempted_at "
            "FROM reads WHERE title='Good Omens'"
        ).fetchone()
        after_changed_isbn_meta = con.execute(
            "SELECT verified_work_id, description FROM read_metadata"
        ).fetchall()
    finally:
        con.close()

    assert after_changed_isbn_read == (
        "Terry Pratchett",
        5.0,
        "9780060853976",
        "",
        None,
    )
    assert after_changed_isbn_meta == []


def test_import_storygraph_csv_populates_shelves_skips_dnf_and_clears_completed_reads(
    tmp_path: Path, monkeypatch
) -> None:
    from afterword_engine.ingestion import import_csv

    db_path = tmp_path / "storygraph_shelves.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)

    csv_data = (
        "Title,Authors,Contributors,ISBN/UID,Format,Read Status,Date Added,Last Date Read,Dates Read,Star Rating\n"
        'Project Hail Mary,Andy Weir,,9780593135204,hardcover,to-read,2026/01/10,,,\n'
        'Piranesi,"Susanna Clarke, Coauthor",,b4f901a2-7c4d-4f1b-9a2e-1234567890ab,digital,currently-reading,2026/02/01,,,\n'
        'Abandoned Tome,Some Writer,,9780306406157,paperback,did-not-finish,2026/02/10,2026/02/15,2026/02/10-2026/02/15,1.5\n'
        'The Martian,Andy Weir,,0553418025,paperback,read,2025/04/01,2025/05/01,2025/04/20-2025/05/01,4.75\n'
    ).encode("utf-8")

    result = import_csv(csv_data)
    assert result == {"imported": 1, "source": "storygraph_csv"}

    con = sqlite3.connect(db_path)
    try:
        reads_rows = con.execute(
            "SELECT title, author, rating, read_at, isbn, source FROM reads"
        ).fetchall()
        shelves = con.execute(
            "SELECT shelf, title, author, isbn FROM goodreads_shelf_items ORDER BY shelf"
        ).fetchall()
        shortlist_count = con.execute(
            "SELECT COUNT(*) FROM candidates WHERE status='saved'"
        ).fetchone()[0]
    finally:
        con.close()

    assert reads_rows == [
        ("The Martian", "Andy Weir", 4.75, "2025/05/01", "9780553418026", "storygraph_csv")
    ]
    assert shelves == [
        ("currently-reading", "Piranesi", "Susanna Clarke", None),
        ("did-not-finish", "Abandoned Tome", "Some Writer", "9780306406157"),
        ("to-read", "Project Hail Mary", "Andy Weir", "9780593135204"),
    ]
    assert shortlist_count == 0

    followup_csv = (
        "Title,Authors,ISBN/UID,Last Date Read,Star Rating\n"
        "Project Hail Mary,Andy Weir,9780593135204,2026/03/01,5.0\n"
    ).encode("utf-8")
    assert import_csv(followup_csv) == {"imported": 1, "source": "storygraph_csv"}

    con = sqlite3.connect(db_path)
    try:
        remaining_shelves = con.execute(
            "SELECT shelf, title, author FROM goodreads_shelf_items ORDER BY shelf"
        ).fetchall()
    finally:
        con.close()

    assert remaining_shelves == [
        ("currently-reading", "Piranesi", "Susanna Clarke"),
        ("did-not-finish", "Abandoned Tome", "Some Writer"),
    ]


def test_import_storygraph_csv_keeps_author_contributors_and_filters_other_roles(
    tmp_path: Path, monkeypatch
) -> None:
    from afterword_engine.ingestion import import_csv

    db_path = tmp_path / "storygraph_contributors.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)

    csv_data = (
        "Title,Authors,Contributors,ISBN/UID,Read Status\n"
        'Collaboration,"Primary Writer (Author), Secondary Writer",'
        '"Third Writer (Co-Author), Cover Artist (Illustrator), Secondary Writer (Author)",'
        "9780306406157,to-read\n"
    ).encode("utf-8")

    assert import_csv(csv_data) == {"imported": 0, "source": "storygraph_csv"}

    con = sqlite3.connect(db_path)
    try:
        shelves = con.execute(
            "SELECT author, additional_authors FROM goodreads_shelf_items WHERE title='Collaboration'"
        ).fetchall()
    finally:
        con.close()

    assert shelves == [("Primary Writer", "Secondary Writer, Third Writer")]


def test_import_goodreads_csv_accepts_completed_custom_shelves_and_skips_abandoned_or_unrated(
    tmp_path: Path, monkeypatch
) -> None:
    from afterword_engine.identity import read_metadata_identity_hash
    from afterword_engine.ingestion import import_csv, import_goodreads_csv

    db_path = tmp_path / "custom_goodreads_shelves.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)

    con = sqlite3.connect(db_path)
    try:
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf, source, title, author) "
            "VALUES('currently-reading', 'goodreads_rss', 'Book Club Pick', 'Club Author')"
        )
        con.commit()
    finally:
        con.close()

    csv_data = (
        "Title,Author,Additional Authors,My Rating,Date Read,Date Added,Exclusive Shelf,ISBN,ISBN13\n"
        'All-Time Favorite,"R.F. Kuang",,5,,2025/01/10,favorites,="0063250837",=""\n'
        'Book Club Pick,Club Author,,0,2025/09/20,2025/09/01,book-club,="",="9780593135204"\n'
        'Someday Wishlist,Wish Writer,,0,,2025/10/01,wishlist,="",=""\n'
        'Abandoned DNF,Quit Writer,,2,2025/10/05,2025/10/01,dnf,="",=""\n'
        'Did Not Finish Shelf,Quit Writer Two,,1,2025/10/06,2025/10/01,did-not-finish,="",=""\n'
        'Abandoned Custom,Quit Writer Three,,3,,2025/10/01,abandoned,="",=""\n'
        'Still Queued,Queue Writer,,4,,2025/11/01,to-read,="0441172717",=""\n'
    ).encode("utf-8")

    assert import_goodreads_csv(csv_data) == 2

    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    try:
        imported_reads = [
            (r["title"], r["author"], r["rating"], r["read_at"], r["isbn"])
            for r in con.execute("SELECT * FROM reads ORDER BY title").fetchall()
        ]
        shelf_rows = [
            (r["shelf"], r["source"], r["title"], r["isbn"])
            for r in con.execute(
                "SELECT shelf, source, title, isbn FROM goodreads_shelf_items ORDER BY title"
            ).fetchall()
        ]

        con.execute(
            "UPDATE reads SET openlibrary_work_id='/works/OL777W' WHERE title='All-Time Favorite'"
        )
        fav_row = dict(
            con.execute("SELECT * FROM reads WHERE title='All-Time Favorite'").fetchone()
        )
        initial_hash = read_metadata_identity_hash(fav_row)
        con.execute(
            "INSERT INTO read_metadata(read_id,verified_work_id,identity_provider,"
            "identity_provider_id,identity_hash,description) VALUES(?,?,?,?,?,?)",
            (
                fav_row["id"],
                "/works/OL777W",
                "openlibrary",
                "/works/OL777W",
                initial_hash,
                "Verified metadata preserved across StoryGraph edition re-import.",
            ),
        )
        con.commit()
    finally:
        con.close()

    assert imported_reads == [
        ("All-Time Favorite", "R.F. Kuang", 5.0, None, "9780063250833"),
        ("Book Club Pick", "Club Author", None, "2025/09/20", "9780593135204"),
    ]
    assert shelf_rows == [
        ("did-not-finish", "goodreads_csv", "Abandoned Custom", None),
        ("did-not-finish", "goodreads_csv", "Abandoned DNF", None),
        ("did-not-finish", "goodreads_csv", "Did Not Finish Shelf", None),
        ("to-read", "goodreads_csv", "Still Queued", "9780441172719"),
    ]

    storygraph_reimport = (
        "Title,Authors,ISBN/UID,Read Status,Date Added,Last Date Read,Star Rating\n"
        '"All-Time Favorite (Unabridged)","R. F. Kuang, Narrator Credit",9780008532819,read,2025/01/01,2025/02/14,\n'
        '"Coauthored Queue","Amal El-Mohtar, Max Gladstone",9781534431003,currently-reading,2026/02/10,,\n'
    ).encode("utf-8")
    assert import_csv(storygraph_reimport) == {"imported": 1, "source": "storygraph_csv"}

    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    try:
        reconciled = dict(
            con.execute("SELECT * FROM reads WHERE title='All-Time Favorite'").fetchone()
        )
        total_reads = con.execute("SELECT COUNT(*) FROM reads").fetchone()[0]
        cached_meta = con.execute(
            "SELECT verified_work_id, identity_hash, description FROM read_metadata WHERE read_id=?",
            (reconciled["id"],),
        ).fetchone()
        sg_shelf = con.execute(
            "SELECT shelf, title, author, additional_authors, isbn "
            "FROM goodreads_shelf_items WHERE title='Coauthored Queue'"
        ).fetchone()
    finally:
        con.close()

    assert total_reads == 2
    assert reconciled["author"] == "R.F. Kuang"
    assert reconciled["additional_authors"] == "Narrator Credit"
    assert reconciled["rating"] == 5.0
    assert reconciled["read_at"] == "2025/02/14"
    assert reconciled["isbn"] == "9780063250833"
    assert reconciled["openlibrary_work_id"] == "/works/OL777W"
    assert read_metadata_identity_hash(reconciled) == initial_hash
    assert tuple(cached_meta) == (
        "/works/OL777W",
        initial_hash,
        "Verified metadata preserved across StoryGraph edition re-import.",
    )
    assert tuple(sg_shelf) == (
        "currently-reading",
        "Coauthored Queue",
        "Amal El-Mohtar",
        "Max Gladstone",
        "9781534431003",
    )


def test_migration_32_recovers_hidden_rows_preserving_user_feedback_dedupes_shelves_and_isolates_profiles(
    tmp_path: Path, monkeypatch
) -> None:
    root_db = tmp_path / "afterword.db"
    monkeypatch.setattr(settings, "db", str(root_db))

    profile_a_id = "a" * 32
    profile_b_id = "b" * 32
    profile_a_db = tmp_path / "profiles" / f"{profile_a_id}.sqlite3"
    profile_b_db = tmp_path / "profiles" / f"{profile_b_id}.sqlite3"
    profile_a_db.parent.mkdir(parents=True, exist_ok=True)

    # Construct a genuine schema-v26 database for profile_a with dual-shelf
    # stale rows, legacy currently-reading status='hidden' candidates, and
    # user-rejected / user-deferred candidates that must NOT be reset to 'new'.
    con = sqlite3.connect(profile_a_db)
    try:
        con.execute(
            "CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
        )
        for version, script in MIGRATIONS:
            if version > 26:
                continue
            _execute_migration_script(con, script)
            con.execute("INSERT INTO schema_migrations(version) VALUES(?)", (version,))
        con.execute(
            "INSERT INTO sources(id, name, url, kind, enabled) VALUES(999, 'Feed', 'https://example.com/rss', 'rss', 1)"
        )
        con.execute(
            "INSERT INTO reads(title, author, rating, source) VALUES('The Martian', 'Andy Weir', 5, 'goodreads_csv')"
        )
        seeded_candidates = [
            # 50: legacy currently-reading hidden candidate -> must reset to 'new'
            (50, "Piranesi", "Susanna Clarke", "hidden", 0.0, "[]"),
            # 51: user-rejected candidate -> must stay 'rejected'
            (51, "Rejected Novel", "Author R", "rejected", 79.5, '["Not for me"]'),
            # 52: user maybe_later candidate -> must stay 'maybe_later'
            (52, "Deferred Novel", "Author D", "maybe_later", 81.0, '["Later"]'),
            # 53: hidden candidate that also has an active non-undone user reject -> must NOT reset to 'new'
            (53, "Hidden After Reject", "Author H", "hidden", 0.0, "[]"),
            # 54: hidden candidate whose earlier reject was undone -> must reset to 'new'
            (54, "Undone Reject Novel", "Author U", "hidden", 0.0, "[]"),
        ]
        for cid, title, author, status, score, explanation in seeded_candidates:
            con.execute(
                "INSERT INTO candidates(id, source_id, title, author, status, score, explanation, normalized_key) "
                "VALUES(?, 999, ?, ?, ?, ?, ?, ?)",
                (cid, title, author, status, score, explanation, normalize_key(title, author)),
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted', metadata_confidence=1.0 WHERE candidate_id=?",
                (cid,),
            )
        con.execute(
            "INSERT INTO feedback(id, candidate_id, action, previous_status) VALUES(1, 51, 'reject', 'recommended')"
        )
        con.execute(
            "INSERT INTO recommendation_events(event_key, candidate_id, event_type, source) "
            "VALUES('feedback:1', 51, 'reject', 'ui')"
        )
        con.execute(
            "INSERT INTO feedback(id, candidate_id, action, previous_status) VALUES(2, 52, 'maybe_later', 'recommended')"
        )
        con.execute(
            "INSERT INTO recommendation_events(event_key, candidate_id, event_type, source) "
            "VALUES('feedback:2', 52, 'maybe_later', 'ui')"
        )
        con.execute(
            "INSERT INTO feedback(id, candidate_id, action, previous_status) VALUES(3, 53, 'reject', 'recommended')"
        )
        con.execute(
            "INSERT INTO recommendation_events(event_key, candidate_id, event_type, source) "
            "VALUES('feedback:3', 53, 'reject', 'ui')"
        )
        con.execute(
            "INSERT INTO feedback(id, candidate_id, action, previous_status, undone_at) "
            "VALUES(4, 54, 'reject', 'recommended', '2026-01-15 00:00:00')"
        )
        con.execute(
            "INSERT INTO recommendation_events(event_key, candidate_id, event_type, source) "
            "VALUES('feedback:4', 54, 'reject', 'ui')"
        )
        con.execute(
            "INSERT INTO recommendation_events(event_key, candidate_id, event_type, source) "
            "VALUES('undo-feedback:4', 54, 'restore', 'ui_undo')"
        )
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf, title, author, isbn, updated_at) "
            "VALUES('currently-reading', 'Piranesi', 'Susanna Clarke', '9781635575637', '2026-01-01 00:00:00')"
        )
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf, title, author, isbn, updated_at) "
            "VALUES('to-read', 'Piranesi', 'Susanna Clarke', NULL, '2026-02-01 00:00:00')"
        )
        con.commit()
    finally:
        con.close()

    with profile_scope(profile_b_id):
        initialize(seed_demo=False)
        con_b = sqlite3.connect(profile_b_db)
        try:
            con_b.execute(
                "INSERT INTO goodreads_shelf_items(shelf, source, title, author) "
                "VALUES('currently-reading', 'goodreads_csv', 'Isolated Book', 'Other Author')"
            )
            con_b.commit()
        finally:
            con_b.close()

    with profile_scope(profile_a_id):
        initialize(seed_demo=False)
        con_a = sqlite3.connect(profile_a_db)
        try:
            migrated_shelves = con_a.execute(
                "SELECT shelf, source, title, author, isbn FROM goodreads_shelf_items"
            ).fetchall()
            migrated_statuses = {
                cid: (status, score)
                for cid, status, score in con_a.execute(
                    "SELECT id, status, score FROM candidates WHERE id IN (50, 51, 52, 53, 54) ORDER BY id"
                ).fetchall()
            }
        finally:
            con_a.close()

        assert migrated_shelves == [
            ("to-read", "legacy", "Piranesi", "Susanna Clarke", "9781635575637")
        ]
        assert migrated_statuses[50] == ("new", 0.0)
        assert migrated_statuses[51] == ("rejected", 79.5)
        assert migrated_statuses[52] == ("maybe_later", 81.0)
        assert migrated_statuses[53] == ("hidden", 0.0)
        assert migrated_statuses[54] == ("new", 0.0)

        asyncio.run(score_all())
        # Second initialize() call verifies idempotency without re-running Migration 32.
        initialize(seed_demo=False)
        con_a = sqlite3.connect(profile_a_db)
        try:
            rescored = {
                cid: (status, score)
                for cid, status, score in con_a.execute(
                    "SELECT id, status, score FROM candidates WHERE id IN (50, 51, 52, 53, 54) ORDER BY id"
                ).fetchall()
            }
        finally:
            con_a.close()
        assert rescored[50][0] == "recommended" and rescored[50][1] > 0
        # Eager batch rescoring refreshes restorable rejected and deferred scores while preserving user status.
        assert rescored[51][0] == "rejected" and rescored[51][1] > 0
        assert rescored[52][0] == "maybe_later"
        assert rescored[53] == ("hidden", 0.0)
        assert rescored[54][0] == "recommended" and rescored[54][1] > 0

    # Profile B remains completely isolated.
    con_b = sqlite3.connect(profile_b_db)
    try:
        b_shelves = con_b.execute(
            "SELECT shelf, source, title, author FROM goodreads_shelf_items"
        ).fetchall()
    finally:
        con_b.close()
    assert b_shelves == [("currently-reading", "goodreads_csv", "Isolated Book", "Other Author")]


def test_migration_32_preserves_csv_only_rows_with_rss_residue_and_clears_scheduled_date_on_disconnect(
    tmp_path: Path, monkeypatch
) -> None:
    db_path = tmp_path / "v26_csv_with_rss_residue.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    rss_url = "https://www.goodreads.com/review/list_rss/12345?key=secret&shelf=read"

    # Populate a schema-v26 DB representing a CSV user whose Goodreads RSS was
    # disconnected earlier (`goodreads_rss_url=''`), leaving `goodreads_rss_last_scheduled_date`,
    # `jobs.kind='goodreads_rss'`, and `reads.source='goodreads_rss'` residue.
    con = sqlite3.connect(db_path)
    try:
        con.execute(
            "CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
        )
        for version, script in MIGRATIONS:
            if version > 26:
                continue
            _execute_migration_script(con, script)
            con.execute("INSERT INTO schema_migrations(version) VALUES(?)", (version,))
        con.executemany(
            "INSERT INTO settings(key, value, secret) VALUES(?, ?, ?)",
            [
                ("goodreads_rss_url", "", 1),
                ("goodreads_rss_last_scheduled_date", "2026-11-20", 0),
                ("goodreads_rss_last_sync_at", "", 0),
                ("goodreads_rss_last_attempt_at", "", 0),
            ],
        )
        con.execute(
            "INSERT INTO jobs(id, kind, status) VALUES('job-rss-old', 'goodreads_rss', 'done')"
        )
        con.execute(
            "INSERT INTO reads(title, author, rating, source) "
            "VALUES('The Martian', 'Andy Weir', 5, 'goodreads_rss')"
        )
        con.execute(
            "INSERT INTO reads(title, author, rating, source) "
            "VALUES('Dune', 'Frank Herbert', 5, 'goodreads_csv')"
        )
        con.executemany(
            "INSERT INTO goodreads_shelf_items(shelf, title, author, isbn, updated_at) VALUES(?, ?, ?, ?, ?)",
            [
                ("to-read", "Project Hail Mary", "Andy Weir", "9780593135204", "2026-11-21 00:00:00"),
                ("currently-reading", "Piranesi", "Susanna Clarke", "9781635575637", "2026-11-21 00:00:00"),
            ],
        )
        con.commit()
    finally:
        con.close()

    initialize(seed_demo=False)

    con = sqlite3.connect(db_path)
    try:
        migrated = con.execute(
            "SELECT shelf, source, title, author FROM goodreads_shelf_items ORDER BY shelf"
        ).fetchall()
    finally:
        con.close()
    assert migrated == [
        ("currently-reading", "legacy", "Piranesi", "Susanna Clarke"),
        ("to-read", "legacy", "Project Hail Mary", "Andy Weir"),
    ]

    with TestClient(app, headers=authenticated_headers()) as client:
        # Connect RSS, record a scheduled date + RSS row, then disconnect RSS:
        # goodreads_rss_last_scheduled_date is cleared and 'legacy' CSV rows survive.
        connect_res = client.put("/api/settings/goodreads-rss", json={"url": rss_url})
        assert connect_res.status_code == 200
        con = sqlite3.connect(db_path)
        try:
            con.execute(
                "INSERT INTO settings(key, value, secret) VALUES('goodreads_rss_last_scheduled_date', '2026-11-24', 0) "
                "ON CONFLICT(key) DO UPDATE SET value='2026-11-24'"
            )
            con.execute(
                "INSERT INTO goodreads_shelf_items(shelf, source, title, author) "
                "VALUES('to-read', 'goodreads_rss', 'Transient RSS Item', 'Author T')"
            )
            con.commit()
        finally:
            con.close()

        disconnect_res = client.put("/api/settings/goodreads-rss", json={"url": ""})
        assert disconnect_res.status_code == 200
        assert disconnect_res.json() == {"saved": True, "configured": False}

    con = sqlite3.connect(db_path)
    try:
        scheduled_val = con.execute(
            "SELECT value FROM settings WHERE key='goodreads_rss_last_scheduled_date'"
        ).fetchone()[0]
        remaining = con.execute(
            "SELECT shelf, source, title, author FROM goodreads_shelf_items ORDER BY shelf, title"
        ).fetchall()
    finally:
        con.close()
    assert scheduled_val == ""
    assert remaining == [
        ("currently-reading", "legacy", "Piranesi", "Susanna Clarke"),
        ("to-read", "legacy", "Project Hail Mary", "Andy Weir"),
    ]


def test_migration_32_csv_plus_rss_on_v26_db_preserves_csv_across_disconnects_and_cleans_on_csv_reimport(
    tmp_path: Path, monkeypatch
) -> None:
    db_path = tmp_path / "v26_csv_plus_rss.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    rss_url = "https://www.goodreads.com/review/list_rss/12345?key=secret&shelf=read"

    # Populate a schema-v26 DB where the user imported CSV shelves AND currently
    # has Goodreads RSS connected.
    con = sqlite3.connect(db_path)
    try:
        con.execute(
            "CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
        )
        for version, script in MIGRATIONS:
            if version > 26:
                continue
            _execute_migration_script(con, script)
            con.execute("INSERT INTO schema_migrations(version) VALUES(?)", (version,))
        con.executemany(
            "INSERT INTO settings(key, value, secret) VALUES(?, ?, ?)",
            [
                ("goodreads_rss_url", seal(rss_url), 1),
                ("goodreads_rss_last_sync_at", "2026-11-20T02:00:00+00:00", 0),
                ("goodreads_rss_last_scheduled_date", "2026-11-20", 0),
            ],
        )
        con.executemany(
            "INSERT INTO reads(title, author, rating, source) VALUES(?, ?, ?, ?)",
            [
                ("CSV Read", "CSV Author", 4, "goodreads_csv"),
                ("RSS Read", "RSS Author", 5, "goodreads_rss"),
            ],
        )
        con.executemany(
            "INSERT INTO goodreads_shelf_items(shelf, title, author, isbn, updated_at) VALUES(?, ?, ?, ?, ?)",
            [
                ("to-read", "CSV Queue Book", "Ursula K. Le Guin", "9780441478125", "2026-11-19 00:00:00"),
                ("to-read", "Removed From CSV Later", "Old Author", None, "2026-11-19 00:00:00"),
            ],
        )
        con.commit()
    finally:
        con.close()

    initialize(seed_demo=False)

    # Post-upgrade RSS sync adds 'goodreads_rss' rows alongside neutral 'legacy' rows.
    to_read_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>RSS Queue Book</title>
        <author_name>Octavia E. Butler</author_name>
      </item>
    </channel></rss>"""
    reading_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>RSS Reading Book</title>
        <author_name>Ted Chiang</author_name>
      </item>
    </channel></rss>"""

    async def ok_fetch(url: str, **kwargs):
        if "shelf=to-read" in url:
            return to_read_xml, "application/xml"
        if "shelf=currently-reading" in url:
            return reading_xml, "application/xml"
        raise AssertionError(url)

    monkeypatch.setattr("afterword_engine.ingestion.fetch_bytes", ok_fetch)
    assert asyncio.run(import_goodreads_shelves(rss_url)) == {
        "to-read": 1,
        "currently-reading": 1,
    }

    # 1) HTTP 403 private-shelf disconnect path deletes 'goodreads_rss' on to-read
    #    without deleting pre-v32 'legacy' CSV rows.
    async def private_to_read_fetch(url: str, **kwargs):
        if "shelf=to-read" in url:
            req = httpx.Request("GET", url)
            resp = httpx.Response(403, request=req)
            raise httpx.HTTPStatusError("403 Forbidden", request=req, response=resp)
        if "shelf=currently-reading" in url:
            return reading_xml, "application/xml"
        raise AssertionError(url)

    monkeypatch.setattr("afterword_engine.ingestion.fetch_bytes", private_to_read_fetch)
    assert asyncio.run(import_goodreads_shelves(rss_url)) == {
        "to-read": 0,
        "currently-reading": 1,
    }

    # 2) Explicit RSS settings disconnect deletes remaining 'goodreads_rss' rows
    #    and clears goodreads_rss_last_scheduled_date without deleting 'legacy' CSV rows.
    with TestClient(app, headers=authenticated_headers()) as client:
        disconnect_res = client.put("/api/settings/goodreads-rss", json={"url": ""})
        assert disconnect_res.status_code == 200

    con = sqlite3.connect(db_path)
    try:
        after_disconnect = con.execute(
            "SELECT shelf, source, title FROM goodreads_shelf_items ORDER BY source, title"
        ).fetchall()
        scheduled_after_disconnect = con.execute(
            "SELECT value FROM settings WHERE key='goodreads_rss_last_scheduled_date'"
        ).fetchone()[0]
    finally:
        con.close()
    assert scheduled_after_disconnect == ""
    assert after_disconnect == [
        ("to-read", "legacy", "CSV Queue Book"),
        ("to-read", "legacy", "Removed From CSV Later"),
    ]

    # 3) Re-enable RSS and re-import CSV: CSV re-import cleans 'legacy' rows and
    #    replaces them with 'goodreads_csv' while preserving active 'goodreads_rss' rows.
    monkeypatch.setattr("afterword_engine.ingestion.fetch_bytes", ok_fetch)
    asyncio.run(import_goodreads_shelves(rss_url))

    revised_csv = (
        "Title,Author,My Rating,Date Read,Date Added,Exclusive Shelf,ISBN13\n"
        "CSV Queue Book,Ursula K. Le Guin,0,,2026/01/05,to-read,=\"9780441478125\"\n"
    ).encode("utf-8")
    import_goodreads_csv(revised_csv)

    con = sqlite3.connect(db_path)
    try:
        after_csv_reimport = con.execute(
            "SELECT shelf, source, title FROM goodreads_shelf_items ORDER BY source, shelf, title"
        ).fetchall()
    finally:
        con.close()
    assert after_csv_reimport == [
        ("to-read", "goodreads_csv", "CSV Queue Book"),
        ("currently-reading", "goodreads_rss", "RSS Reading Book"),
        ("to-read", "goodreads_rss", "RSS Queue Book"),
    ]


def test_migration_32_table_rebuild_preserves_extra_columns_via_pragma_table_info(
    tmp_path: Path, monkeypatch
) -> None:
    db_path = tmp_path / "v31_with_extra_shelf_columns.db"
    monkeypatch.setattr(settings, "db", str(db_path))

    con = sqlite3.connect(db_path)
    try:
        con.execute(
            "CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
        )
        for version, script in MIGRATIONS:
            if version >= 32:
                continue
            _execute_migration_script(con, script)
            con.execute("INSERT INTO schema_migrations(version) VALUES(?)", (version,))
        # Simulate another upstream migration adding a custom column and index
        # onto `goodreads_shelf_items` alongside Migration 30's `additional_authors`.
        con.execute(
            "ALTER TABLE goodreads_shelf_items ADD COLUMN custom_shelf_note TEXT NOT NULL DEFAULT ''"
        )
        con.execute(
            "CREATE INDEX idx_goodreads_shelf_items_custom_note "
            "ON goodreads_shelf_items(custom_shelf_note)"
        )
        con.executemany(
            "INSERT INTO goodreads_shelf_items(shelf, title, author, additional_authors, custom_shelf_note, updated_at) "
            "VALUES(?, ?, ?, ?, ?, ?)",
            [
                ("currently-reading", "Good Omens", "Terry Pratchett", "Neil Gaiman", "signed copy", "2026-01-01 00:00:00"),
                ("to-read", "Good Omens", "Terry Pratchett", "", "", "2026-02-01 00:00:00"),
                ("to-read", "The Talisman", "Stephen King", "Peter Straub", "hardcover", "2026-02-05 00:00:00"),
            ],
        )
        con.commit()
    finally:
        con.close()

    initialize(seed_demo=False)

    con = sqlite3.connect(db_path)
    try:
        cols = {
            row[1]: (row[2], row[3], row[4])
            for row in con.execute("PRAGMA table_info(goodreads_shelf_items)").fetchall()
        }
        indexes = {
            row[0]
            for row in con.execute(
                "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='goodreads_shelf_items'"
            ).fetchall()
        }
        migrated_rows = con.execute(
            "SELECT shelf, source, title, author, additional_authors, custom_shelf_note "
            "FROM goodreads_shelf_items ORDER BY title"
        ).fetchall()
    finally:
        con.close()

    assert "additional_authors" in cols
    assert cols["additional_authors"] == ("TEXT", 1, "''")
    assert "custom_shelf_note" in cols
    assert cols["custom_shelf_note"] == ("TEXT", 1, "''")
    assert "idx_goodreads_shelf_items_custom_note" in indexes
    assert migrated_rows == [
        ("to-read", "legacy", "Good Omens", "Terry Pratchett", "Neil Gaiman", "signed copy"),
        ("to-read", "legacy", "The Talisman", "Stephen King", "Peter Straub", "hardcover"),
    ]


def test_initialize_rejects_duplicate_migration_version_numbers(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(settings, "db", str(tmp_path / "collision.db"))
    latest_version = MIGRATIONS[-1][0]
    monkeypatch.setattr(
        db_module,
        "MIGRATIONS",
        [*MIGRATIONS, (latest_version, "SELECT 1;")],
    )
    with pytest.raises(RuntimeError, match="unique sequential versions"):
        initialize(seed_demo=False)

    monkeypatch.setattr(
        db_module,
        "MIGRATIONS",
        [*MIGRATIONS, (latest_version - 1, "SELECT 1;")],
    )
    with pytest.raises(RuntimeError, match="unique sequential versions"):
        initialize(seed_demo=False)


def test_rss_url_switch_and_404_clear_stale_rss_preserving_csv_and_undo_hidden(
    tmp_path: Path, monkeypatch
) -> None:
    db_path = tmp_path / "rss_lifecycle.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)

    # 1. Import CSV shelf rows, then re-import revised CSV moving/removing items.
    csv_first = (
        "Title,Author,My Rating,Date Read,Date Added,Exclusive Shelf,ISBN13\n"
        "CSV Fallback Book,Ursula K. Le Guin,0,,2026/01/05,currently-reading,=\"9780441478125\"\n"
        "Removed Queue Book,Author Old,0,,2026/01/06,to-read,\n"
    ).encode("utf-8")
    import_goodreads_csv(csv_first)

    rss_url = "https://www.goodreads.com/review/list_rss/12345?key=secret&shelf=read"
    other_rss_url = "https://www.goodreads.com/review/list_rss/99999?key=other&shelf=read"
    to_read_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>RSS Queued Book</title>
        <author_name>Octavia E. Butler</author_name>
        <isbn13>="9780446675505"</isbn13>
      </item>
    </channel></rss>"""
    reading_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>RSS Nightstand Book</title>
        <author_name>Ted Chiang</author_name>
      </item>
    </channel></rss>"""

    async def initial_fetch(url: str, **kwargs):
        if "shelf=to-read" in url:
            return to_read_xml, "application/xml"
        if "shelf=currently-reading" in url:
            return reading_xml, "application/xml"
        raise AssertionError(url)

    monkeypatch.setattr("afterword_engine.ingestion.fetch_bytes", initial_fetch)
    assert asyncio.run(import_goodreads_shelves(rss_url)) == {
        "to-read": 1,
        "currently-reading": 1,
    }

    csv_second = (
        "Title,Author,My Rating,Date Read,Date Added,Exclusive Shelf,ISBN13\n"
        "CSV Fallback Book,Ursula K. Le Guin,0,,2026/01/05,to-read,=\"9780441478125\"\n"
    ).encode("utf-8")
    import_goodreads_csv(csv_second)

    # 2. HTTP 403 on private to-read feed clears 'goodreads_rss' to-read row while keeping CSV.
    async def private_to_read_fetch(url: str, **kwargs):
        if "shelf=to-read" in url:
            req = httpx.Request("GET", url)
            resp = httpx.Response(403, request=req)
            raise httpx.HTTPStatusError("403 Forbidden", request=req, response=resp)
        if "shelf=currently-reading" in url:
            return reading_xml, "application/xml"
        raise AssertionError(url)

    monkeypatch.setattr("afterword_engine.ingestion.fetch_bytes", private_to_read_fetch)
    assert asyncio.run(import_goodreads_shelves(rss_url)) == {
        "to-read": 0,
        "currently-reading": 1,
    }

    con = sqlite3.connect(db_path)
    try:
        after_404 = con.execute(
            "SELECT shelf, source, title FROM goodreads_shelf_items ORDER BY source, shelf"
        ).fetchall()
    finally:
        con.close()
    assert after_404 == [
        ("to-read", "goodreads_csv", "CSV Fallback Book"),
        ("currently-reading", "goodreads_rss", "RSS Nightstand Book"),
    ]

    # 3. Switching Goodreads RSS URL clears old 'goodreads_rss' rows and scheduled date,
    #    and undo_feedback normalizes legacy previous_status='hidden' to 'new'.
    con = sqlite3.connect(db_path)
    try:
        con.execute(
            "INSERT OR IGNORE INTO sources(id, name, url, kind, enabled) "
            "VALUES(999, 'Curated', 'https://example.com/feed', 'rss', 1)"
        )
        con.execute(
            "INSERT INTO candidates(id, source_id, title, author, status, normalized_key) "
            "VALUES(801, 999, 'Legacy Hidden Undo', 'Author L', 'rejected', ?)",
            (normalize_key("Legacy Hidden Undo", "Author L"),),
        )
        con.execute(
            "INSERT INTO feedback(id, candidate_id, action, previous_status) "
            "VALUES(91, 801, 'reject', 'hidden')"
        )
        con.commit()
    finally:
        con.close()

    with TestClient(app, headers=authenticated_headers()) as client:
        assert client.put("/api/settings/goodreads-rss", json={"url": rss_url}).status_code == 200
        con = sqlite3.connect(db_path)
        try:
            con.execute(
                "INSERT INTO settings(key, value, secret) VALUES('goodreads_rss_last_scheduled_date', '2026-11-24', 0) "
                "ON CONFLICT(key) DO UPDATE SET value='2026-11-24'"
            )
            con.commit()
        finally:
            con.close()

        switch_res = client.put("/api/settings/goodreads-rss", json={"url": other_rss_url})
        assert switch_res.status_code == 200
        assert switch_res.json() == {"saved": True, "configured": True}

        undo_res = client.post("/api/recommendations/801/undo", json={"decision_id": 91})
        assert undo_res.status_code == 200

    con = sqlite3.connect(db_path)
    try:
        scheduled_after_switch = con.execute(
            "SELECT value FROM settings WHERE key='goodreads_rss_last_scheduled_date'"
        ).fetchone()[0]
        after_switch = con.execute(
            "SELECT shelf, source, title FROM goodreads_shelf_items ORDER BY source, shelf"
        ).fetchall()
        restored_status = con.execute(
            "SELECT status FROM candidates WHERE id=801"
        ).fetchone()[0]
    finally:
        con.close()
    assert scheduled_after_switch == ""
    assert after_switch == [("to-read", "goodreads_csv", "CSV Fallback Book")]
    assert restored_status == "new"


def test_source_scoped_shelf_deletes_purge_only_removed_source_evidence(
    tmp_path: Path, monkeypatch
) -> None:
    from afterword_engine.database import connect, transaction
    from afterword_engine.main import tracked_recommendations

    db_path = tmp_path / "source_scoped_evidence_purge.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)
    rss_url = "https://www.goodreads.com/review/list_rss/12345?key=secret&shelf=read"

    with transaction() as con:
        con.execute(
            "INSERT INTO sources(id, name, url, kind, enabled) "
            "VALUES(999, 'Curated', 'https://example.com/feed', 'rss', 1)"
        )
        con.execute(
            "INSERT INTO reads(title, author, rating, source) "
            "VALUES('Anchor Read', 'Anchor Author', 5.0, 'goodreads_csv')"
        )

        def add_candidate(cid: int, title: str, author: str) -> None:
            con.execute(
                "INSERT INTO candidates(id, source_id, title, author, description, genres, status, normalized_key) "
                "VALUES(?, 999, ?, ?, 'Speculative novel', '[\"science fiction\"]', 'new', ?)",
                (cid, title, author, normalize_key(title, author)),
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted', quality_score=0.95, "
                "metadata_confidence=1.0 WHERE candidate_id=?",
                (cid,),
            )

        # 1) Score & serve a CSV-boosted candidate in its own batch/run.
        add_candidate(101, "CSV Removed Boosted", "Author CSV")

    csv_initial = (
        "Title,Author,My Rating,Date Read,Date Added,Exclusive Shelf,ISBN13\n"
        "Anchor Read,Anchor Author,5,2025/05/01,2025/04/01,read,\n"
        "CSV Removed Boosted,Author CSV,0,,2026/01/10,to-read,\n"
        "CSV Kept Boosted,Author Kept,0,,2026/01/11,to-read,\n"
    ).encode("utf-8")
    assert import_goodreads_csv(csv_initial) == 1
    assert asyncio.run(score_all("local", "hashing-768")) == 1
    with connect() as con:
        _, csv_removed_run = tracked_recommendations(
            status="recommended", limit=10, offset=0, connection=con
        )
        csv_removed_batch = con.execute(
            "SELECT score_batch_id FROM candidates WHERE id=101"
        ).fetchone()[0]
    assert csv_removed_run is not None
    assert csv_removed_batch is not None
    with transaction() as con:
        # Transition 101 out of active rescoring statuses so Step 2's score_all()
        # creates an isolated RSS-only batch (saved candidates are eagerly rescored).
        con.execute("UPDATE candidates SET status='read' WHERE id=101")
        con.execute(
            "INSERT INTO feedback(candidate_id, action, previous_status) "
            "VALUES(101, 'save', 'recommended')"
        )

    # 2) Score & serve an RSS-boosted candidate in its own separate batch/run.
    to_read_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>RSS Removed Boosted</title>
        <author_name>Author RSS</author_name>
      </item>
    </channel></rss>"""
    empty_xml = b"""<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel></channel></rss>"""

    async def rss_with_item(url: str, **kwargs):
        if "shelf=to-read" in url:
            return to_read_xml, "application/xml"
        return empty_xml, "application/xml"

    monkeypatch.setattr("afterword_engine.ingestion.fetch_bytes", rss_with_item)
    assert asyncio.run(import_goodreads_shelves(rss_url)) == {
        "to-read": 1,
        "currently-reading": 0,
    }
    with transaction() as con:
        con.execute(
            "INSERT INTO candidates(id, source_id, title, author, description, genres, status, normalized_key) "
            "VALUES(102, 999, 'RSS Removed Boosted', 'Author RSS', 'Speculative novel', '[\"science fiction\"]', 'new', ?)",
            (normalize_key("RSS Removed Boosted", "Author RSS"),),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted', quality_score=0.95, "
            "metadata_confidence=1.0 WHERE candidate_id=102"
        )
    assert asyncio.run(score_all("local", "hashing-768")) == 1
    with connect() as con:
        _, rss_run = tracked_recommendations(
            status="recommended", limit=10, offset=0, connection=con
        )
        rss_batch = con.execute(
            "SELECT score_batch_id FROM candidates WHERE id=102"
        ).fetchone()[0]
    assert rss_run is not None
    assert rss_batch is not None
    assert rss_batch != csv_removed_batch

    # 3) Empty RSS shelf sync purges RSS-only shelf evidence (`rss_batch` + `rss_run`),
    #    while preserving CSV shelf rows and CSV shelf evidence (`csv_removed_batch` + `csv_removed_run`).
    import zlib

    decompress_calls: list[int] = []
    real_decompress = zlib.decompress

    def _spy_decompress(data: bytes, *args, **kwargs) -> bytes:
        decompress_calls.append(len(data))
        return real_decompress(data, *args, **kwargs)

    monkeypatch.setattr(zlib, "decompress", _spy_decompress)

    async def rss_empty(url: str, **kwargs):
        return empty_xml, "application/xml"

    monkeypatch.setattr("afterword_engine.ingestion.fetch_bytes", rss_empty)
    decompress_calls.clear()
    assert asyncio.run(import_goodreads_shelves(rss_url)) == {
        "to-read": 0,
        "currently-reading": 0,
    }
    assert decompress_calls == []
    with connect() as con:
        assert (
            con.execute(
                "SELECT 1 FROM scoring_batches WHERE id=?", (rss_batch,)
            ).fetchone()
            is None
        )
        assert (
            con.execute(
                "SELECT 1 FROM recommendation_runs WHERE id=?", (rss_run,)
            ).fetchone()
            is not None
        )
        assert (
            con.execute(
                "SELECT 1 FROM recommendation_run_evidence WHERE run_id=?", (rss_run,)
            ).fetchone()
            is None
        )
        assert (
            con.execute(
                "SELECT 1 FROM scoring_batches WHERE id=?", (csv_removed_batch,)
            ).fetchone()
            is not None
        )
        assert (
            con.execute(
                "SELECT 1 FROM recommendation_runs WHERE id=?", (csv_removed_run,)
            ).fetchone()
            is not None
        )

    # 4) Re-add RSS shelf + score (`rss_batch_2`), then disconnect RSS via settings API:
    #    disconnect purges `rss_batch_2` while keeping CSV shelf evidence intact.
    monkeypatch.setattr("afterword_engine.ingestion.fetch_bytes", rss_with_item)
    assert asyncio.run(import_goodreads_shelves(rss_url)) == {
        "to-read": 1,
        "currently-reading": 0,
    }
    with transaction() as con:
        con.execute("UPDATE candidates SET status='new', score=0.0 WHERE id=102")
    assert asyncio.run(score_all("local", "hashing-768")) == 1
    with connect() as con:
        rss_batch_2 = con.execute(
            "SELECT score_batch_id FROM candidates WHERE id=102"
        ).fetchone()[0]
    assert rss_batch_2 is not None
    with TestClient(app, headers=authenticated_headers()) as client:
        assert client.put("/api/settings/goodreads-rss", json={"url": rss_url}).status_code == 200
        decompress_calls.clear()
        assert client.put("/api/settings/goodreads-rss", json={"url": ""}).status_code == 200
        assert decompress_calls == []
    with connect() as con:
        assert (
            con.execute(
                "SELECT 1 FROM scoring_batches WHERE id=?", (rss_batch_2,)
            ).fetchone()
            is None
        )
        assert (
            con.execute(
                "SELECT 1 FROM scoring_batches WHERE id=?", (csv_removed_batch,)
            ).fetchone()
            is not None
        )

    # 5) Re-add RSS shelf + new RSS batch (`rss_batch_3`), then re-import CSV removing `CSV Removed Boosted`:
    #    CSV re-import purges `csv_removed_batch` + `csv_removed_run`, preserves user `save` feedback,
    #    and leaves the active RSS shelf and `rss_batch_3` untouched.
    assert asyncio.run(import_goodreads_shelves(rss_url)) == {
        "to-read": 1,
        "currently-reading": 0,
    }
    with transaction() as con:
        con.execute("UPDATE candidates SET status='new', score=0.0 WHERE id=102")
    assert asyncio.run(score_all("local", "hashing-768")) == 1
    with connect() as con:
        rss_batch_3 = con.execute(
            "SELECT score_batch_id FROM candidates WHERE id=102"
        ).fetchone()[0]
    assert rss_batch_3 is not None

    csv_after_drop = (
        "Title,Author,My Rating,Date Read,Date Added,Exclusive Shelf,ISBN13\n"
        "Anchor Read,Anchor Author,5,2025/05/01,2025/04/01,read,\n"
        "CSV Kept Boosted,Author Kept,0,,2026/01/11,to-read,\n"
    ).encode("utf-8")
    decompress_calls.clear()
    assert import_goodreads_csv(csv_after_drop) == 1
    assert decompress_calls == []
    with connect() as con:
        assert (
            con.execute(
                "SELECT 1 FROM scoring_batches WHERE id=?", (csv_removed_batch,)
            ).fetchone()
            is None
        )
        assert (
            con.execute(
                "SELECT 1 FROM recommendation_runs WHERE id=?", (csv_removed_run,)
            ).fetchone()
            is not None
        )
        assert (
            con.execute(
                "SELECT 1 FROM recommendation_run_evidence WHERE run_id=?",
                (csv_removed_run,),
            ).fetchone()
            is None
        )
        assert (
            con.execute(
                "SELECT COUNT(*) FROM feedback WHERE candidate_id=101 AND action='save'"
            ).fetchone()[0]
            == 1
        )
        assert (
            con.execute(
                "SELECT 1 FROM scoring_batches WHERE id=?", (rss_batch_3,)
            ).fetchone()
            is not None
        )
        remaining_shelves = [
            tuple(row)
            for row in con.execute(
                "SELECT source, title FROM goodreads_shelf_items ORDER BY source, title"
            ).fetchall()
        ]
    assert remaining_shelves == [
        ("goodreads_csv", "CSV Kept Boosted"),
        ("goodreads_rss", "RSS Removed Boosted"),
    ]

    # 6) Moving an RSS item across shelves (to-read -> currently-reading -> to-read)
    #    retains its shelf presence and does NOT purge `rss_batch_3`.
    reading_rss_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>RSS Removed Boosted</title>
        <author_name>Author RSS</author_name>
      </item>
    </channel></rss>"""

    async def rss_moved_to_reading(url: str, **kwargs):
        if "shelf=currently-reading" in url:
            return reading_rss_xml, "application/xml"
        return empty_xml, "application/xml"

    monkeypatch.setattr("afterword_engine.ingestion.fetch_bytes", rss_moved_to_reading)
    assert asyncio.run(import_goodreads_shelves(rss_url)) == {
        "to-read": 0,
        "currently-reading": 1,
    }
    monkeypatch.setattr("afterword_engine.ingestion.fetch_bytes", rss_with_item)
    assert asyncio.run(import_goodreads_shelves(rss_url)) == {
        "to-read": 1,
        "currently-reading": 0,
    }
    with connect() as con:
        assert (
            con.execute(
                "SELECT 1 FROM scoring_batches WHERE id=?", (rss_batch_3,)
            ).fetchone()
            is not None
        )

    # 7) Promoting the RSS shelf item into `reads` deletes the shelf row and keeps
    #    `rss_batch_3` intact across subsequent empty RSS shelf syncs for outcome attribution.
    promoted_rss_read_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>RSS Removed Boosted</title>
        <author_name>Author RSS</author_name>
        <user_rating>5</user_rating>
        <user_read_at>2026/03/25</user_read_at>
      </item>
    </channel></rss>"""

    async def rss_promote_and_empty_shelves(url: str, **kwargs):
        if "shelf=read" in url:
            return promoted_rss_read_xml, "application/xml"
        return empty_xml, "application/xml"

    monkeypatch.setattr("afterword_engine.ingestion.fetch_bytes", rss_promote_and_empty_shelves)
    assert asyncio.run(import_goodreads_rss(rss_url)) == 1
    assert asyncio.run(import_goodreads_shelves(rss_url)) == {
        "to-read": 0,
        "currently-reading": 0,
    }
    with connect() as con:
        assert (
            con.execute(
                "SELECT 1 FROM scoring_batches WHERE id=?", (rss_batch_3,)
            ).fetchone()
            is not None
        )
        final_shelves = [
            tuple(row)
            for row in con.execute(
                "SELECT source, title FROM goodreads_shelf_items ORDER BY source, title"
            ).fetchall()
        ]
    assert final_shelves == [("goodreads_csv", "CSV Kept Boosted")]


def test_shelf_and_history_helpers_short_circuit_empty_filters_and_preserve_demo_on_zero_reads(
    tmp_path: Path, monkeypatch
) -> None:
    import afterword_engine.learning as learning_module
    from afterword_engine.database import connect, transaction

    db_path = tmp_path / "helper_edge_cases.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=True)

    with connect() as con:
        executed_sql: list[str] = []
        con.set_trace_callback(executed_sql.append)
        try:
            assert ingestion._snapshot_goodreads_shelf_items(con, sources=()) == []
            assert (
                ingestion._snapshot_goodreads_shelf_items(
                    con, sources=("goodreads_rss",), shelves=()
                )
                == []
            )
            assert ingestion.clear_goodreads_shelf_items(con, sources=()) == []
            assert (
                ingestion.clear_goodreads_shelf_items(
                    con, sources=("goodreads_rss",), shelves=()
                )
                == []
            )
        finally:
            con.set_trace_callback(None)
        assert executed_sql == []

    with transaction() as con:
        ingestion._upsert_goodreads_shelf_items(
            con,
            [
                (
                    "to-read",
                    "Shared Shelf Book",
                    "Primary Author",
                    "Coauthor One",
                    "9780140449136",
                    "2026/01/10",
                )
            ],
            source="goodreads_csv",
        )
        ingestion._upsert_goodreads_shelf_items(
            con,
            [("currently-reading", "Shared Shelf Book", "Primary Author", None, None)],
            source="goodreads_csv",
        )
        merged_shelf = tuple(
            con.execute(
                "SELECT shelf, additional_authors, isbn, added_at "
                "FROM goodreads_shelf_items WHERE source='goodreads_csv' AND title='Shared Shelf Book'"
            ).fetchone()
        )
    assert merged_shelf == (
        "currently-reading",
        "Coauthor One",
        "9780140449136",
        "2026/01/10",
    )

    attribution_calls = 0
    original_attribute = learning_module.attribute_read_outcomes

    def counting_attribute(con=None):
        nonlocal attribution_calls
        attribution_calls += 1
        return original_attribute(con)

    monkeypatch.setattr(learning_module, "attribute_read_outcomes", counting_attribute)

    empty_csv = (
        "Title,Author,My Rating,Date Read,Date Added,Exclusive Shelf,ISBN13\n"
    ).encode("utf-8")
    assert import_goodreads_csv(empty_csv) == 0

    empty_rss_xml = b"""<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel></channel></rss>"""

    async def fake_empty_rss(url: str, **kwargs):
        return empty_rss_xml, "application/rss+xml"

    monkeypatch.setattr(ingestion, "fetch_bytes", fake_empty_rss)
    assert (
        asyncio.run(
            import_goodreads_rss("https://www.goodreads.com/review/list_rss/12345?key=secret&shelf=read")
        )
        == 0
    )
    assert attribution_calls == 2
    with connect() as con:
        demo_count = con.execute(
            "SELECT COUNT(*) FROM reads WHERE source='demo'"
        ).fetchone()[0]
    assert demo_count > 0

    shelf_only_csv = (
        "Title,Author,My Rating,Date Read,Date Added,Exclusive Shelf,ISBN13\n"
        "Queue Only,Queue Author,0,,2026/02/01,to-read,\n"
    ).encode("utf-8")
    assert import_goodreads_csv(shelf_only_csv) == 0
    with connect() as con:
        demo_after_shelf_csv = con.execute(
            "SELECT COUNT(*) FROM reads WHERE source='demo'"
        ).fetchone()[0]
    assert demo_after_shelf_csv == 0


def test_unrated_rss_and_csv_syncs_normalize_zero_and_preserve_existing_and_fractional_ratings(
    tmp_path: Path, monkeypatch
) -> None:
    from afterword_engine.database import connect
    from afterword_engine.ingestion import import_csv, import_goodreads_csv, import_goodreads_rss

    db_path = tmp_path / "preserve_ratings.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)

    storygraph_initial = (
        "Title,Authors,ISBN/UID,Read Status,Last Date Read,Star Rating\n"
        "Piranesi,Susanna Clarke,9781635575637,read,2025/08/12,4.75\n"
        "Quarter Star Trial,Experimental Writer,,read,2025/08/15,0.25\n"
    ).encode("utf-8")
    assert import_csv(storygraph_initial) == {"imported": 2, "source": "storygraph_csv"}

    rss_unrated = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Piranesi</title>
        <author_name>Susanna Clarke</author_name>
        <user_rating>0</user_rating>
        <user_read_at>2025/08/12</user_read_at>
        <isbn13>9781635575637</isbn13>
      </item>
      <item>
        <title>Quarter Star Trial</title>
        <author_name>Experimental Writer</author_name>
        <user_rating>0</user_rating>
        <user_read_at>2025/08/15</user_read_at>
        <isbn13>9780306406157</isbn13>
      </item>
      <item>
        <title>Fresh Unrated RSS Read</title>
        <author_name>Reader Author</author_name>
        <user_rating>0</user_rating>
        <user_read_at>2025/09/01</user_read_at>
      </item>
      <item>
        <title>Negative RSS Read</title>
        <author_name>Reader Author</author_name>
        <user_rating>-1</user_rating>
        <user_read_at>2025/09/02</user_read_at>
      </item>
    </channel></rss>"""

    current_xml = rss_unrated

    async def fake_fetch_bytes(url: str, **kwargs):
        return current_xml, "application/rss+xml"

    monkeypatch.setattr(ingestion, "fetch_bytes", fake_fetch_bytes)
    assert (
        asyncio.run(
            import_goodreads_rss("https://www.goodreads.com/review/list_rss/12345?key=secret&shelf=read")
        )
        == 4
    )

    with connect() as con:
        rows_after_rss = {
            r["title"]: (r["rating"], r["isbn"])
            for r in con.execute("SELECT title, rating, isbn FROM reads").fetchall()
        }
    assert rows_after_rss == {
        "Piranesi": (4.75, "9781635575637"),
        "Quarter Star Trial": (0.25, "9780306406157"),
        "Fresh Unrated RSS Read": (None, None),
        "Negative RSS Read": (None, None),
    }

    unrated_goodreads_csv = (
        "Title,Author,Additional Authors,My Rating,Date Read,Exclusive Shelf,ISBN13\n"
        "Piranesi,Susanna Clarke, Foreword Writer,0,2025/08/12,read,=\"9781635575637\"\n"
        "Quarter Star Trial,Experimental Writer,,0,2025/08/15,read,=\"9780306406157\"\n"
    ).encode("utf-8")
    assert import_goodreads_csv(unrated_goodreads_csv) == 2

    unrated_storygraph_csv = (
        "Title,Authors,ISBN/UID,Read Status,Last Date Read,Star Rating\n"
        "Piranesi,Susanna Clarke,9781635575637,read,2025/08/12,\n"
    ).encode("utf-8")
    assert import_csv(unrated_storygraph_csv) == {"imported": 1, "source": "storygraph_csv"}

    with connect() as con:
        rows_after_csv = {
            r["title"]: (r["rating"], r["additional_authors"])
            for r in con.execute("SELECT title, rating, additional_authors FROM reads").fetchall()
        }
    assert rows_after_csv["Piranesi"] == (4.75, "Foreword Writer")
    assert rows_after_csv["Quarter Star Trial"] == (0.25, "")

    current_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Fresh Unrated RSS Read</title>
        <author_name>Reader Author</author_name>
        <user_rating>5</user_rating>
        <user_read_at>2025/09/01</user_read_at>
      </item>
    </channel></rss>"""
    assert (
        asyncio.run(
            import_goodreads_rss("https://www.goodreads.com/review/list_rss/12345?key=secret&shelf=read")
        )
        == 1
    )
    with connect() as con:
        updated_rating = con.execute(
            "SELECT rating FROM reads WHERE title='Fresh Unrated RSS Read'"
        ).fetchone()["rating"]
    assert updated_rating == 5.0


def test_purge_deleted_shelf_evidence_does_not_collide_with_remaining_or_read_series_sequels(
    tmp_path: Path, monkeypatch
) -> None:
    from afterword_engine.database import connect, transaction
    from afterword_engine.main import tracked_recommendations

    db_path = tmp_path / "sequel_shelf_purge.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)

    with transaction() as con:
        con.execute(
            "INSERT INTO sources(id, name, url, kind, enabled) "
            "VALUES(999, 'Curated', 'https://example.com/feed', 'rss', 1)"
        )
        for cid, title in (
            (201, "The Dark Tower: The Gunslinger"),
            (202, "The Dark Tower: The Drawing of the Three"),
        ):
            con.execute(
                "INSERT INTO candidates(id, source_id, title, author, description, genres, status, normalized_key) "
                "VALUES(?, 999, ?, 'Stephen King', 'Dark fantasy', '[\"fantasy\"]', 'new', ?)",
                (cid, title, normalize_key(title, "Stephen King")),
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted', quality_score=0.95, "
                "metadata_confidence=1.0 WHERE candidate_id=?",
                (cid,),
            )

    csv_initial = (
        "Title,Author,My Rating,Date Read,Date Added,Exclusive Shelf,ISBN13\n"
        "The Dark Tower: The Waste Lands,Stephen King,5,2025/05/01,2025/04/01,read,\n"
        "The Dark Tower: The Gunslinger,Stephen King,0,,2026/01/10,to-read,\n"
        "The Dark Tower: The Drawing of the Three,Stephen King,0,,2026/01/11,to-read,\n"
    ).encode("utf-8")
    assert import_goodreads_csv(csv_initial) == 1

    # Score & serve Gunslinger first, then score & serve Drawing of the Three separately.
    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected' WHERE id=202")
    assert asyncio.run(score_all("local", "hashing-768")) == 1
    with connect() as con:
        _, gunslinger_run = tracked_recommendations(
            status="recommended", limit=10, offset=0, connection=con
        )
        gunslinger_batch = con.execute(
            "SELECT score_batch_id FROM candidates WHERE id=201"
        ).fetchone()[0]

    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected' WHERE id=201")
        con.execute("UPDATE candidates SET status='new', score=0.0 WHERE id=202")
    assert asyncio.run(score_all("local", "hashing-768")) == 1
    with connect() as con:
        _, drawing_run = tracked_recommendations(
            status="recommended", limit=10, offset=0, connection=con
        )
        drawing_batch = con.execute(
            "SELECT score_batch_id FROM candidates WHERE id=202"
        ).fetchone()[0]

    # Re-import CSV dropping Gunslinger from to-read while keeping Waste Lands (read) and Drawing (to-read).
    import zlib

    monkeypatch.setattr(
        zlib,
        "decompress",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("zlib.decompress must not be called during indexed shelf purge")
        ),
    )
    csv_after = (
        "Title,Author,My Rating,Date Read,Date Added,Exclusive Shelf,ISBN13\n"
        "The Dark Tower: The Waste Lands,Stephen King,5,2025/05/01,2025/04/01,read,\n"
        "The Dark Tower: The Drawing of the Three,Stephen King,0,,2026/01/11,to-read,\n"
    ).encode("utf-8")
    assert import_goodreads_csv(csv_after) == 1

    with connect() as con:
        assert (
            con.execute(
                "SELECT 1 FROM scoring_batches WHERE id=?", (gunslinger_batch,)
            ).fetchone()
            is None
        )
        assert (
            con.execute(
                "SELECT 1 FROM recommendation_runs WHERE id=?", (gunslinger_run,)
            ).fetchone()
            is not None
        )
        assert (
            con.execute(
                "SELECT 1 FROM recommendation_run_evidence WHERE run_id=?",
                (gunslinger_run,),
            ).fetchone()
            is None
        )
        assert (
            con.execute(
                "SELECT 1 FROM scoring_batches WHERE id=?", (drawing_batch,)
            ).fetchone()
            is not None
        )
        assert (
            con.execute(
                "SELECT 1 FROM recommendation_runs WHERE id=?", (drawing_run,)
            ).fetchone()
            is not None
        )


def test_source_scoped_shelf_replacement_and_import_provenance(
    tmp_path: Path, monkeypatch
) -> None:
    from afterword_engine.database import connect, transaction
    from afterword_engine.ingestion import import_csv
    from afterword_engine.main import GoodreadsRSSSettingsIn, update_goodreads_rss_settings

    db_path = tmp_path / "source_scoped_provenance.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=True)

    rss_url = "https://www.goodreads.com/review/list_rss/12345?key=secret&shelf=read"
    with transaction() as con:
        demo_book = dict(
            con.execute("SELECT title, author FROM reads WHERE source='demo' LIMIT 1").fetchone()
        )
        con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source) "
            "VALUES('Manual Provenance Book', 'Manual Author', 4.0, '2025/01/10', 'manual')"
        )
        con.executemany(
            "INSERT INTO goodreads_shelf_items(shelf, source, title, author, isbn, added_at) "
            "VALUES(?, ?, ?, ?, ?, ?)",
            [
                ("to-read", "legacy", "Legacy Queued", "Legacy Author", "9780140449136", "2024/05/01"),
                ("to-read", "goodreads_csv", "CSV Old Queued", "CSV Author", "9780306406157", "2025/01/01"),
                ("currently-reading", "goodreads_rss", "RSS Active Book", "RSS Author", "9780593135204", "2026/01/05"),
            ],
        )

    goodreads_csv = (
        "Title,Author,Additional Authors,My Rating,Date Read,Date Added,Exclusive Shelf,ISBN13\n"
        f"{demo_book['title']},{demo_book['author']},,5,2025/03/01,2025/02/20,read,\n"
        "Manual Provenance Book,Manual Author,Coauthor Credit,5,2025/01/12,2025/01/01,read,\n"
        "Goodreads Provenance Book,GR Author,,4,2025/04/10,2025/04/01,read,=\"9780441172719\"\n"
        "CSV Replacement Queued,CSV Author,,0,,2026/02/01,to-read,\n"
    ).encode("utf-8")
    assert import_csv(goodreads_csv) == {"imported": 3, "source": "goodreads_csv"}

    storygraph_csv = (
        "Title,Authors,ISBN/UID,Read Status,Last Date Read,Star Rating\n"
        "StoryGraph Provenance Book,SG Author,9780553418026,read,2025/06/15,4.5\n"
        "\"Goodreads Provenance Book (Chronicles, #1)\",GR Author,,read,2025/04/15,\n"
    ).encode("utf-8")
    assert import_csv(storygraph_csv) == {"imported": 2, "source": "storygraph_csv"}

    rss_read_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>RSS Provenance Book</title>
        <author_name>RSS Reader</author_name>
        <user_rating>3</user_rating>
        <user_read_at>2025/07/20</user_read_at>
      </item>
      <item>
        <title>StoryGraph Provenance Book</title>
        <author_name>SG Author</author_name>
        <user_rating>0</user_rating>
        <user_read_at>2025/06/15</user_read_at>
      </item>
    </channel></rss>"""

    rss_to_read_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>RSS Fresh To Read</title>
        <author_name>RSS Author</author_name>
      </item>
    </channel></rss>"""
    empty_rss_xml = b"""<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel></channel></rss>"""

    async def fake_rss_fetch(url: str, **kwargs):
        if "shelf=read" in url:
            return rss_read_xml, "application/rss+xml"
        if "shelf=to-read" in url:
            return rss_to_read_xml, "application/rss+xml"
        return empty_rss_xml, "application/rss+xml"

    monkeypatch.setattr(ingestion, "fetch_bytes", fake_rss_fetch)
    assert asyncio.run(import_goodreads_rss(rss_url)) == 2
    assert asyncio.run(import_goodreads_shelves(rss_url)) == {
        "to-read": 1,
        "currently-reading": 0,
    }

    with connect() as con:
        read_sources = {
            r["title"]: r["source"]
            for r in con.execute("SELECT title, source FROM reads").fetchall()
        }
        shelves_after_rss = [
            (r["source"], r["shelf"], r["title"])
            for r in con.execute(
                "SELECT source, shelf, title FROM goodreads_shelf_items ORDER BY source, shelf, title"
            ).fetchall()
        ]

    assert "demo" not in read_sources.values()
    assert read_sources[demo_book["title"]] == "goodreads_csv"
    assert read_sources["Manual Provenance Book"] == "manual"
    assert read_sources["Goodreads Provenance Book"] == "goodreads_csv"
    assert read_sources["StoryGraph Provenance Book"] == "storygraph_csv"
    assert read_sources["RSS Provenance Book"] == "goodreads_rss"
    assert shelves_after_rss == [
        ("goodreads_csv", "to-read", "CSV Replacement Queued"),
        ("goodreads_rss", "to-read", "RSS Fresh To Read"),
    ]

    # Empty CSV with `Exclusive Shelf` clears CSV shelves while preserving RSS shelves;
    # clearing RSS settings clears RSS shelves while preserving CSV shelves.
    empty_goodreads_shelves_csv = (
        "Title,Author,My Rating,Date Read,Date Added,Exclusive Shelf,ISBN13\n"
    ).encode("utf-8")
    assert import_csv(empty_goodreads_shelves_csv) == {
        "imported": 0,
        "source": "goodreads_csv",
    }
    with connect() as con:
        assert [
            (r["source"], r["title"])
            for r in con.execute("SELECT source, title FROM goodreads_shelf_items").fetchall()
        ] == [("goodreads_rss", "RSS Fresh To Read")]

    reseed_csv = (
        "Title,Author,My Rating,Date Read,Date Added,Exclusive Shelf,ISBN13\n"
        "CSV Survived RSS Clear,CSV Author,0,,2026/02/10,to-read,\n"
    ).encode("utf-8")
    assert import_csv(reseed_csv) == {"imported": 0, "source": "goodreads_csv"}
    with transaction() as con:
        con.execute(
            "INSERT OR REPLACE INTO settings(key, value) VALUES('goodreads_rss_url', ?)",
            (seal(rss_url),),
        )
    update_goodreads_rss_settings(GoodreadsRSSSettingsIn(url=""))
    with connect() as con:
        assert [
            (r["source"], r["title"])
            for r in con.execute("SELECT source, title FROM goodreads_shelf_items").fetchall()
        ] == [("goodreads_csv", "CSV Survived RSS Clear")]

    # When `goodreads_shelf_items` permits additional tracker sources, `_persist_imported_history`
    # and `_csv_shelf_persistence_scope` preserve per-tracker shelf provenance and replacement scope.
    widened_db = tmp_path / "widened_tracker_shelves.db"
    monkeypatch.setattr(settings, "db", str(widened_db))
    initialize(seed_demo=False)
    with transaction() as con:
        con.execute("DROP TABLE goodreads_shelf_items")
        con.execute(
            "CREATE TABLE goodreads_shelf_items ("
            "id INTEGER PRIMARY KEY, "
            "shelf TEXT NOT NULL CHECK(shelf IN ('to-read', 'currently-reading')), "
            "source TEXT NOT NULL DEFAULT 'goodreads_csv' "
            "CHECK(source IN ('goodreads_csv', 'goodreads_rss', 'storygraph_csv', 'bookwyrm_csv', 'legacy')), "
            "title TEXT NOT NULL, "
            "author TEXT NOT NULL, "
            "isbn TEXT, "
            "openlibrary_work_id TEXT, "
            "added_at TEXT, "
            "updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, "
            "additional_authors TEXT NOT NULL DEFAULT '', "
            "UNIQUE(source, title, author)"
            ")"
        )
        con.executemany(
            "INSERT INTO goodreads_shelf_items(shelf, source, title, author) VALUES(?, ?, ?, ?)",
            [
                ("to-read", "legacy", "Legacy Item", "Author L"),
                ("to-read", "goodreads_csv", "Goodreads Item", "Author G"),
                ("currently-reading", "goodreads_rss", "RSS Item", "Author R"),
                ("to-read", "storygraph_csv", "Old StoryGraph Item", "Author S"),
                ("to-read", "bookwyrm_csv", "Old BookWyrm Item", "Author B"),
            ],
        )

    sg_scoped_csv = (
        "Title,Authors,ISBN/UID,Read Status,Date Added,Last Date Read,Star Rating\n"
        "New StoryGraph Queue,Author S,9780593135204,to-read,2026/03/01,,\n"
    ).encode("utf-8")
    assert import_csv(sg_scoped_csv) == {"imported": 0, "source": "storygraph_csv"}

    ingestion._persist_imported_history(
        [("shelf", [("currently-reading", "New BookWyrm Active", "Author B", "", None, "2026/03/02")])],
        read_count=0,
        csv_source="bookwyrm_csv",
        replace_shelves=True,
    )

    with connect() as con:
        scoped_rows = [
            (r["source"], r["shelf"], r["title"])
            for r in con.execute(
                "SELECT source, shelf, title FROM goodreads_shelf_items ORDER BY source, title"
            ).fetchall()
        ]
    assert scoped_rows == [
        ("bookwyrm_csv", "currently-reading", "New BookWyrm Active"),
        ("goodreads_csv", "to-read", "Goodreads Item"),
        ("goodreads_rss", "currently-reading", "RSS Item"),
        ("legacy", "to-read", "Legacy Item"),
        ("storygraph_csv", "to-read", "New StoryGraph Queue"),
    ]


def test_unrated_refresh_preserves_ratings_dates_provenance_and_attributed_outcomes(
    tmp_path: Path, monkeypatch
) -> None:
    from afterword_engine.database import connect, transaction
    from afterword_engine.ingestion import import_csv
    from afterword_engine.main import tracked_recommendations

    db_path = tmp_path / "unrated_refresh_full.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)

    with transaction() as con:
        con.execute(
            "INSERT INTO sources(id, name, url, kind, enabled) "
            "VALUES(999, 'Curated', 'https://example.com/feed', 'rss', 1)"
        )
        con.execute(
            "INSERT INTO candidates(id, source_id, title, author, description, genres, status, normalized_key) "
            "VALUES(401, 999, 'Piranesi', 'Susanna Clarke', 'Labyrinthine house', '[\"fantasy\"]', 'new', ?)",
            (normalize_key("Piranesi", "Susanna Clarke"),),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted', quality_score=0.95, "
            "metadata_confidence=1.0 WHERE candidate_id=401"
        )
        con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source) "
            "VALUES('Anchor Fantasy Seed', 'Seed Author', 5.0, '2024/01/10', 'goodreads_csv')"
        )

    assert asyncio.run(score_all("local", "hashing-768")) == 1
    with connect() as con:
        recs, run_id = tracked_recommendations(
            status="recommended", limit=10, offset=0, connection=con
        )
    assert [r["id"] for r in recs] == [401]
    with transaction() as con:
        con.execute(
            "UPDATE recommendation_runs SET created_at='2025-08-01T10:00:00+00:00' WHERE id=?",
            (run_id,),
        )
        con.execute(
            "UPDATE recommendation_impressions SET presented_at='2025-08-01T10:00:00+00:00', "
            "visible_at=NULL WHERE candidate_id=401 AND run_id=?",
            (run_id,),
        )

    initial_sg = (
        "Title,Authors,ISBN/UID,Read Status,Last Date Read,Star Rating\n"
        "Piranesi,Susanna Clarke,9781635575637,read,2025/08/12,4.75\n"
        "Sub Star Study,Trial Writer,9780306406157,read,2025/08/14,0.25\n"
    ).encode("utf-8")
    assert import_csv(initial_sg) == {"imported": 2, "source": "storygraph_csv"}

    unrated_rss = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Piranesi</title>
        <author_name>Susanna Clarke</author_name>
        <user_rating>0</user_rating>
      </item>
      <item>
        <title>Sub Star Study</title>
        <author_name>Trial Writer</author_name>
        <user_rating></user_rating>
      </item>
      <item>
        <title>Anchor Fantasy Seed</title>
        <author_name>Seed Author</author_name>
      </item>
    </channel></rss>"""

    async def fake_unrated_rss(url: str, **kwargs):
        return unrated_rss, "application/rss+xml"

    monkeypatch.setattr(ingestion, "fetch_bytes", fake_unrated_rss)
    assert (
        asyncio.run(
            import_goodreads_rss("https://www.goodreads.com/review/list_rss/12345?key=secret&shelf=read")
        )
        == 3
    )

    unrated_gr_csv = (
        "Title,Author,Additional Authors,My Rating,Date Read,Exclusive Shelf,ISBN13\n"
        "Piranesi,Susanna Clarke,Introduction Author,0,,read,=\"\"\n"
        "Sub Star Study,Trial Writer,,,2025/08/14,read,=\"\"\n"
    ).encode("utf-8")
    assert import_goodreads_csv(unrated_gr_csv) == 2

    unrated_sg_csv = (
        "Title,Authors,ISBN/UID,Read Status,Last Date Read,Star Rating\n"
        "\"Piranesi (World, #1)\",Susanna Clarke,,read,,0\n"
        "Sub Star Study,Trial Writer,,read,,\n"
    ).encode("utf-8")
    assert import_csv(unrated_sg_csv) == {"imported": 2, "source": "storygraph_csv"}

    with connect() as con:
        reads_state = {
            r["title"]: (
                r["rating"],
                r["read_at"],
                r["isbn"],
                r["additional_authors"],
                r["source"],
            )
            for r in con.execute(
                "SELECT title, rating, read_at, isbn, additional_authors, source FROM reads"
            ).fetchall()
        }
        outcome = con.execute(
            "SELECT e.value, o.label, o.label_kind "
            "FROM recommendation_events e "
            "JOIN recommendation_outcomes o ON o.event_id = e.id "
            "WHERE e.event_key LIKE 'read:%' AND e.candidate_id=401"
        ).fetchone()

    assert reads_state == {
        "Anchor Fantasy Seed": (5.0, "2024/01/10", None, "", "goodreads_csv"),
        "Piranesi": (4.75, "2025/08/12", "9781635575637", "Introduction Author", "storygraph_csv"),
        "Sub Star Study": (0.25, "2025/08/14", "9780306406157", "", "storygraph_csv"),
    }
    assert tuple(outcome) == (4.75, 1.0, "rating_positive")


def test_verified_metadata_and_field_provenance_survive_unchanged_isbn_across_imports(
    tmp_path: Path, monkeypatch
) -> None:
    from afterword_engine.database import connect, transaction
    from afterword_engine.identity import read_metadata_identity_hash
    from afterword_engine.ingestion import import_csv

    db_path = tmp_path / "unchanged_isbn_verified_metadata.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)

    initial_csv = (
        "Title,Author,Additional Authors,My Rating,Date Read,Date Added,Exclusive Shelf,ISBN13\n"
        "Good Omens,Neil Gaiman,,4,2025/05/01,2025/04/01,read,=\"9780060853983\"\n"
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
        seeded_read = dict(
            con.execute("SELECT * FROM reads WHERE title='Good Omens'").fetchone()
        )
        read_id = int(seeded_read["id"])
        expected_hash = read_metadata_identity_hash(seeded_read)
        con.execute(
            "INSERT INTO read_metadata("
            "read_id, verified_work_id, identity_provider, identity_provider_id, "
            "identity_evidence, metadata_provenance, identity_hash, description, "
            "description_kind, genres, metadata_checked_at"
            ") VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                read_id,
                "/works/OL262458W",
                "openlibrary",
                "9780060853983",
                '{"matched_by":"isbn"}',
                '{"description":"openlibrary","genres":"openlibrary"}',
                expected_hash,
                "Verified apocalypse comedy synopsis.",
                "work_description",
                '["Fantasy","Humor"]',
                checked_at,
            ),
        )
        con.executemany(
            "INSERT INTO metadata_field_provenance("
            "entity_type, entity_id, field, provider, provider_id, confidence, source_payload"
            ") VALUES('read', ?, ?, 'openlibrary', '/works/OL262458W', 0.98, '{\"isbn\":\"9780060853983\"}')",
            [(read_id, "description"), (read_id, "genres")],
        )

    def assert_verified_metadata_intact() -> None:
        with connect() as con:
            current_read = dict(
                con.execute("SELECT * FROM reads WHERE id=?", (read_id,)).fetchone()
            )
            meta = con.execute(
                "SELECT verified_work_id, identity_provider, identity_provider_id, "
                "identity_hash, description, genres, metadata_checked_at "
                "FROM read_metadata WHERE read_id=?",
                (read_id,),
            ).fetchone()
            provenance_fields = [
                r["field"]
                for r in con.execute(
                    "SELECT field FROM metadata_field_provenance "
                    "WHERE entity_type='read' AND entity_id=? ORDER BY field",
                    (read_id,),
                ).fetchall()
            ]
        assert current_read["isbn"] == "9780060853983"
        assert current_read["openlibrary_work_id"] == "/works/OL262458W"
        assert current_read["openlibrary_lookup_attempted_at"] == attempted_at
        assert read_metadata_identity_hash(current_read) == expected_hash
        assert tuple(meta) == (
            "/works/OL262458W",
            "openlibrary",
            "9780060853983",
            expected_hash,
            "Verified apocalypse comedy synopsis.",
            '["Fantasy","Humor"]',
            checked_at,
        )
        assert provenance_fields == ["description", "genres"]

    # 1) Goodreads CSV refresh with identical ISBN-13, equivalent ISBN-10, and omitted ISBN.
    for gr_isbn, gr_isbn13, rating_str in (
        ('=""', '="9780060853983"', "5"),
        ('="0060853980"', '=""', "0"),
        ('=""', '=""', "0"),
    ):
        gr_refresh = (
            "Title,Author,Additional Authors,My Rating,Date Read,Exclusive Shelf,ISBN,ISBN13\n"
            f"Good Omens,Neil Gaiman,Terry Pratchett,{rating_str},2025/05/02,read,{gr_isbn},{gr_isbn13}\n"
        ).encode("utf-8")
        assert import_goodreads_csv(gr_refresh) == 1
        assert_verified_metadata_intact()

    # 2) StoryGraph CSV refresh with identical ISBN-13, ISBN-10, blank ISBN, and series-tagged variant.
    for sg_title, sg_isbn in (
        ("Good Omens", "9780060853983"),
        ("Good Omens", "0060853980"),
        ("Good Omens", ""),
        ("Good Omens (Ineffable, #1)", "9780060853976"),
    ):
        sg_refresh = (
            "Title,Authors,ISBN/UID,Read Status,Last Date Read,Star Rating\n"
            f"\"{sg_title}\",\"Neil Gaiman, Terry Pratchett\",{sg_isbn},read,2025/05/03,4.75\n"
        ).encode("utf-8")
        assert import_csv(sg_refresh) == {"imported": 1, "source": "storygraph_csv"}
        assert_verified_metadata_intact()

    # 3) Goodreads RSS refresh with identical ISBN-13 and omitted ISBN, plus helper empty-string ISBN.
    rss_url = "https://www.goodreads.com/review/list_rss/12345?key=secret&shelf=read"
    for isbn_tag in ("<isbn13>9780060853983</isbn13>", "<isbn13></isbn13>", ""):
        rss_payload = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            "<rss version=\"2.0\"><channel><item>"
            "<title>Good Omens</title>"
            "<author_name>Neil Gaiman</author_name>"
            "<user_rating>0</user_rating>"
            "<user_read_at>2025/05/04</user_read_at>"
            f"{isbn_tag}"
            "</item></channel></rss>"
        ).encode("utf-8")

        async def fake_rss(url: str, payload: bytes = rss_payload, **kwargs):
            return payload, "application/rss+xml"

        monkeypatch.setattr(ingestion, "fetch_bytes", fake_rss)
        assert asyncio.run(import_goodreads_rss(rss_url)) == 1
        assert_verified_metadata_intact()

    with transaction() as con:
        ingestion._upsert_imported_reads(
            con,
            [("Good Omens", "Neil Gaiman", "", None, "", "", "goodreads_rss")],
        )
    assert_verified_metadata_intact()

    # 4) CSV refresh with a different edition ISBN preserves the existing valid ISBN
    #    and verified metadata via `_reconcile_csv_read_rows`, whereas an RSS sync
    #    delivering a changed non-null ISBN updates `isbn` and clears work ID, lookup
    #    timestamp, `read_metadata`, and read `metadata_field_provenance`.
    different_edition_csv = (
        "Title,Author,Additional Authors,My Rating,Date Read,Exclusive Shelf,ISBN13\n"
        "Good Omens,Neil Gaiman,Terry Pratchett,5,2025/05/05,read,=\"9780060853976\"\n"
    ).encode("utf-8")
    assert import_goodreads_csv(different_edition_csv) == 1
    assert_verified_metadata_intact()

    changed_isbn_rss = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Good Omens</title>
        <author_name>Neil Gaiman</author_name>
        <user_rating>5</user_rating>
        <user_read_at>2025/05/05</user_read_at>
        <isbn13>9780060853976</isbn13>
      </item>
    </channel></rss>"""

    async def fake_changed_isbn_rss(url: str, **kwargs):
        return changed_isbn_rss, "application/rss+xml"

    monkeypatch.setattr(ingestion, "fetch_bytes", fake_changed_isbn_rss)
    assert asyncio.run(import_goodreads_rss(rss_url)) == 1
    with connect() as con:
        updated_read = dict(
            con.execute("SELECT * FROM reads WHERE id=?", (read_id,)).fetchone()
        )
        remaining_meta = con.execute(
            "SELECT COUNT(*) FROM read_metadata WHERE read_id=?", (read_id,)
        ).fetchone()[0]
        remaining_prov = con.execute(
            "SELECT COUNT(*) FROM metadata_field_provenance WHERE entity_type='read' AND entity_id=?",
            (read_id,),
        ).fetchone()[0]
    assert updated_read["isbn"] == "9780060853976"
    assert updated_read["openlibrary_work_id"] == ""
    assert updated_read["openlibrary_lookup_attempted_at"] is None
    assert remaining_meta == 0
    assert remaining_prov == 0


def test_interrupted_transactions_roll_back_reads_shelf_deletions_and_evidence(
    tmp_path: Path, monkeypatch
) -> None:
    import afterword_engine.learning as learning_module
    from afterword_engine.database import connect, transaction
    from afterword_engine.identity import read_metadata_identity_hash
    from afterword_engine.ingestion import import_csv
    from afterword_engine.main import (
        GoodreadsRSSSettingsIn,
        tracked_recommendations,
        update_goodreads_rss_settings,
    )

    db_path = tmp_path / "interrupted_rollback.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=True)

    rss_url = "https://www.goodreads.com/review/list_rss/12345?key=secret&shelf=read"
    with transaction() as con:
        con.execute(
            "INSERT OR REPLACE INTO settings(key, value) VALUES('goodreads_rss_url', ?)",
            (seal(rss_url),),
        )
        con.execute(
            "INSERT INTO sources(id, name, url, kind, enabled) "
            "VALUES(999, 'Curated', 'https://example.com/feed', 'rss', 1)"
        )
        for cid, title, author in (
            (501, "CSV Removed Boosted", "Author CSV"),
            (502, "RSS Removed Boosted", "Author RSS"),
        ):
            con.execute(
                "INSERT INTO candidates(id, source_id, title, author, description, genres, status, normalized_key) "
                "VALUES(?, 999, ?, ?, 'Speculative adventure', '[\"science fiction\"]', 'new', ?)",
                (cid, title, author, normalize_key(title, author)),
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted', quality_score=0.95, "
                "metadata_confidence=1.0 WHERE candidate_id=?",
                (cid,),
            )
        con.execute(
            "INSERT INTO reads(title, author, rating, read_at, isbn, openlibrary_work_id, "
            "openlibrary_lookup_attempted_at, source) "
            "VALUES('Existing Verified Read', 'Verified Author', 4.5, '2025/02/01', "
            "'9780140449136', '/works/OL999W', '2026-03-01T00:00:00+00:00', 'storygraph_csv')"
        )
        verified_read = dict(
            con.execute(
                "SELECT * FROM reads WHERE title='Existing Verified Read'"
            ).fetchone()
        )
        verified_read_id = int(verified_read["id"])
        con.execute(
            "INSERT INTO read_metadata(read_id, verified_work_id, identity_provider, "
            "identity_provider_id, identity_hash, description) VALUES(?, '/works/OL999W', "
            "'openlibrary', '9780140449136', ?, 'Verified baseline metadata.')",
            (verified_read_id, read_metadata_identity_hash(verified_read)),
        )
        con.execute(
            "INSERT INTO metadata_field_provenance(entity_type, entity_id, field, provider, "
            "provider_id, confidence) VALUES('read', ?, 'description', 'openlibrary', '/works/OL999W', 0.95)",
            (verified_read_id,),
        )
        con.executemany(
            "INSERT INTO goodreads_shelf_items(shelf, source, title, author, isbn) "
            "VALUES(?, ?, ?, ?, ?)",
            [
                ("to-read", "goodreads_csv", "CSV Removed Boosted", "Author CSV", "9780441172719"),
                ("currently-reading", "goodreads_csv", "CSV Promoted Book", "Author Promo", "9780553418026"),
                ("to-read", "goodreads_rss", "RSS Removed Boosted", "Author RSS", "9780593135204"),
                ("currently-reading", "goodreads_rss", "RSS Promoted Book", "Author RSS Promo", "9780306406157"),
            ],
        )

    # Score & serve candidate 501 (CSV shelf evidence) and candidate 502 (RSS shelf evidence) in distinct batches/runs.
    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected' WHERE id!=501")
    assert asyncio.run(score_all("local", "hashing-768")) == 1
    with connect() as con:
        _, csv_run_id = tracked_recommendations(
            status="recommended", limit=10, offset=0, connection=con
        )
        csv_batch_id = con.execute(
            "SELECT score_batch_id FROM candidates WHERE id=501"
        ).fetchone()[0]

    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected' WHERE id=501")
        con.execute("UPDATE candidates SET status='new', score=0.0 WHERE id=502")
    assert asyncio.run(score_all("local", "hashing-768")) == 1
    with connect() as con:
        _, rss_run_id = tracked_recommendations(
            status="recommended", limit=10, offset=0, connection=con
        )
        rss_batch_id = con.execute(
            "SELECT score_batch_id FROM candidates WHERE id=502"
        ).fetchone()[0]

    def snapshot_db_state() -> dict:
        with connect() as con:
            return {
                "reads": [
                    tuple(r)
                    for r in con.execute(
                        "SELECT id, title, author, rating, read_at, isbn, openlibrary_work_id, "
                        "openlibrary_lookup_attempted_at, source FROM reads ORDER BY id"
                    ).fetchall()
                ],
                "read_metadata": [
                    tuple(r)
                    for r in con.execute(
                        "SELECT read_id, verified_work_id, description FROM read_metadata ORDER BY read_id"
                    ).fetchall()
                ],
                "provenance": [
                    tuple(r)
                    for r in con.execute(
                        "SELECT entity_type, entity_id, field FROM metadata_field_provenance ORDER BY id"
                    ).fetchall()
                ],
                "shelves": [
                    tuple(r)
                    for r in con.execute(
                        "SELECT id, shelf, source, title, author, isbn FROM goodreads_shelf_items ORDER BY id"
                    ).fetchall()
                ],
                "batches": [
                    r[0]
                    for r in con.execute(
                        "SELECT id FROM scoring_batches ORDER BY id"
                    ).fetchall()
                ],
                "runs": [
                    r[0]
                    for r in con.execute(
                        "SELECT id FROM recommendation_runs ORDER BY id"
                    ).fetchall()
                ],
                "run_evidence": [
                    r[0]
                    for r in con.execute(
                        "SELECT run_id FROM recommendation_run_evidence ORDER BY run_id"
                    ).fetchall()
                ],
                "candidate_batches": [
                    tuple(r)
                    for r in con.execute(
                        "SELECT id, score_batch_id FROM candidates WHERE id IN (501, 502) ORDER BY id"
                    ).fetchall()
                ],
                "rss_setting": con.execute(
                    "SELECT value FROM settings WHERE key='goodreads_rss_url'"
                ).fetchone()[0],
            }

    baseline_state = snapshot_db_state()
    assert any(r[8] == "demo" for r in baseline_state["reads"])
    assert csv_batch_id in baseline_state["batches"]
    assert rss_batch_id in baseline_state["batches"]
    assert csv_run_id in baseline_state["runs"]
    assert rss_run_id in baseline_state["runs"]

    # 1) Interrupted `import_csv` after demo purge, shelf clear, promoted shelf delete,
    #    read insert/conflict update, and `purge_deleted_shelf_evidence` have executed on `con`.
    original_attribute_outcomes = learning_module.attribute_read_outcomes
    saw_mid_tx_csv_mutations = False

    def interrupt_csv_after_evidence_purge(con) -> None:
        nonlocal saw_mid_tx_csv_mutations
        assert (
            con.execute("SELECT COUNT(*) FROM reads WHERE source='demo'").fetchone()[0]
            == 0
        )
        assert (
            con.execute(
                "SELECT COUNT(*) FROM goodreads_shelf_items WHERE source='goodreads_csv'"
            ).fetchone()[0]
            == 1
        )
        assert (
            con.execute(
                "SELECT 1 FROM scoring_batches WHERE id=?", (csv_batch_id,)
            ).fetchone()
            is None
        )
        assert (
            con.execute(
                "SELECT 1 FROM recommendation_runs WHERE id=?", (csv_run_id,)
            ).fetchone()
            is not None
        )
        assert (
            con.execute(
                "SELECT 1 FROM recommendation_run_evidence WHERE run_id=?", (csv_run_id,)
            ).fetchone()
            is None
        )
        assert (
            con.execute(
                "SELECT COUNT(*) FROM read_metadata WHERE read_id=?", (verified_read_id,)
            ).fetchone()[0]
            == 1
        )
        assert (
            con.execute(
                "SELECT rating FROM reads WHERE id=?", (verified_read_id,)
            ).fetchone()[0]
            == 2.0
        )
        saw_mid_tx_csv_mutations = True
        raise RuntimeError("interrupted csv transaction")

    monkeypatch.setattr(
        learning_module, "attribute_read_outcomes", interrupt_csv_after_evidence_purge
    )
    interrupted_csv = (
        "Title,Author,My Rating,Date Read,Date Added,Exclusive Shelf,ISBN13\n"
        "CSV Promoted Book,Author Promo,5,2026/03/20,2026/02/01,read,=\"9780553418026\"\n"
        "Existing Verified Read,Verified Author,2,2026/03/21,2025/02/01,read,=\"9780060853976\"\n"
        "Brand New Replacement Shelf,Author New,0,,2026/03/22,to-read,\n"
    ).encode("utf-8")
    with pytest.raises(RuntimeError, match="interrupted csv transaction"):
        import_csv(interrupted_csv)
    assert saw_mid_tx_csv_mutations is True
    assert snapshot_db_state() == baseline_state

    # 2) Interrupted `import_goodreads_rss` after demo purge, promoted shelf delete, and read upserts.
    saw_mid_tx_rss_read_mutations = False

    def interrupt_rss_reads(con) -> None:
        nonlocal saw_mid_tx_rss_read_mutations
        assert (
            con.execute(
                "SELECT COUNT(*) FROM goodreads_shelf_items WHERE title='RSS Promoted Book'"
            ).fetchone()[0]
            == 0
        )
        assert (
            con.execute(
                "SELECT COUNT(*) FROM reads WHERE title='RSS Promoted Book'"
            ).fetchone()[0]
            == 1
        )
        saw_mid_tx_rss_read_mutations = True
        raise RuntimeError("interrupted rss read transaction")

    monkeypatch.setattr(learning_module, "attribute_read_outcomes", interrupt_rss_reads)
    interrupted_rss_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>RSS Promoted Book</title>
        <author_name>Author RSS Promo</author_name>
        <user_rating>5</user_rating>
        <user_read_at>2026/03/25</user_read_at>
      </item>
      <item>
        <title>Existing Verified Read</title>
        <author_name>Verified Author</author_name>
        <user_rating>1</user_rating>
        <isbn13>9780060853976</isbn13>
      </item>
    </channel></rss>"""

    async def fake_interrupted_rss(url: str, **kwargs):
        return interrupted_rss_xml, "application/rss+xml"

    monkeypatch.setattr(ingestion, "fetch_bytes", fake_interrupted_rss)
    with pytest.raises(RuntimeError, match="interrupted rss read transaction"):
        asyncio.run(import_goodreads_rss(rss_url))
    assert saw_mid_tx_rss_read_mutations is True
    assert snapshot_db_state() == baseline_state

    # 3) Interrupted `import_goodreads_shelves` and `update_goodreads_rss_settings`
    #    after shelf deletion and `purge_deleted_shelf_evidence` have executed on `con`.
    original_purge_evidence = ingestion.purge_deleted_shelf_evidence
    saw_mid_tx_shelf_purge_count = 0

    def interrupt_after_shelf_evidence_purge(con, previous_rows: list[dict]) -> None:
        nonlocal saw_mid_tx_shelf_purge_count
        original_purge_evidence(con, previous_rows)
        assert (
            con.execute(
                "SELECT COUNT(*) FROM goodreads_shelf_items WHERE source='goodreads_rss'"
            ).fetchone()[0]
            == 0
        )
        assert (
            con.execute(
                "SELECT 1 FROM scoring_batches WHERE id=?", (rss_batch_id,)
            ).fetchone()
            is None
        )
        assert (
            con.execute(
                "SELECT 1 FROM recommendation_runs WHERE id=?", (rss_run_id,)
            ).fetchone()
            is not None
        )
        assert (
            con.execute(
                "SELECT 1 FROM recommendation_run_evidence WHERE run_id=?", (rss_run_id,)
            ).fetchone()
            is None
        )
        saw_mid_tx_shelf_purge_count += 1
        raise RuntimeError("interrupted shelf evidence purge")

    empty_shelf_xml = b"""<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel></channel></rss>"""

    async def fake_empty_shelf_rss(url: str, **kwargs):
        return empty_shelf_xml, "application/rss+xml"

    monkeypatch.setattr(ingestion, "fetch_bytes", fake_empty_shelf_rss)
    monkeypatch.setattr(
        ingestion, "purge_deleted_shelf_evidence", interrupt_after_shelf_evidence_purge
    )

    with pytest.raises(RuntimeError, match="interrupted shelf evidence purge"):
        asyncio.run(import_goodreads_shelves(rss_url))
    assert saw_mid_tx_shelf_purge_count == 1
    assert snapshot_db_state() == baseline_state

    with pytest.raises(RuntimeError, match="interrupted shelf evidence purge"):
        update_goodreads_rss_settings(GoodreadsRSSSettingsIn(url=""))
    assert saw_mid_tx_shelf_purge_count == 2
    assert snapshot_db_state() == baseline_state

    # 4) Caller-scoped `connection` transactions (used when combining import persistence
    #    with follow-up job scheduling) roll back reads, shelf deletions, and evidence
    #    cleanly if the outer transaction raises after helper completion.
    monkeypatch.setattr(
        learning_module, "attribute_read_outcomes", original_attribute_outcomes
    )
    monkeypatch.setattr(
        ingestion, "purge_deleted_shelf_evidence", original_purge_evidence
    )
    with pytest.raises(RuntimeError, match="outer caller transaction aborted"):
        with transaction() as con:
            assert import_csv(interrupted_csv, connection=con) == {
                "imported": 2,
                "source": "goodreads_csv",
            }
            assert ingestion._apply_goodreads_shelves(
                {"to-read": [], "currently-reading": []},
                connection=con,
            ) == {"to-read": 0, "currently-reading": 0}
            assert ingestion._apply_goodreads_read_rss(
                interrupted_rss_xml,
                connection=con,
            ) == 2
            raise RuntimeError("outer caller transaction aborted")
    assert snapshot_db_state() == baseline_state


@pytest.mark.parametrize(
    ("expected_source", "payload"),
    [
        (
            "bookwyrm_csv",
            (
                "remote_id,title,author_text,isbn_13,shelf_name,rating,finish_dates\n"
                "https://bw.example/1,Completed Book,Writer One,9780593135204,Read,4.5,2025-05-01\n"
                "https://bw.example/2,Want Book,Writer Two,9780441172719,To Read,,\n"
                "https://bw.example/3,Active Book,Writer Three,,Currently Reading,,\n"
                "https://bw.example/4,Stopped Book,Writer Four,,Stopped Reading,2.0,\n"
                "https://bw.example/5,Custom Shelf Book,Writer Five,,Owned Hardcovers,,\n"
            ).encode("utf-8"),
        ),
        (
            "calibre_csv",
            (
                "Title,Authors,ISBN,Rating,Tags,#read,UUID\n"
                "Completed Book,Writer One,9780593135204,9,Science Fiction,True,u1\n"
                "Want Book,Writer Two,9780441172719,0,want-to-read,False,u2\n"
                "Active Book,Writer Three,,0,currently-reading,False,u3\n"
                "Stopped Book,Writer Four,,4,abandoned,False,u4\n"
                "Custom Shelf Book,Writer Five,,0,Reference,False,u5\n"
            ).encode("utf-8"),
        ),
        (
            "openlibrary_csv",
            (
                "Work ID,Title,Authors,ISBN,Bookshelf,My Ratings,RatingsDate\n"
                "OL1W,Completed Book,Writer One,9780593135204,Already Read,5,2025-05-01\n"
                "OL2W,Want Book,Writer Two,9780441172719,Want to Read,,\n"
                "OL3W,Active Book,Writer Three,,Currently Reading,,\n"
                "OL4W,Stopped Book,Writer Four,,Abandoned,1,\n"
                "OL5W,Custom Shelf Book,Writer Five,,Summer List,,\n"
            ).encode("utf-8"),
        ),
        (
            "openreads_csv",
            (
                "title,author,isbn,olid,status,rating,finish_date\n"
                "Completed Book,Writer One,9780593135204,OL1W,finished,4.5,2025-05-01\n"
                "Want Book,Writer Two,9780441172719,OL2W,for_later,,\n"
                "Active Book,Writer Three,,OL3W,in_progress,,\n"
                "Stopped Book,Writer Four,,OL4W,unfinished,2.0,\n"
                "Custom Shelf Book,Writer Five,,OL5W,custom_shelf,,\n"
            ).encode("utf-8"),
        ),
        (
            "librarything_tsv",
            (
                "Book ID\tTitle\tPrimary Author\tISBNs\tRating\tCollections\tDate Read\n"
                "1\tCompleted Book\tOne, Writer\t[9780593135204]\t4.5\tYour library\t2025-05-01\n"
                "2\tWant Book\tTwo, Writer\t[9780441172719]\t\tYour library, To read\t\n"
                "3\tActive Book\tThree, Writer\t\t\tCurrently reading\t\n"
                "4\tStopped Book\tFour, Writer\t\t2\tYour library, Abandoned\t\n"
                "5\tCustom Shelf Book\tFive, Writer\t\t\tReference\t\n"
            ).encode("utf-8"),
        ),
    ],
)
def test_multi_tracker_imports_map_shelves_and_skip_abandoned_or_custom_shelves(
    tmp_path: Path, monkeypatch, expected_source: str, payload: bytes
) -> None:
    from afterword_engine.database import connect
    from afterword_engine.ingestion import import_csv

    db_path = tmp_path / f"{expected_source}_shelves.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)

    result = import_csv(payload)
    assert result == {"imported": 1, "source": expected_source}

    with connect() as con:
        read_rows = [
            tuple(row)
            for row in con.execute(
                "SELECT title, author, isbn, source FROM reads ORDER BY title"
            ).fetchall()
        ]
        shelf_rows = [
            tuple(row)
            for row in con.execute(
                "SELECT shelf, source, title, author, isbn FROM goodreads_shelf_items ORDER BY shelf"
            ).fetchall()
        ]

    assert read_rows == [
        ("Completed Book", "Writer One", "9780593135204", expected_source),
    ]
    assert shelf_rows == [
        ("currently-reading", expected_source, "Active Book", "Writer Three", None),
        ("did-not-finish", expected_source, "Stopped Book", "Writer Four", None),
        ("to-read", expected_source, "Want Book", "Writer Two", "9780441172719"),
    ]


@pytest.mark.parametrize(
    ("source", "payload"),
    [
        (
            "bookwyrm_csv",
            b"remote_id,title,author_text,shelf_name,rating,finish_dates\n"
            b"https://bw.example/1,Shared Book,Shared Author,Read,4.5,2025-05-01\n",
        ),
        (
            "calibre_csv",
            b"Title,Authors,Rating,Tags,#read,UUID\n"
            b"Shared Book,Shared Author,8,Science Fiction,True,u1\n",
        ),
        (
            "openlibrary_csv",
            b"Work ID,Title,Authors,Bookshelf,My Ratings,RatingsDate\n"
            b"OL1W,Shared Book,Shared Author,Already Read,5,2025-05-01\n",
        ),
        (
            "openreads_csv",
            b"title,author,olid,status,rating,finish_date\n"
            b"Shared Book,Shared Author,OL1W,finished,4.5,2025-05-01\n",
        ),
        (
            "librarything_tsv",
            b"Book ID\tTitle\tPrimary Author\tRating\tCollections\tDate Read\n"
            b"1\tShared Book\tShared Author\t4.5\tYour library\t2025-05-01\n",
        ),
    ],
)
def test_multi_tracker_read_promotion_preserves_other_trackers_shelves(
    tmp_path: Path, monkeypatch, source: str, payload: bytes
) -> None:
    from afterword_engine.ingestion import import_csv

    db_path = tmp_path / f"{source}_read_promotion.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)

    con = sqlite3.connect(db_path)
    try:
        con.executemany(
            "INSERT INTO goodreads_shelf_items(shelf, source, title, author) "
            "VALUES(?, ?, 'Shared Book', 'Shared Author')",
            [
                ("to-read", "goodreads_csv"),
                ("currently-reading", "goodreads_rss"),
                ("to-read", "legacy"),
                ("currently-reading", "storygraph_csv"),
                ("to-read", source),
            ],
        )
        con.commit()
    finally:
        con.close()

    assert import_csv(payload) == {"imported": 1, "source": source}

    con = sqlite3.connect(db_path)
    try:
        shelf_rows = con.execute(
            "SELECT shelf, source, title, author FROM goodreads_shelf_items"
        ).fetchall()
    finally:
        con.close()

    assert set(shelf_rows) == {
        ("to-read", "goodreads_csv", "Shared Book", "Shared Author"),
        ("currently-reading", "goodreads_rss", "Shared Book", "Shared Author"),
        ("currently-reading", "storygraph_csv", "Shared Book", "Shared Author"),
        ("to-read", "legacy", "Shared Book", "Shared Author"),
    }


def test_migration_37_widens_multi_tracker_shelf_sources_preserves_schema_and_hidden_candidates(
    tmp_path: Path, monkeypatch
) -> None:
    from afterword_engine.database import (
        GOODREADS_SHELF_NAMES,
        GOODREADS_SHELF_SOURCES,
        connect,
    )

    db_path = tmp_path / "migration_37_shelves.db"
    monkeypatch.setattr(settings, "db", str(db_path))

    con = sqlite3.connect(db_path)
    try:
        con.execute(
            "CREATE TABLE schema_migrations ("
            "version INTEGER PRIMARY KEY, "
            "applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
        )
        for version, script in MIGRATIONS:
            if version > 36:
                continue
            _execute_migration_script(con, script)
            con.execute("INSERT INTO schema_migrations(version) VALUES(?)", (version,))

        con.execute(
            "ALTER TABLE goodreads_shelf_items "
            "ADD COLUMN custom_note TEXT NOT NULL DEFAULT 'keep-me'"
        )
        con.execute(
            "CREATE INDEX idx_custom_shelf_note ON goodreads_shelf_items(custom_note)"
        )
        con.execute(
            "INSERT INTO goodreads_shelf_items"
            "(shelf, source, title, author, additional_authors, isbn, custom_note) VALUES "
            "('to-read', 'goodreads_csv', 'GR Queue', 'Author One', 'Coauthor A', '9780441172719', 'gr-note'),"
            "('currently-reading', 'goodreads_rss', 'RSS Active', 'Author Two', '', NULL, 'rss-note'),"
            "('to-read', 'legacy', 'Legacy Queue', 'Author Three', '', NULL, 'legacy-note')"
        )
        con.execute(
            "INSERT INTO candidates(id, title, author, status, score, normalized_key) "
            "VALUES(501, 'RSS Active', 'Author Two', 'hidden', 0.0, ?)",
            (normalize_key("RSS Active", "Author Two"),),
        )
        with pytest.raises(sqlite3.IntegrityError):
            con.execute(
                "INSERT INTO goodreads_shelf_items(shelf, source, title, author) "
                "VALUES('to-read', 'bookwyrm_csv', 'Blocked', 'Author')"
            )
        with pytest.raises(sqlite3.IntegrityError):
            con.execute(
                "INSERT INTO goodreads_shelf_items(shelf, source, title, author) "
                "VALUES('did-not-finish', 'goodreads_csv', 'Blocked DNF', 'Author')"
            )
        con.commit()
    finally:
        con.close()

    initialize(seed_demo=False)
    initialize(seed_demo=False)

    with connect() as con:
        max_version = con.execute(
            "SELECT MAX(version) FROM schema_migrations"
        ).fetchone()[0]
        assert max_version >= 37
        preserved_rows = [
            tuple(row)
            for row in con.execute(
                "SELECT shelf, source, title, author, additional_authors, isbn, custom_note "
                "FROM goodreads_shelf_items ORDER BY title"
            ).fetchall()
        ]
        assert preserved_rows == [
            ("to-read", "goodreads_csv", "GR Queue", "Author One", "Coauthor A", "9780441172719", "gr-note"),
            ("to-read", "legacy", "Legacy Queue", "Author Three", "", None, "legacy-note"),
            ("currently-reading", "goodreads_rss", "RSS Active", "Author Two", "", None, "rss-note"),
        ]
        hidden_status = con.execute(
            "SELECT status FROM candidates WHERE id=501"
        ).fetchone()[0]
        assert hidden_status == "hidden"

        idx_names = {
            row[0]
            for row in con.execute(
                "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='goodreads_shelf_items'"
            ).fetchall()
        }
        assert "idx_custom_shelf_note" in idx_names

        for idx, src in enumerate(GOODREADS_SHELF_SOURCES):
            for shelf_name in GOODREADS_SHELF_NAMES:
                con.execute(
                    "INSERT INTO goodreads_shelf_items(shelf, source, title, author) "
                    "VALUES(?, ?, ?, ?)",
                    (shelf_name, src, f"Title {idx} {shelf_name}", f"Author {idx}"),
                )

        with pytest.raises(sqlite3.IntegrityError):
            con.execute(
                "INSERT INTO goodreads_shelf_items(shelf, source, title, author) "
                "VALUES('to-read', 'unsupported_tracker', 'Bad Source', 'Author')"
            )
        with pytest.raises(sqlite3.IntegrityError):
            con.execute(
                "INSERT INTO goodreads_shelf_items(shelf, source, title, author) "
                "VALUES('read', 'bookwyrm_csv', 'Bad Shelf', 'Author')"
            )


def test_importing_each_new_tracker_format_preserves_goodreads_and_storygraph_shelves_and_scopes_replacement(
    tmp_path: Path, monkeypatch
) -> None:
    import json

    from afterword_engine.database import connect, transaction
    from afterword_engine.ingestion import import_csv, import_goodreads_csv
    from afterword_engine.main import tracked_recommendations
    from afterword_engine.scoring import score_all

    db_path = tmp_path / "cross_tracker_shelf_isolation.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)

    # Seed Goodreads CSV, legacy, Goodreads RSS, and StoryGraph shelves.
    goodreads_initial = (
        "Title,Author,My Rating,Date Read,Date Added,Exclusive Shelf,ISBN13\n"
        "Foundation,Isaac Asimov,5,2025/01/10,2025/01/01,read,=\"9780553293357\"\n"
        "GR CSV Queue,Author GR1,0,,2026/01/02,to-read,=\"\"\n"
        "GR CSV Active,Author GR2,0,,2026/01/03,currently-reading,=\"\"\n"
    ).encode("utf-8")
    assert import_goodreads_csv(goodreads_initial) == 1

    with transaction() as con:
        con.execute(
            "INSERT INTO sources(id, name, url, kind, enabled) "
            "VALUES(999, 'Curated', 'https://example.com/feed', 'rss', 1)"
        )
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf, source, title, author) VALUES "
            "('to-read', 'legacy', 'Legacy Queue', 'Author Legacy'),"
            "('currently-reading', 'goodreads_rss', 'GR RSS Active', 'Author RSS')"
        )
        for cid, title, author in (
            (101, "GR CSV Queue", "Author GR1"),
            (102, "SG Queue", "Author SG1"),
        ):
            con.execute(
                "INSERT INTO candidates(id, source_id, title, author, description, genres, status, score, normalized_key) "
                "VALUES(?, 999, ?, ?, 'Galactic empire science fiction', '[\"science fiction\"]', 'new', 0.0, ?)",
                (cid, title, author, normalize_key(title, author)),
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted', quality_score=0.95, "
                "metadata_confidence=1.0 WHERE candidate_id=?",
                (cid,),
            )

    storygraph_initial = (
        "Title,Authors,ISBN/UID,Read Status,Date Added,Last Date Read,Star Rating\n"
        "SG Read Book,Author SG0,,read,2025/02/01,2025/02/10,4.5\n"
        "SG Queue,Author SG1,,to-read,2026/01/04,,\n"
        "SG Active,Author SG2,,currently-reading,2026/01/05,,\n"
    ).encode("utf-8")
    assert import_csv(storygraph_initial) == {"imported": 1, "source": "storygraph_csv"}

    tracker_cases = [
        (
            "bookwyrm_csv",
            "On your BookWyrm to-read shelf",
            (
                "remote_id,title,author_text,isbn_13,shelf_name,rating,finish_dates\n"
                "https://bw.example/1,BW Completed,Writer BW0,,Read,4.5,2025-05-01\n"
                "https://bw.example/2,BW Initial Want,Writer BW1,,To Read,,\n"
                "https://bw.example/3,BW Active,Writer BW2,,Currently Reading,,\n"
            ).encode("utf-8"),
            (
                "remote_id,title,author_text,isbn_13,shelf_name,rating,finish_dates\n"
                "https://bw.example/4,BW Updated Want,Writer BW3,,To Read,,\n"
            ).encode("utf-8"),
            "BW Initial Want",
            "Writer BW1",
            "BW Active",
            "Writer BW2",
            "BW Updated Want",
            "Writer BW3",
        ),
        (
            "calibre_csv",
            "On your Calibre to-read shelf",
            (
                "Title,Authors,ISBN,Rating,Tags,#read,UUID\n"
                "Calibre Completed,Writer CL0,,8,Sci-Fi,True,u1\n"
                "Calibre Initial Want,Writer CL1,,0,want-to-read,False,u2\n"
                "Calibre Active,Writer CL2,,0,currently-reading,False,u3\n"
            ).encode("utf-8"),
            (
                "Title,Authors,ISBN,Rating,Tags,#read,UUID\n"
                "Calibre Updated Want,Writer CL3,,0,to-read,False,u4\n"
            ).encode("utf-8"),
            "Calibre Initial Want",
            "Writer CL1",
            "Calibre Active",
            "Writer CL2",
            "Calibre Updated Want",
            "Writer CL3",
        ),
        (
            "openlibrary_csv",
            "On your Open Library to-read shelf",
            (
                "Work ID,Title,Authors,ISBN,Bookshelf,My Ratings,RatingsDate\n"
                "OL10W,OL Completed,Writer OL0,,Already Read,5,2025-05-01\n"
                "OL11W,OL Initial Want,Writer OL1,,Want to Read,,\n"
                "OL12W,OL Active,Writer OL2,,Currently Reading,,\n"
            ).encode("utf-8"),
            (
                "Work ID,Title,Authors,ISBN,Bookshelf,My Ratings,RatingsDate\n"
                "OL13W,OL Updated Want,Writer OL3,,Want to Read,,\n"
            ).encode("utf-8"),
            "OL Initial Want",
            "Writer OL1",
            "OL Active",
            "Writer OL2",
            "OL Updated Want",
            "Writer OL3",
        ),
        (
            "openreads_csv",
            "On your OpenReads to-read shelf",
            (
                "title,author,isbn,olid,status,rating,finish_date\n"
                "OR Completed,Writer OR0,,OL20W,finished,4.5,2025-05-01\n"
                "OR Initial Want,Writer OR1,,OL21W,for_later,,\n"
                "OR Active,Writer OR2,,OL22W,in_progress,,\n"
            ).encode("utf-8"),
            (
                "title,author,isbn,olid,status,rating,finish_date\n"
                "OR Updated Want,Writer OR3,,OL23W,for_later,,\n"
            ).encode("utf-8"),
            "OR Initial Want",
            "Writer OR1",
            "OR Active",
            "Writer OR2",
            "OR Updated Want",
            "Writer OR3",
        ),
        (
            "librarything_tsv",
            "On your LibraryThing to-read shelf",
            (
                "Book ID\tTitle\tPrimary Author\tISBNs\tRating\tCollections\tDate Read\n"
                "1\tLT Completed\tLT0, Writer\t\t4.5\tYour library\t2025-05-01\n"
                "2\tLT Initial Want\tLT1, Writer\t\t\tYour library, To read\t\n"
                "3\tLT Active\tLT2, Writer\t\t\tCurrently reading\t\n"
            ).encode("utf-8"),
            (
                "Book ID\tTitle\tPrimary Author\tISBNs\tRating\tCollections\tDate Read\n"
                "4\tLT Updated Want\tLT3, Writer\t\t\tTo read\t\n"
            ).encode("utf-8"),
            "LT Initial Want",
            "Writer LT1",
            "LT Active",
            "Writer LT2",
            "LT Updated Want",
            "Writer LT3",
        ),
    ]

    expected_shelves_by_source: dict[str, set[tuple[str, str, str]]] = {
        "goodreads_csv": {
            ("to-read", "GR CSV Queue", "Author GR1"),
            ("currently-reading", "GR CSV Active", "Author GR2"),
        },
        "legacy": {
            ("to-read", "Legacy Queue", "Author Legacy"),
        },
        "goodreads_rss": {
            ("currently-reading", "GR RSS Active", "Author RSS"),
        },
        "storygraph_csv": {
            ("to-read", "SG Queue", "Author SG1"),
            ("currently-reading", "SG Active", "Author SG2"),
        },
    }

    def _snapshot_by_source(con: sqlite3.Connection) -> dict[str, set[tuple[str, str, str]]]:
        grouped: dict[str, set[tuple[str, str, str]]] = {}
        for shelf, src, title, author in con.execute(
            "SELECT shelf, source, title, author FROM goodreads_shelf_items"
        ).fetchall():
            grouped.setdefault(src, set()).add((shelf, title, author))
        return grouped

    for idx, (
        expected_source,
        expected_reason,
        initial_payload,
        reimport_payload,
        want_title,
        want_author,
        active_title,
        active_author,
        updated_want_title,
        updated_want_author,
    ) in enumerate(tracker_cases, start=1):
        want_cid = 200 + idx * 10 + 1
        active_cid = 200 + idx * 10 + 2
        with transaction() as con:
            for cid, title, author, status, score in (
                (want_cid, want_title, want_author, "new", 0.0),
                (active_cid, active_title, active_author, "recommended", 80.0),
            ):
                con.execute(
                    "INSERT INTO candidates(id, source_id, title, author, description, genres, status, score, normalized_key) "
                    "VALUES(?, 999, ?, ?, 'Galactic empire science fiction', '[\"science fiction\"]', ?, ?, ?)",
                    (cid, title, author, status, score, normalize_key(title, author)),
                )
                con.execute(
                    "UPDATE candidate_quality SET quality_status='accepted', quality_score=0.95, "
                    "metadata_confidence=1.0 WHERE candidate_id=?",
                    (cid,),
                )

        assert import_csv(initial_payload) == {"imported": 1, "source": expected_source}
        expected_shelves_by_source[expected_source] = {
            ("to-read", want_title, want_author),
            ("currently-reading", active_title, active_author),
        }

        with connect() as con:
            assert _snapshot_by_source(con) == expected_shelves_by_source

        assert asyncio.run(score_all("local", "hashing-768")) >= 3
        with connect() as con:
            assert (
                con.execute(
                    "SELECT status FROM candidates WHERE id=?", (active_cid,)
                ).fetchone()[0]
                == "hidden"
            )
            _, run_id = tracked_recommendations(
                status="recommended", limit=25, offset=0, connection=con
            )
            want_expl = json.loads(
                con.execute(
                    "SELECT explanation FROM candidates WHERE id=?", (want_cid,)
                ).fetchone()[0]
            )
            gr_expl = json.loads(
                con.execute(
                    "SELECT explanation FROM candidates WHERE id=101"
                ).fetchone()[0]
            )
            sg_expl = json.loads(
                con.execute(
                    "SELECT explanation FROM candidates WHERE id=102"
                ).fetchone()[0]
            )
            want_batch = con.execute(
                "SELECT score_batch_id FROM candidates WHERE id=?", (want_cid,)
            ).fetchone()[0]

        assert want_expl[0] == expected_reason
        assert "Goodreads" not in want_expl[0]
        assert gr_expl[0] == "On your Goodreads to-read shelf"
        assert sg_expl[0] == "On your StoryGraph to-read shelf"

        # Shelf-only repeat import replaces ONLY this tracker's shelves, unhides dropped
        # currently-reading candidates, and purges removed shelf evidence.
        assert import_csv(reimport_payload) == {"imported": 0, "source": expected_source}
        expected_shelves_by_source[expected_source] = {
            ("to-read", updated_want_title, updated_want_author),
        }

        with connect() as con:
            assert _snapshot_by_source(con) == expected_shelves_by_source
            assert (
                con.execute(
                    "SELECT status FROM candidates WHERE id=?", (active_cid,)
                ).fetchone()[0]
                == "new"
            )
            assert (
                con.execute(
                    "SELECT 1 FROM scoring_batches WHERE id=?", (want_batch,)
                ).fetchone()
                is None
            )
            assert (
                con.execute(
                    "SELECT 1 FROM recommendation_runs WHERE id=?", (run_id,)
                ).fetchone()
                is not None
            )
            assert (
                con.execute(
                    "SELECT 1 FROM recommendation_run_evidence WHERE run_id=?",
                    (run_id,),
                ).fetchone()
                is None
            )

    # Re-importing StoryGraph CSV replaces ONLY storygraph_csv shelves.
    storygraph_followup = (
        "Title,Authors,ISBN/UID,Read Status,Date Added,Last Date Read,Star Rating\n"
        "SG Replacement Queue,Author SG9,,to-read,2026/02/01,,\n"
    ).encode("utf-8")
    assert import_csv(storygraph_followup) == {"imported": 0, "source": "storygraph_csv"}
    expected_shelves_by_source["storygraph_csv"] = {
        ("to-read", "SG Replacement Queue", "Author SG9"),
    }
    with connect() as con:
        assert _snapshot_by_source(con) == expected_shelves_by_source

    # Re-importing Goodreads CSV replaces goodreads_csv + legacy while preserving
    # goodreads_rss, storygraph_csv, and all five new tracker shelves.
    goodreads_followup = (
        "Title,Author,My Rating,Date Read,Date Added,Exclusive Shelf,ISBN13\n"
        "GR Replacement Queue,Author GR9,0,,2026/02/02,to-read,=\"\"\n"
    ).encode("utf-8")
    assert import_goodreads_csv(goodreads_followup) == 0
    expected_shelves_by_source.pop("legacy")
    expected_shelves_by_source["goodreads_csv"] = {
        ("to-read", "GR Replacement Queue", "Author GR9"),
    }
    with connect() as con:
        assert _snapshot_by_source(con) == expected_shelves_by_source


def test_shelf_transition_to_currently_reading_purges_stale_to_read_evidence_with_zero_decompress(
    tmp_path: Path, monkeypatch
) -> None:
    import zlib

    from afterword_engine.database import connect, transaction
    from afterword_engine.main import tracked_recommendations

    db_path = tmp_path / "shelf_transition_purge.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)

    with transaction() as con:
        con.execute(
            "INSERT INTO sources(id, name, url, kind, enabled) "
            "VALUES(999, 'Curated', 'https://example.com/feed', 'rss', 1)"
        )
        for cid, title, author, isbn in (
            (301, "CSV Transition Novel", "Alice Example", "9780316769488"),
            (302, "RSS Transition Novel", "Bob Example", "9780593135204"),
            (303, "Steady Queue Novel", "Carol Example", "9780441172719"),
        ):
            con.execute(
                "INSERT INTO candidates(id, source_id, title, author, description, genres, status, normalized_key) "
                "VALUES(?, 999, ?, ?, 'Speculative fiction', '[\"sci-fi\"]', 'new', ?)",
                (cid, title, author, normalize_key(title, author)),
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted', quality_score=0.95, "
                "metadata_confidence=1.0, isbn13=? WHERE candidate_id=?",
                (isbn, cid),
            )

    # 1. Import CSV with 301 & 303 on to-read, score & serve each separately.
    csv_initial = (
        "Title,Author,My Rating,Date Read,Date Added,Exclusive Shelf,ISBN13\n"
        "Anchor Completed Read,Anchor Writer,5,2025/05/01,2025/04/01,read,\n"
        "CSV Transition Novel,Alice Example,0,,2026/01/10,to-read,=\"9780316769488\"\n"
        "Steady Queue Novel,Carol Example,0,,2026/01/11,to-read,=\"9780441172719\"\n"
    ).encode("utf-8")
    assert import_goodreads_csv(csv_initial) == 1

    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected' WHERE id IN (302, 303)")
    assert asyncio.run(score_all("local", "hashing-768")) == 1
    with connect() as con:
        _, csv_run = tracked_recommendations(status="recommended", limit=10, offset=0, connection=con)
        csv_batch = con.execute("SELECT score_batch_id FROM candidates WHERE id=301").fetchone()[0]

    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected' WHERE id=301")
        con.execute("UPDATE candidates SET status='new', score=0.0 WHERE id=303")
    assert asyncio.run(score_all("local", "hashing-768")) == 1
    with connect() as con:
        _, steady_run = tracked_recommendations(status="recommended", limit=10, offset=0, connection=con)
        steady_batch = con.execute("SELECT score_batch_id FROM candidates WHERE id=303").fetchone()[0]

    # Transition 301 from to-read -> currently-reading in CSV:
    # retains Goodreads shelf presence without purging csv_batch & csv_run; subsequently
    # removing 301 from CSV shelves purges csv_batch & csv_run with zero zlib.decompress.
    decompress_calls: list[int] = []
    real_decompress = zlib.decompress
    monkeypatch.setattr(
        zlib,
        "decompress",
        lambda data, *a, **kw: (decompress_calls.append(len(data)) or real_decompress(data, *a, **kw)),
    )
    csv_transition = (
        "Title,Author,My Rating,Date Read,Date Added,Exclusive Shelf,ISBN13\n"
        "Anchor Completed Read,Anchor Writer,5,2025/05/01,2025/04/01,read,\n"
        "CSV Transition Novel,Alice Example,0,,2026/01/10,currently-reading,=\"9780316769488\"\n"
        "Steady Queue Novel,Carol Example,0,,2026/01/11,to-read,=\"9780441172719\"\n"
    ).encode("utf-8")
    assert import_goodreads_csv(csv_transition) == 1
    assert decompress_calls == []

    with connect() as con:
        assert con.execute("SELECT 1 FROM scoring_batches WHERE id=?", (csv_batch,)).fetchone() is not None
        assert con.execute("SELECT 1 FROM recommendation_runs WHERE id=?", (csv_run,)).fetchone() is not None

    csv_removed = (
        "Title,Author,My Rating,Date Read,Date Added,Exclusive Shelf,ISBN13\n"
        "Anchor Completed Read,Anchor Writer,5,2025/05/01,2025/04/01,read,\n"
        "Steady Queue Novel,Carol Example,0,,2026/01/11,to-read,=\"9780441172719\"\n"
    ).encode("utf-8")
    assert import_goodreads_csv(csv_removed) == 1
    assert decompress_calls == []

    with connect() as con:
        assert con.execute("SELECT 1 FROM scoring_batches WHERE id=?", (csv_batch,)).fetchone() is None
        assert con.execute("SELECT 1 FROM recommendation_runs WHERE id=?", (csv_run,)).fetchone() is not None
        assert con.execute("SELECT 1 FROM recommendation_run_evidence WHERE run_id=?", (csv_run,)).fetchone() is None
        assert con.execute("SELECT 1 FROM scoring_batches WHERE id=?", (steady_batch,)).fetchone() is not None
        assert con.execute("SELECT 1 FROM recommendation_runs WHERE id=?", (steady_run,)).fetchone() is not None
        assert con.execute("SELECT 1 FROM recommendation_run_evidence WHERE run_id=?", (steady_run,)).fetchone() is not None

    # 2. Sync RSS with 302 on to-read, score & serve, transition 302 to currently-reading
    #    (retaining RSS shelf presence), then remove 302 from RSS shelves completely.
    rss_initial = {
        "to-read": (
            b"""<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><item>
            <title>RSS Transition Novel</title><author_name>Bob Example</author_name>
            <isbn>9780593135204</isbn></item></channel></rss>"""
        ),
        "currently-reading": b"""<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel></channel></rss>""",
    }
    current_feeds = dict(rss_initial)

    async def fake_fetch(url: str, **kwargs):
        if "shelf=currently-reading" in url:
            return current_feeds["currently-reading"], "application/rss+xml"
        return current_feeds["to-read"], "application/rss+xml"

    monkeypatch.setattr(ingestion, "fetch_bytes", fake_fetch)
    assert asyncio.run(
        import_goodreads_shelves("https://www.goodreads.com/review/list_rss/12345?key=secret&shelf=read")
    ) == {"to-read": 1, "currently-reading": 0}

    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected' WHERE id=303")
        con.execute("UPDATE candidates SET status='new', score=0.0 WHERE id=302")
    assert asyncio.run(score_all("local", "hashing-768")) == 1
    with connect() as con:
        _, rss_run = tracked_recommendations(status="recommended", limit=10, offset=0, connection=con)
        rss_batch = con.execute("SELECT score_batch_id FROM candidates WHERE id=302").fetchone()[0]

    current_feeds = {
        "to-read": b"""<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel></channel></rss>""",
        "currently-reading": rss_initial["to-read"],
    }
    decompress_calls.clear()
    assert asyncio.run(
        import_goodreads_shelves("https://www.goodreads.com/review/list_rss/12345?key=secret&shelf=read")
    ) == {"to-read": 0, "currently-reading": 1}
    assert decompress_calls == []
    with connect() as con:
        assert con.execute("SELECT 1 FROM scoring_batches WHERE id=?", (rss_batch,)).fetchone() is not None
        assert con.execute("SELECT 1 FROM recommendation_runs WHERE id=?", (rss_run,)).fetchone() is not None

    current_feeds = {
        "to-read": b"""<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel></channel></rss>""",
        "currently-reading": b"""<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel></channel></rss>""",
    }
    decompress_calls.clear()
    assert asyncio.run(
        import_goodreads_shelves("https://www.goodreads.com/review/list_rss/12345?key=secret&shelf=read")
    ) == {"to-read": 0, "currently-reading": 0}
    assert decompress_calls == []

    with connect() as con:
        assert con.execute("SELECT 1 FROM scoring_batches WHERE id=?", (rss_batch,)).fetchone() is None
        assert con.execute("SELECT 1 FROM recommendation_runs WHERE id=?", (rss_run,)).fetchone() is not None
        assert con.execute("SELECT 1 FROM recommendation_run_evidence WHERE run_id=?", (rss_run,)).fetchone() is None
        assert con.execute("SELECT 1 FROM scoring_batches WHERE id=?", (steady_batch,)).fetchone() is not None
        assert con.execute("SELECT 1 FROM recommendation_runs WHERE id=?", (steady_run,)).fetchone() is not None
        assert con.execute("SELECT 1 FROM recommendation_run_evidence WHERE run_id=?", (steady_run,)).fetchone() is not None


def test_multi_provider_source_scoped_stale_shelf_deletion_preserves_other_provider_archives(
    tmp_path: Path, monkeypatch
) -> None:
    import hashlib
    import zlib

    import numpy as np
    from afterword_engine.database import transaction
    from afterword_engine.decision_evidence import archive_served_exposures, persist_run_evidence
    from afterword_engine.embeddings import content_hash, vector_blob
    from afterword_engine.ingestion import purge_deleted_shelf_evidence
    from afterword_engine.scoring import SCORING_BATCH_SIZE, document
    from afterword_engine.scoring_evidence import (
        build_scoring_batch_evidence,
        persist_scoring_batch,
    )
    from afterword_engine.shelf_evidence_index import (
        COMBINED_TO_READ_EXPLANATION as COMBINED_TO_READ_SHELF_EXPLANATION,
        GOODREADS_TO_READ_EXPLANATION as GOODREADS_TO_READ_SHELF_EXPLANATION,
        STORYGRAPH_TO_READ_EXPLANATION as STORYGRAPH_TO_READ_SHELF_EXPLANATION,
    )

    db_path = tmp_path / "multi_provider_shelf_purge.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)

    with transaction() as con:
        con.execute("UPDATE settings SET value='local' WHERE key='embedding_backend'")
        con.execute("UPDATE settings SET value='hashing-768' WHERE key='embedding_model'")
        con.execute(
            "INSERT INTO sources(id, name, url, kind, enabled) "
            "VALUES(999, 'Curated', 'https://example.com/feed', 'rss', 1)"
        )
        con.execute(
            "INSERT INTO candidates(id, source_id, title, author, description, genres, isbn13, status, normalized_key) "
            "VALUES(401, 999, 'Shared Cross-Provider Book', 'M. Author', 'Desc', '[\"fiction\"]', '9780143127741', 'recommended', ?)",
            (normalize_key("Shared Cross-Provider Book", "M. Author"),),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted', quality_score=0.9, "
            "metadata_confidence=0.85, isbn13='9780143127741' WHERE candidate_id=401"
        )
        read_id = int(
            con.execute(
                "INSERT INTO reads(title, author, rating, read_at, source) "
                "VALUES('Anchor Read', 'R. Author', 5.0, '2026-01-01', 'fixture')"
            ).lastrowid
        )
        read_row = dict(con.execute("SELECT * FROM reads WHERE id=?", (read_id,)).fetchone())
        cand_row = {
            **dict(con.execute("SELECT * FROM candidates WHERE id=401").fetchone()),
            "genres": ["fiction"],
            "source_weight": 1.0,
            "catalog_confidence": 0.9,
            "quality_status": "accepted",
            "quality_score": 0.9,
            "quality_isbn13": "9780143127741",
        }
        vec_read = np.asarray([0.8, 0.6, 0.0, 0.0], dtype=np.float32)
        vec_cand = np.asarray([0.7, 0.7, 0.1, 0.0], dtype=np.float32)
        con.execute(
            "INSERT INTO embeddings(entity_type, entity_id, backend, model, vector, dimensions, content_hash) "
            "VALUES('read', ?, 'local', 'hashing-768', ?, 4, ?)",
            (read_id, vector_blob(vec_read), content_hash(document(read_row))),
        )
        con.execute(
            "INSERT INTO embeddings(entity_type, entity_id, backend, model, vector, dimensions, content_hash) "
            "VALUES('candidate', 401, 'local', 'hashing-768', ?, 4, ?)",
            (vector_blob(vec_cand), content_hash(document(cand_row))),
        )

        # Seed Goodreads CSV, Goodreads RSS, and StoryGraph CSV to-read rows for the same book.
        con.executemany(
            "INSERT INTO goodreads_shelf_items(shelf, source, title, author, isbn) VALUES('to-read', ?, ?, ?, ?)",
            [
                ("goodreads_csv", "Shared Cross-Provider Book", "M. Author", "9780143127741"),
                ("goodreads_rss", "Shared Cross-Provider Book", "M. Author", "9780143127741"),
                ("storygraph_csv", "Shared Cross-Provider Book", "M. Author", "9780143127741"),
            ],
        )

        def _seed_provider_archive(
            suffix: str, providers: list[str], explanation_label: str
        ) -> tuple[str, str]:
            batch_id = f"batch-{suffix}"
            run_id = f"run-{suffix}"
            batch_ev = build_scoring_batch_evidence(
                con,
                captured_at="2026-11-15T00:00:00Z",
                read_history=[read_row],
                rated_reads=[read_row],
                candidates=[cand_row],
                ranked=[
                    {
                        **cand_row,
                        "score": 88.0,
                        "base_score": 78.0,
                        "shelf_boost": 10.0,
                        "metadata_confidence": 0.85,
                        "on_goodreads_to_read": True,
                        "explanation": [explanation_label],
                    }
                ],
                read_vectors=[vec_read],
                candidate_vectors={401: vec_cand},
                backend="local",
                model="hashing-768",
                scoring_batch_size=SCORING_BATCH_SIZE,
                to_read_candidate_ids=[401],
                to_read_candidate_sources={401: list(providers)},
            )
            assert persist_scoring_batch(con, batch_id=batch_id, evidence=batch_ev) == "complete"
            con.execute(
                "INSERT INTO recommendation_runs(id, policy, policy_version, candidate_count) "
                "VALUES(?, 'p', 'v1', 1)",
                (run_id,),
            )
            cand_snap = {
                "id": 401,
                "source_id": 999,
                "title": "Shared Cross-Provider Book",
                "author": "M. Author",
                "isbn13": "9780143127741",
                "score": 88.0,
                "shelf_boost": 10.0,
                "on_goodreads_to_read": True,
                "explanation": [explanation_label],
            }
            archive_served_exposures(
                con,
                run_id=run_id,
                recommendations=[cand_snap],
                presented_at="2026-11-15T00:00:00Z",
                identity_hashes={401: hashlib.sha256(suffix.encode()).hexdigest()},
            )
            persist_run_evidence(
                con,
                run_id=run_id,
                evidence={
                    "schema_version": 2,
                    "pools": {
                        "base": [
                            {
                                "id": 401,
                                "title": "Shared Cross-Provider Book",
                                "author": "M. Author",
                                "isbn13": "9780143127741",
                            }
                        ],
                        "final": [{"id": 401, "score": 88.0, "explanation": [explanation_label]}],
                    },
                },
            )
            return batch_id, run_id

        gr_batch, gr_run = _seed_provider_archive(
            "gr-only", ["goodreads"], GOODREADS_TO_READ_SHELF_EXPLANATION
        )
        sg_batch, sg_run = _seed_provider_archive(
            "sg-only", ["storygraph"], STORYGRAPH_TO_READ_SHELF_EXPLANATION
        )
        both_batch, both_run = _seed_provider_archive(
            "both", ["goodreads", "storygraph"], COMBINED_TO_READ_SHELF_EXPLANATION
        )

    monkeypatch.setattr(
        zlib,
        "decompress",
        lambda *_a, **_kw: (_ for _ in ()).throw(
            AssertionError("zlib.decompress must not be called during provider-scoped indexed purge")
        ),
    )

    # 1. Disconnect goodreads_rss while goodreads_csv still has the book on to-read:
    #    Goodreads provider is STILL active, so zero archives are purged!
    with transaction() as con:
        prev_rss = [
            dict(r)
            for r in con.execute(
                "SELECT shelf, source, title, author, additional_authors, isbn, openlibrary_work_id "
                "FROM goodreads_shelf_items WHERE source='goodreads_rss'"
            ).fetchall()
        ]
        con.execute("DELETE FROM goodreads_shelf_items WHERE source='goodreads_rss'")
        res_rss = purge_deleted_shelf_evidence(con, previous_rows=prev_rss)
        assert res_rss in (None, {"scoring_batches_removed": 0, "runs_removed": 0, "vectors_removed": 0})
        for bid in (gr_batch, sg_batch, both_batch):
            assert con.execute("SELECT 1 FROM scoring_batches WHERE id=?", (bid,)).fetchone() is not None

    # 2. Remove the book from StoryGraph to-read while goodreads_csv STILL retains it:
    #    StoryGraph-only and combined Goodreads+StoryGraph archives MUST be purged,
    #    while Goodreads-only archives MUST remain intact!
    with transaction() as con:
        prev_sg = [
            dict(r)
            for r in con.execute(
                "SELECT shelf, source, title, author, additional_authors, isbn, openlibrary_work_id "
                "FROM goodreads_shelf_items WHERE source='storygraph_csv'"
            ).fetchall()
        ]
        con.execute("DELETE FROM goodreads_shelf_items WHERE source='storygraph_csv'")
        res_sg = purge_deleted_shelf_evidence(con, previous_rows=prev_sg)
        assert res_sg["scoring_batches_removed"] == 2
        assert res_sg["runs_removed"] == 2
        assert con.execute("SELECT 1 FROM scoring_batches WHERE id=?", (sg_batch,)).fetchone() is None
        assert con.execute("SELECT 1 FROM recommendation_runs WHERE id=?", (sg_run,)).fetchone() is not None
        assert con.execute("SELECT 1 FROM recommendation_run_evidence WHERE run_id=?", (sg_run,)).fetchone() is None
        assert con.execute("SELECT 1 FROM scoring_batches WHERE id=?", (both_batch,)).fetchone() is None
        assert con.execute("SELECT 1 FROM recommendation_runs WHERE id=?", (both_run,)).fetchone() is not None
        assert con.execute("SELECT 1 FROM recommendation_run_evidence WHERE run_id=?", (both_run,)).fetchone() is None
        assert con.execute("SELECT 1 FROM scoring_batches WHERE id=?", (gr_batch,)).fetchone() is not None
        assert con.execute("SELECT 1 FROM recommendation_runs WHERE id=?", (gr_run,)).fetchone() is not None
        assert con.execute("SELECT 1 FROM recommendation_run_evidence WHERE run_id=?", (gr_run,)).fetchone() is not None

    # 3. Moving the book from to-read -> currently-reading on goodreads_csv retains
    #    Goodreads shelf presence; subsequently deleting it from goodreads_csv purges gr_batch & gr_run!
    with transaction() as con:
        prev_gr_move = [
            dict(r)
            for r in con.execute(
                "SELECT shelf, source, title, author, additional_authors, isbn, openlibrary_work_id "
                "FROM goodreads_shelf_items WHERE source='goodreads_csv'"
            ).fetchall()
        ]
        con.execute(
            "UPDATE goodreads_shelf_items SET shelf='currently-reading' WHERE source='goodreads_csv'"
        )
        assert purge_deleted_shelf_evidence(con, previous_rows=prev_gr_move) is None
        assert con.execute("SELECT 1 FROM scoring_batches WHERE id=?", (gr_batch,)).fetchone() is not None
        assert con.execute("SELECT 1 FROM recommendation_runs WHERE id=?", (gr_run,)).fetchone() is not None

    with transaction() as con:
        prev_gr = [
            dict(r)
            for r in con.execute(
                "SELECT shelf, source, title, author, additional_authors, isbn, openlibrary_work_id "
                "FROM goodreads_shelf_items WHERE source='goodreads_csv'"
            ).fetchall()
        ]
        con.execute("DELETE FROM goodreads_shelf_items WHERE source='goodreads_csv'")
        res_gr = purge_deleted_shelf_evidence(con, previous_rows=prev_gr)
        assert res_gr["scoring_batches_removed"] == 1
        assert res_gr["runs_removed"] == 1
        assert con.execute("SELECT 1 FROM scoring_batches WHERE id=?", (gr_batch,)).fetchone() is None
        assert con.execute("SELECT 1 FROM recommendation_runs WHERE id=?", (gr_run,)).fetchone() is not None
        assert con.execute("SELECT 1 FROM recommendation_run_evidence WHERE run_id=?", (gr_run,)).fetchone() is None


def test_mark_recommendation_read_deletes_matching_shelves_across_all_sources_and_preserves_attribution(
    tmp_path: Path, monkeypatch
) -> None:
    from afterword_engine.database import connect, row, transaction
    from afterword_engine.main import tracked_recommendations

    db_path = tmp_path / "mark_read_shelves.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)

    with transaction() as con:
        con.execute(
            "INSERT INTO sources(id, name, url, kind, weight, enabled) "
            "VALUES(999, 'Test Catalog', 'https://example.com/feed.xml', 'rss', 1.0, 1)"
        )
        con.execute(
            "INSERT INTO reads(title, author, rating, source) "
            "VALUES('Dune', 'Frank Herbert', 5, 'goodreads_csv')"
        )
        con.execute(
            "INSERT INTO candidates(id, source_id, title, author, isbn13, status, score, explanation, normalized_key) "
            "VALUES(301, 999, 'Piranesi', 'Susanna Clarke', '9781635575637', 'new', 0.0, '[]', ?)",
            (normalize_key("Piranesi", "Susanna Clarke"),),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted', isbn13='9781635575637', metadata_confidence=1.0 "
            "WHERE candidate_id=301"
        )
        con.execute(
            "INSERT INTO candidates(id, source_id, title, author, status, score, explanation, normalized_key) "
            "VALUES(302, 999, 'The Dark Tower: The Gunslinger', 'Stephen King', 'recommended', 85.0, '[]', ?)",
            (normalize_key("The Dark Tower: The Gunslinger", "Stephen King"),),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted', metadata_confidence=1.0 "
            "WHERE candidate_id=302"
        )
        # Seed matching shelf rows across all tracker families (#427/#470) and shelf states (#411)
        con.executemany(
            "INSERT INTO goodreads_shelf_items(shelf, source, title, author, additional_authors, isbn) "
            "VALUES(?, ?, ?, ?, ?, ?)",
            [
                ("to-read", "goodreads_csv", "Piranesi", "Susanna Clarke", "", "9781635575637"),
                ("to-read", "goodreads_rss", "Piranesi: A Novel", "Susanna Clarke", "", "9781635575637"),
                ("did-not-finish", "storygraph_csv", "Piranesi (Unabridged)", "Susanna Clarke", "Foreword Author", None),
                ("to-read", "bookwyrm_csv", "Piranesi", "Susanna Clarke", "", None),
                ("to-read", "calibre_csv", "Piranesi", "Susanna Clarke", "", "9781635575637"),
                ("to-read", "openlibrary_csv", "Piranesi", "Susanna Clarke", "", None),
                ("to-read", "openreads_csv", "Piranesi", "Susanna Clarke", "", None),
                ("to-read", "librarything_tsv", "Piranesi", "Susanna Clarke", "", None),
                ("currently-reading", "legacy", "Piranesi", "Susanna Clarke", "", None),
                ("to-read", "goodreads_csv", "The Dark Tower: The Drawing of the Three", "Stephen King", "", None),
                ("to-read", "storygraph_csv", "Unrelated Shelf Book", "Other Author", "", None),
            ],
        )

    # Temporarily clear suppressed shelves so 301 is served and gets an impression, then re-seed
    with transaction() as con:
        con.execute(
            "DELETE FROM goodreads_shelf_items WHERE source IN ('legacy', 'storygraph_csv') AND title LIKE 'Piranesi%'"
        )
    asyncio.run(score_all("local", "hashing-768"))
    recs, run_id = tracked_recommendations(limit=5)
    assert any(int(r["id"]) == 301 for r in recs) and run_id
    with transaction() as con:
        con.execute(
            "UPDATE recommendation_impressions SET presented_at='2026-01-01T00:00:00+00:00' WHERE candidate_id=301"
        )
        con.executemany(
            "INSERT INTO goodreads_shelf_items(shelf, source, title, author, additional_authors, isbn) "
            "VALUES(?, ?, ?, ?, ?, ?)",
            [
                ("currently-reading", "legacy", "Piranesi", "Susanna Clarke", "", None),
                ("did-not-finish", "storygraph_csv", "Piranesi (Unabridged)", "Susanna Clarke", "Foreword Author", None),
            ],
        )

    with TestClient(app, headers=authenticated_headers()) as client:
        resp = client.post("/api/recommendations/301/read", json={"rating": 4.5})
        assert resp.status_code == 200
        read_id = int(resp.json()["read_id"])
        sequel_resp = client.post("/api/recommendations/302/read", json={"rating": 4})
        assert sequel_resp.status_code == 200

    with connect() as con:
        remaining = [
            tuple(item)
            for item in con.execute(
                "SELECT source, shelf, title FROM goodreads_shelf_items ORDER BY source, title"
            ).fetchall()
        ]
    assert remaining == [
        ("goodreads_csv", "to-read", "The Dark Tower: The Drawing of the Three"),
        ("storygraph_csv", "to-read", "Unrelated Shelf Book"),
    ]
    outcome = row("SELECT * FROM recommendation_outcomes WHERE read_id=?", (read_id,))
    assert outcome is not None
    assert outcome["label_kind"] == "rating_positive"


def test_csv_import_endpoint_returns_synced_shelf_counts_without_changing_import_csv_default(
    tmp_path: Path, monkeypatch
) -> None:
    from afterword_engine.ingestion import import_csv

    db_path = tmp_path / "csv_shelf_counts.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)

    shelf_only_gr = (
        "Title,Author,My Rating,Date Read,Exclusive Shelf\n"
        "Book A,Author A,0,,to-read\n"
        "Book B,Author B,0,,to-read\n"
        "Book C,Author C,0,,currently-reading\n"
    ).encode("utf-8")

    # Default direct call signature stays unchanged for backward compatibility
    assert import_csv(shelf_only_gr) == {"imported": 0, "source": "goodreads_csv"}
    assert import_csv(shelf_only_gr, include_shelves=True) == {
        "imported": 0,
        "source": "goodreads_csv",
        "shelves": {"to-read": 2, "currently-reading": 1, "did-not-finish": 0},
    }

    # Intra-CSV shelf-to-read promotion returns post-promotion shelf counts from the import transaction,
    # and a subsequent header-minimal read-only CSV without shelf rows reports 0 synced shelves.
    promoted_gr = (
        "Title,Author,My Rating,Date Read,Exclusive Shelf\n"
        "Book A,Author A,0,,to-read\n"
        "Book A,Author A,5,2026/02/10,read\n"
        "Book B,Author B,0,,to-read\n"
        "Book Quit,Author Quit,2,,dnf\n"
        "Book Redeemed,Author Redeemed,1,,did-not-finish\n"
        "Book Redeemed,Author Redeemed,4,2026/02/12,read\n"
    ).encode("utf-8")
    assert import_csv(promoted_gr, include_shelves=True) == {
        "imported": 2,
        "source": "goodreads_csv",
        "shelves": {"to-read": 1, "currently-reading": 0, "did-not-finish": 1},
    }
    minimal_read_gr = (
        "Title,Author,My Rating,Date Read\n"
        "Book D,Author D,4,2026/02/11\n"
    ).encode("utf-8")
    assert import_csv(minimal_read_gr, include_shelves=True) == {
        "imported": 1,
        "source": "goodreads_csv",
        "shelves": {"to-read": 0, "currently-reading": 0, "did-not-finish": 0},
    }

    shelf_only_sg = (
        "Title,Authors,Read Status,Star Rating,Last Date Read\n"
        "Story A,Writer A,to-read,,\n"
        "Story Quit,Writer Q,did-not-finish,1.5,2026/02/05\n"
    ).encode("utf-8")
    with TestClient(app, headers=authenticated_headers()) as client:
        res = client.post(
            "/api/import/csv",
            files={"file": ("storygraph.csv", shelf_only_sg, "text/csv")},
        )
    assert res.status_code == 200
    body = res.json()
    assert body["imported"] == 0
    assert body["source"] == "storygraph_csv"
    assert body["shelves"] == {"to-read": 1, "currently-reading": 0, "did-not-finish": 1}
    assert body["shelf_items"] == 2
    assert body["job_id"]

    shelf_only_bw = (
        "remote_id,title,author_text,shelf_name\n"
        "https://bw.example/1,BookWyrm Queue,Writer BW,To Read\n"
    ).encode("utf-8")
    with TestClient(app, headers=authenticated_headers()) as client:
        bw_res = client.post(
            "/api/import/csv",
            files={"file": ("bookwyrm.csv", shelf_only_bw, "text/csv")},
        )
    assert bw_res.status_code == 200
    bw_body = bw_res.json()
    assert bw_body["imported"] == 0
    assert bw_body["source"] == "bookwyrm_csv"
    assert bw_body["shelves"] == {"to-read": 1, "currently-reading": 0, "did-not-finish": 0}
    assert bw_body["shelf_items"] == 1
    assert bw_body["job_id"]


def test_shared_batch_shelf_purge_preserves_runs_impressions_outcomes_librarr_events_and_eval_splits(
    tmp_path: Path, monkeypatch
) -> None:
    import json
    from afterword_engine import evaluation, ingestion
    from afterword_engine.database import connect, transaction
    from afterword_engine.ingestion import import_csv, import_goodreads_csv
    from afterword_engine.learning import record_event_in_connection
    from afterword_engine.main import _sync_goodreads_rss, tracked_recommendations
    from afterword_engine.scoring import TO_READ_SHELF_EXPLANATIONS

    db_path = tmp_path / "shared_batch_shelf_preserve_runs.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)

    rss_url_1 = "https://www.goodreads.com/review/list_rss/12345?key=secret&shelf=read"
    rss_url_2 = "https://www.goodreads.com/review/list_rss/67890?key=secret&shelf=read"

    with transaction() as con:
        con.execute(
            "INSERT INTO sources(id, name, url, kind, enabled) "
            "VALUES(999, 'Curated', 'https://example.com/feed', 'rss', 1)"
        )
        con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source) "
            "VALUES('Hyperion', 'Dan Simmons', 5.0, '2025-01-05', 'goodreads_csv')"
        )
        for cid, title, author in (
            (401, "RSS Shelf Ephemeral", "Author Ephemeral"),
            (402, "Librarr Acquired Book", "Author Librarr"),
            (403, "Evaluated Positive Book", "Author Positive"),
            (404, "Evaluated Negative Book", "Author Negative"),
            (405, "SG Queued Book", "Author SG"),
        ):
            con.execute(
                "INSERT INTO candidates(id, source_id, title, author, description, genres, status, score, normalized_key) "
                "VALUES(?, 999, ?, ?, 'Far-future space opera', '[\"science fiction\"]', 'new', 0.0, ?)",
                (cid, title, author, normalize_key(title, author)),
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted', quality_score=0.95, "
                "metadata_confidence=1.0 WHERE candidate_id=?",
                (cid,),
            )

    # Seed Goodreads CSV shelf + RSS to-read shelf + StoryGraph to-read shelf so all 5 candidates
    # share the exact same `score_all` scoring batch.
    gr_csv = (
        "Title,Author,My Rating,Date Read,Date Added,Exclusive Shelf,ISBN13\n"
        "Hyperion,Dan Simmons,5,2025/01/05,2025/01/01,read,\n"
        "Goodreads Kept Queue,Author GRKept,0,,2026/01/02,to-read,\n"
    ).encode("utf-8")
    assert import_goodreads_csv(gr_csv) == 1

    sg_csv_initial = (
        "Title,Authors,ISBN/UID,Read Status,Date Added,Last Date Read,Star Rating\n"
        "SG Queued Book,Author SG,,to-read,2026/01/03,,\n"
    ).encode("utf-8")
    assert import_csv(sg_csv_initial) == {"imported": 0, "source": "storygraph_csv"}

    read_rss_xml = b"""<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel></channel></rss>"""
    to_read_rss_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>RSS Shelf Ephemeral</title>
        <author_name>Author Ephemeral</author_name>
      </item>
    </channel></rss>"""

    async def rss_initial_fetch(url: str, **kwargs):
        if "shelf=to-read" in url:
            return to_read_rss_xml, "application/xml"
        return read_rss_xml, "application/xml"

    monkeypatch.setattr(ingestion, "fetch_bytes", rss_initial_fetch)
    assert asyncio.run(_sync_goodreads_rss(rss_url_1))["shelves"] == {
        "to-read": 1,
        "currently-reading": 0,
    }

    # Score all 5 candidates in ONE shared scoring batch.
    assert asyncio.run(score_all("local", "hashing-768")) == 5

    # Serve 5 chronological runs (so evaluation.py 60/20/20 split has 3 train, 1 validation, 1 test)
    # and attach outcomes + a historical `librarr_import` event linked to run 0.
    run_ids: list[str] = []
    for idx in range(5):
        with connect() as con:
            served, rid = tracked_recommendations(
                status="recommended", limit=10, offset=0, connection=con
            )
        assert rid is not None and len(served) == 5
        run_ids.append(rid)
        ts = f"2026-02-0{idx + 1}T12:00:00+00:00"
        with transaction() as con:
            con.execute(
                "UPDATE recommendation_runs SET created_at=? WHERE id=?",
                (ts, rid),
            )
            con.execute(
                "UPDATE recommendation_impressions SET presented_at=?, visible_at=? WHERE run_id=?",
                (ts, ts, rid),
            )
            record_event_in_connection(
                con,
                event_key=f"eval-pos:{idx}",
                candidate_id=403,
                event_type="save",
                run_id=rid,
                value=1.0,
                source="ui_feedback",
                occurred_at=ts,
                label=1.0,
                label_kind="explicit_feedback",
                confidence=1.0,
            )
            record_event_in_connection(
                con,
                event_key=f"eval-neg:{idx}",
                candidate_id=404,
                event_type="reject",
                run_id=rid,
                value=0.0,
                source="ui_feedback",
                occurred_at=ts,
                label=0.0,
                label_kind="explicit_feedback",
                confidence=1.0,
            )
            if idx == 0:
                record_event_in_connection(
                    con,
                    event_key="librarr:402",
                    candidate_id=402,
                    event_type="librarr_import",
                    run_id=rid,
                    value=1.0,
                    source="librarr",
                    occurred_at=ts,
                    label=1.0,
                    label_kind="acquisition_intent",
                    confidence=0.7,
                )

    with connect() as con:
        shared_batch_id = con.execute(
            "SELECT score_batch_id FROM candidates WHERE id=401"
        ).fetchone()[0]
        assert shared_batch_id is not None
        pre_impressions_count = con.execute(
            "SELECT COUNT(*) FROM recommendation_impressions"
        ).fetchone()[0]
        pre_outcomes_count = con.execute(
            "SELECT COUNT(*) FROM recommendation_outcomes"
        ).fetchone()[0]
        pre_expl_401 = json.loads(
            con.execute("SELECT explanation FROM candidates WHERE id=401").fetchone()[0]
        )
        assert any(item in TO_READ_SHELF_EXPLANATIONS for item in pre_expl_401)
        con.execute("DELETE FROM jobs WHERE kind='score'")
        con.commit()

    baseline_eval_rows = evaluation.load_rows(db_path)
    baseline_splits = {
        name: [ (r["run_id"], r["candidate_id"], r["label"]) for r in items ]
        for name, items in evaluation.temporal_split(baseline_eval_rows).items()
    }
    assert len({r[0] for r in baseline_splits["train"]}) == 3
    assert len({r[0] for r in baseline_splits["validation"]}) == 1
    assert len({r[0] for r in baseline_splits["test"]}) == 1

    # 1) Sync Goodreads RSS with an empty `to-read` feed (removing `RSS Shelf Ephemeral`).
    async def rss_empty_fetch(url: str, **kwargs):
        return read_rss_xml, "application/xml"

    monkeypatch.setattr(ingestion, "fetch_bytes", rss_empty_fetch)
    asyncio.run(_sync_goodreads_rss(rss_url_1))

    with connect() as con:
        # Shared scoring batch, replay snapshots, and 401's shelf-boosted exposures are scrubbed...
        assert (
            con.execute(
                "SELECT 1 FROM scoring_batches WHERE id=?", (shared_batch_id,)
            ).fetchone()
            is None
        )
        for rid in run_ids:
            assert (
                con.execute(
                    "SELECT 1 FROM recommendation_run_evidence WHERE run_id=?", (rid,)
                ).fetchone()
                is None
            )
            assert (
                con.execute(
                    "SELECT 1 FROM recommendation_evidence_exposures "
                    "WHERE run_id=? AND candidate_id=401",
                    (rid,),
                ).fetchone()
                is None
            )
            # Non-boosted exposures on the same runs remain intact.
            assert (
                con.execute(
                    "SELECT 1 FROM recommendation_evidence_exposures "
                    "WHERE run_id=? AND candidate_id=402",
                    (rid,),
                ).fetchone()
                is not None
            )
        # ...while ALL `recommendation_runs`, `recommendation_impressions`, `recommendation_outcomes`,
        # and `librarr_import` events remain intact, 401's stale shelf explanation is cleared,
        # and a background `score` job was scheduled!
        assert (
            con.execute("SELECT COUNT(*) FROM recommendation_runs").fetchone()[0] == 5
        )
        assert (
            con.execute("SELECT COUNT(*) FROM recommendation_impressions").fetchone()[0]
            == pre_impressions_count
        )
        assert (
            con.execute("SELECT COUNT(*) FROM recommendation_outcomes").fetchone()[0]
            == pre_outcomes_count
        )
        assert (
            con.execute(
                "SELECT event_type, run_id FROM recommendation_events WHERE event_key='librarr:402'"
            ).fetchone()
            is not None
        )
        post_expl_401 = json.loads(
            con.execute("SELECT explanation FROM candidates WHERE id=401").fetchone()[0]
        )
        assert not any(item in TO_READ_SHELF_EXPLANATIONS for item in post_expl_401)
        assert (
            con.execute(
                "SELECT COUNT(*) FROM jobs WHERE kind='score' AND status='queued'"
            ).fetchone()[0]
            == 1
        )

    # 2) Re-seed RSS shelf + score, then edit and clear RSS URL via `PUT /api/settings/goodreads-rss`:
    #    `librarr_import` events and runs survive both URL edits and disconnects, and a score job is queued.
    monkeypatch.setattr(ingestion, "fetch_bytes", rss_initial_fetch)
    asyncio.run(_sync_goodreads_rss(rss_url_1))
    assert asyncio.run(score_all("local", "hashing-768")) >= 1
    with transaction() as con:
        con.execute("DELETE FROM jobs WHERE kind='score'")

    with TestClient(app, headers=authenticated_headers()) as client:
        assert client.put("/api/settings/goodreads-rss", json={"url": rss_url_1}).status_code == 200
        assert client.put("/api/settings/goodreads-rss", json={"url": rss_url_2}).status_code == 200
        with connect() as con:
            assert (
                con.execute(
                    "SELECT COUNT(*) FROM jobs WHERE kind='score' AND status='queued'"
                ).fetchone()[0]
                == 1
            )
            assert (
                con.execute(
                    "SELECT COUNT(*) FROM recommendation_events WHERE event_key='librarr:402'"
                ).fetchone()[0]
                == 1
            )
        assert client.put("/api/settings/goodreads-rss", json={"url": ""}).status_code == 200

    # 3) Re-import StoryGraph CSV updating queued books (dropping `SG Queued Book`, adding `SG Next Book`):
    #    Goodreads CSV shelf rows stay intact and `evaluation.py` 60/20/20 run splits stay unchanged!
    sg_csv_updated = (
        "Title,Authors,ISBN/UID,Read Status,Date Added,Last Date Read,Star Rating\n"
        "SG Next Book,Author SGNext,,to-read,2026/02/10,,\n"
    ).encode("utf-8")
    assert import_csv(sg_csv_updated) == {"imported": 0, "source": "storygraph_csv"}

    with connect() as con:
        gr_rows = [
            tuple(r)
            for r in con.execute(
                "SELECT shelf, title, author FROM goodreads_shelf_items WHERE source='goodreads_csv'"
            ).fetchall()
        ]
        sg_rows = [
            tuple(r)
            for r in con.execute(
                "SELECT shelf, title, author FROM goodreads_shelf_items WHERE source='storygraph_csv'"
            ).fetchall()
        ]
        assert gr_rows == [("to-read", "Goodreads Kept Queue", "Author GRKept")]
        assert sg_rows == [("to-read", "SG Next Book", "Author SGNext")]
        assert (
            con.execute(
                "SELECT COUNT(*) FROM recommendation_events WHERE event_key='librarr:402'"
            ).fetchone()[0]
            == 1
        )

    post_eval_rows = evaluation.load_rows(db_path)
    post_splits = {
        name: [ (r["run_id"], r["candidate_id"], r["label"]) for r in items ]
        for name, items in evaluation.temporal_split(post_eval_rows).items()
    }
    assert post_splits == baseline_splits


def test_rebuild_goodreads_shelf_items_migration_preserves_storygraph_csv_and_multi_tracker_rows(
    tmp_path: Path, monkeypatch
) -> None:
    import sqlite3

    from afterword_engine.database import (
        MIGRATIONS,
        _rebuild_goodreads_shelf_items_migration,
        connect,
        transaction,
    )

    # 1. Pre-v37 schema rebuild accepts and preserves 'storygraph_csv' rows instead of downgrading to 'legacy'.
    pre37_db = tmp_path / "rebuild_pre37_storygraph.db"
    con = sqlite3.connect(str(pre37_db))
    con.row_factory = sqlite3.Row
    try:
        con.execute(
            "CREATE TABLE schema_migrations ("
            "version INTEGER PRIMARY KEY, "
            "applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
        )
        for version, sql in MIGRATIONS:
            if version >= 37:
                break
            _execute_migration_script(con, sql)
            con.execute(
                "INSERT OR IGNORE INTO schema_migrations(version) VALUES(?)",
                (version,),
            )
        con.execute("ALTER TABLE goodreads_shelf_items ADD COLUMN custom_tag TEXT DEFAULT ''")
        con.execute(
            "INSERT INTO goodreads_shelf_items"
            "(shelf, source, title, author, additional_authors, isbn, custom_tag) VALUES "
            "('to-read', 'storygraph_csv', 'SG Pre37 Queue', 'Author SG', 'Translator SG', '9780441172719', 'sg-tag'),"
            "('currently-reading', 'goodreads_csv', 'GR Pre37 Active', 'Author GR', '', NULL, 'gr-tag')"
        )
        _rebuild_goodreads_shelf_items_migration(con)
        rebuilt_pre37 = [
            tuple(row)
            for row in con.execute(
                "SELECT shelf, source, title, author, additional_authors, isbn, custom_tag "
                "FROM goodreads_shelf_items ORDER BY title"
            ).fetchall()
        ]
        assert rebuilt_pre37 == [
            ("currently-reading", "goodreads_csv", "GR Pre37 Active", "Author GR", "", None, "gr-tag"),
            ("to-read", "storygraph_csv", "SG Pre37 Queue", "Author SG", "Translator SG", "9780441172719", "sg-tag"),
        ]
        con.commit()
    finally:
        con.close()

    # 2. Post-v37 schema rebuild preserves storygraph_csv, widened trackers, and did-not-finish shelves.
    post37_db = tmp_path / "rebuild_post37_storygraph.db"
    monkeypatch.setattr(settings, "db", str(post37_db))
    initialize(seed_demo=False)
    with transaction() as con2:
        con2.execute(
            "INSERT INTO goodreads_shelf_items(shelf, source, title, author) VALUES "
            "('to-read', 'storygraph_csv', 'SG Post37 Queue', 'Author SG'),"
            "('to-read', 'bookwyrm_csv', 'BW Post37 Queue', 'Author BW'),"
            "('did-not-finish', 'goodreads_rss', 'DNF RSS Item', 'Author DNF')"
        )
        _rebuild_goodreads_shelf_items_migration(con2)
    with connect() as con2:
        rebuilt_post37 = [
            tuple(row)
            for row in con2.execute(
                "SELECT shelf, source, title, author FROM goodreads_shelf_items ORDER BY title"
            ).fetchall()
        ]
    assert rebuilt_post37 == [
        ("to-read", "bookwyrm_csv", "BW Post37 Queue", "Author BW"),
        ("did-not-finish", "goodreads_rss", "DNF RSS Item", "Author DNF"),
        ("to-read", "storygraph_csv", "SG Post37 Queue", "Author SG"),
    ]


def test_shelf_only_storygraph_csv_purges_demo_reads_and_scores_cleanly_without_reads(
    tmp_path: Path, monkeypatch
) -> None:
    import json

    from afterword_engine.database import connect, transaction
    from afterword_engine.ingestion import import_csv
    from afterword_engine.scoring import STORYGRAPH_TO_READ_EXPLANATION, score_all

    db_path = tmp_path / "shelf_only_demo_purge.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=True)

    with transaction() as con:
        assert con.execute("SELECT COUNT(*) FROM reads WHERE source='demo'").fetchone()[0] > 0
        con.execute("INSERT INTO sources(id, name, url, kind, enabled) VALUES(99, 'Editorial', 'https://example.com/feed', 'rss', 1)")
        for cid, title, author in (
            (9901, "SG Queue Pick", "Writer One"),
            (9902, "SG Active Pick", "Writer Two"),
            (9903, "Baseline Pick", "Writer Three"),
        ):
            con.execute(
                "INSERT INTO candidates(id, source_id, title, author, description, status, normalized_key) "
                "VALUES(?, 99, ?, ?, 'Thoughtful literary novel.', 'new', ?)",
                (cid, title, author, normalize_key(title, author)),
            )
            con.execute(
                "INSERT OR REPLACE INTO candidate_quality(candidate_id, quality_status, quality_score, audit_version) "
                "VALUES(?, 'accepted', 0.9, 1)",
                (cid,),
            )

    sg_shelf_only = (
        "Title,Authors,Read Status,Star Rating,Last Date Read\n"
        "SG Queue Pick,Writer One,to-read,,\n"
        "SG Active Pick,Writer Two,currently-reading,,\n"
    ).encode("utf-8")
    result = import_csv(sg_shelf_only, include_shelves=True)
    assert result == {
        "imported": 0,
        "source": "storygraph_csv",
        "shelves": {"to-read": 1, "currently-reading": 1, "did-not-finish": 0},
    }

    with connect() as con:
        assert con.execute("SELECT COUNT(*) FROM reads").fetchone()[0] == 0
        assert con.execute("SELECT COUNT(*) FROM candidates WHERE status='shortlisted'").fetchone()[0] == 0

    scored = asyncio.run(score_all("local", "hashing-768"))
    assert scored >= 1
    with connect() as con:
        q_row = con.execute(
            "SELECT status, score, explanation FROM candidates WHERE id=9901"
        ).fetchone()
        active_status = con.execute(
            "SELECT status FROM candidates WHERE id=9902"
        ).fetchone()[0]
        base_score = con.execute(
            "SELECT score FROM candidates WHERE id=9903"
        ).fetchone()[0]
    assert q_row["status"] == "recommended"
    assert json.loads(q_row["explanation"])[0] == STORYGRAPH_TO_READ_EXPLANATION
    assert q_row["score"] > base_score
    assert active_status == "hidden"


def test_asymmetric_identity_lookup_cleans_completed_read_variants_across_csv_and_rss_without_removing_sequels(
    tmp_path: Path, monkeypatch
) -> None:
    from afterword_engine.database import connect, transaction
    from afterword_engine.identity import read_metadata_identity_hash
    from afterword_engine.ingestion import import_csv

    db_path = tmp_path / "asymmetric_shelf_cleanup.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)

    # Seed StoryGraph and Goodreads shelf variants:
    # - subtitle variant ("Piranesi: A Novel")
    # - ISBN-only edition variant ("Piranesi Collector's Printing" / different title sharing ISBN)
    # - co-author edition variant
    # - unread sequel sharing a series prefix ("The Dark Tower: The Drawing of the Three")
    # - cross-tracker shelf item that must remain isolated
    with transaction() as con:
        con.execute(
            "INSERT INTO goodreads_shelf_items"
            "(shelf, source, title, author, additional_authors, isbn, openlibrary_work_id) VALUES "
            "('to-read', 'storygraph_csv', 'Piranesi: A Novel', 'Susanna Clarke', '', NULL, NULL),"
            "('currently-reading', 'storygraph_csv', 'Translated Piranesi Edition', 'Different Credit', '', '9781635575637', NULL),"
            "('to-read', 'storygraph_csv', 'Good Omens: A Novel', 'Neil Gaiman', 'Terry Pratchett', NULL, NULL),"
            "('to-read', 'storygraph_csv', 'The Dark Tower: The Drawing of the Three', 'Stephen King', '', NULL, NULL),"
            "('to-read', 'goodreads_csv', 'Piranesi: A Novel', 'Susanna Clarke', '', NULL, NULL),"
            "('to-read', 'goodreads_rss', 'Dune: Deluxe Edition', 'Frank Herbert', '', NULL, NULL),"
            "('to-read', 'goodreads_rss', 'Dune: Messiah', 'Frank Herbert', '', NULL, NULL),"
            "('currently-reading', 'goodreads_csv', 'Dune French Tie-In', 'Frank Herbert', '', '9780441172719', NULL),"
            "('to-read', 'legacy', 'Left Hand Collector Box', 'Ursula K. Le Guin', '', NULL, '/works/OL59864W'),"
            "('to-read', 'goodreads_rss', 'The Dark Tower: The Waste Lands', 'Stephen King', '', NULL, NULL)"
        )
        # Pre-seed an unrated read with a verified Open Library work ID to ensure RSS promotion uses verified work IDs too.
        con.execute(
            "INSERT INTO reads(id, title, author, rating, isbn, source) "
            "VALUES(1, 'The Left Hand of Darkness', 'Ursula K. Le Guin', NULL, NULL, 'goodreads_csv')"
        )
        read_row = dict(
            con.execute("SELECT * FROM reads WHERE id=1").fetchone()
        )
        con.execute(
            "INSERT INTO read_metadata(read_id, verified_work_id, identity_provider, identity_provider_id, identity_hash) "
            "VALUES(1, '/works/OL59864W', 'openlibrary', '/works/OL59864W', ?)",
            (read_metadata_identity_hash(read_row),),
        )

    # 1. StoryGraph CSV read import cleans StoryGraph subtitle, ISBN, and co-author shelf variants,
    #    while preserving the unread series sequel and Goodreads' shelf copy of Piranesi.
    sg_reads = (
        "Title,Authors,Contributors,ISBN/UID,Star Rating,Last Date Read\n"
        "Piranesi,Susanna Clarke,,9781635575637,5.0,2026/02/15\n"
        "Good Omens,\"Terry Pratchett, Neil Gaiman\",,,4.5,2026/02/16\n"
        "The Dark Tower: The Gunslinger,Stephen King,,,4.0,2026/02/17\n"
    ).encode("utf-8")
    assert import_csv(sg_reads) == {"imported": 3, "source": "storygraph_csv"}

    with connect() as con:
        sg_remaining = [
            row["title"]
            for row in con.execute(
                "SELECT title FROM goodreads_shelf_items WHERE source='storygraph_csv' ORDER BY title"
            ).fetchall()
        ]
        gr_piranesi = con.execute(
            "SELECT COUNT(*) FROM goodreads_shelf_items WHERE source='goodreads_csv' AND title='Piranesi: A Novel'"
        ).fetchone()[0]
    assert sg_remaining == ["The Dark Tower: The Drawing of the Three"]
    assert gr_piranesi == 1

    # 2. Goodreads RSS read sync cleans Goodreads RSS/CSV/legacy subtitle, ISBN, and verified work_id variants,
    #    while preserving Goodreads' unread sequel and StoryGraph's shelf row.
    rss_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Dune</title>
        <author_name>Frank Herbert</author_name>
        <user_rating>5</user_rating>
        <user_read_at>Wed, 18 Feb 2026 00:00:00 +0000</user_read_at>
        <isbn>9780441172719</isbn>
      </item>
      <item>
        <title>The Left Hand of Darkness</title>
        <author_name>Ursula K. Le Guin</author_name>
        <user_rating>5</user_rating>
        <user_read_at>Thu, 19 Feb 2026 00:00:00 +0000</user_read_at>
      </item>
      <item>
        <title>The Dark Tower: The Gunslinger</title>
        <author_name>Stephen King</author_name>
        <user_rating>4</user_rating>
        <user_read_at>Fri, 20 Feb 2026 00:00:00 +0000</user_read_at>
      </item>
    </channel></rss>"""

    async def fake_read_rss(url: str, **kwargs):
        return rss_xml, "application/rss+xml"

    monkeypatch.setattr(ingestion, "fetch_bytes", fake_read_rss)
    assert (
        asyncio.run(
            import_goodreads_rss("https://www.goodreads.com/review/list_rss/12345?key=secret&shelf=read")
        )
        == 3
    )

    with connect() as con:
        remaining_all = [
            (row["source"], row["title"])
            for row in con.execute(
                "SELECT source, title FROM goodreads_shelf_items ORDER BY source, title"
            ).fetchall()
        ]
    assert remaining_all == [
        ("goodreads_csv", "Piranesi: A Novel"),
        ("goodreads_rss", "Dune: Messiah"),
        ("goodreads_rss", "The Dark Tower: The Waste Lands"),
        ("storygraph_csv", "The Dark Tower: The Drawing of the Three"),
    ]


def test_shared_digest_and_discover_runs_preserve_outcomes_and_events_across_shelf_purge(
    tmp_path: Path, monkeypatch
) -> None:
    import json
    from afterword_engine import profiles
    import afterword_engine.decision_evidence as decision_evidence_module
    from afterword_engine.database import connect, transaction
    from afterword_engine.ingestion import import_goodreads_csv
    from afterword_engine.learning import record_event_in_connection
    from afterword_engine.scoring import TO_READ_SHELF_EXPLANATIONS

    db_path = tmp_path / "shared_digest_discover_shelf_purge.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)
    profiles.initialize_auth()

    with transaction() as con:
        con.execute(
            "INSERT INTO sources(id, name, url, kind, enabled) "
            "VALUES(999, 'Curated', 'https://example.com/feed', 'rss', 1)"
        )
        for cid, title, author in (
            (501, "Digest Shelf Boosted", "Author ShelfBoost"),
            (502, "Discover Saved Pick", "Author Discover"),
            (503, "Digest Reviewed Pick", "Author Digest"),
        ):
            con.execute(
                "INSERT INTO candidates("
                "id, source_id, title, author, description, genres, status, score, normalized_key"
                ") VALUES(?, 999, ?, ?, 'Thoughtful speculative novel.', '[\"science fiction\"]', 'new', 0.0, ?)",
                (cid, title, author, normalize_key(title, author)),
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted', quality_score=0.95, "
                "metadata_confidence=1.0 WHERE candidate_id=?",
                (cid,),
            )
        con.execute(
            "INSERT INTO notification_deliveries("
            "id, period_key, channel, status, recipient, candidate_ids"
            ") VALUES(?, ?, 'discord', 'sent', 'webhook', ?)",
            ("delivery-2026-w39", "2026-W39", json.dumps([501, 503])),
        )

    gr_csv_with_shelf = (
        "Title,Author,My Rating,Date Read,Date Added,Exclusive Shelf,ISBN13\n"
        "Hyperion,Dan Simmons,5,2025/01/05,2025/01/01,read,\n"
        "Digest Shelf Boosted,Author ShelfBoost,0,,2026/01/02,to-read,\n"
        "Kept Queue Pick,Author Kept,0,,2026/01/03,to-read,\n"
    ).encode("utf-8")
    assert import_goodreads_csv(gr_csv_with_shelf) == 1
    assert asyncio.run(score_all("local", "hashing-768")) == 3

    with TestClient(app, headers=authenticated_headers()) as client:
        overview_res = client.get("/api/overview", params={"recommendation_limit": 24})
        assert overview_res.status_code == 200
        overview_payload = overview_res.json()
        discover_run_id = overview_payload["recommendation_run_id"]
        assert discover_run_id
        assert {item["id"] for item in overview_payload["recommendations"]} == {501, 502, 503}

        digest_res = client.get("/api/digest/review", params={"period": "2026-W39"})
        assert digest_res.status_code == 200
        digest_payload = digest_res.json()
        digest_run_id = digest_payload["recommendation_run_id"]
        assert digest_run_id and digest_run_id != discover_run_id
        assert {item["id"] for item in digest_payload["items"]} == {501, 503}
        assert all(
            item["recommendation_run_id"] == digest_run_id
            for item in digest_payload["items"]
        )

        # Mixed Discover + digest_review bulk feedback (#373 per-item run_ids provenance).
        bulk_res = client.post(
            "/api/recommendations/bulk-feedback",
            json={
                "ids": [502, 503],
                "action": "save",
                "run_ids": {"502": discover_run_id, "503": digest_run_id},
            },
        )
        assert bulk_res.status_code == 200
        assert bulk_res.json()["updated"] == 2

    with transaction() as con:
        record_event_in_connection(
            con,
            event_key="librarr:503",
            candidate_id=503,
            event_type="librarr_import",
            run_id=digest_run_id,
            value=1.0,
            source="librarr",
            occurred_at="2026-03-10T12:00:00+00:00",
            label=1.0,
            label_kind="acquisition_intent",
            confidence=0.7,
        )
        shared_batch_id = con.execute(
            "SELECT score_batch_id FROM candidates WHERE id=501"
        ).fetchone()[0]
        assert shared_batch_id is not None
        assert (
            con.execute(
                "SELECT COUNT(*) FROM scoring_batch_shelf_matches WHERE batch_id=?",
                (shared_batch_id,),
            ).fetchone()[0]
            > 0
        )
        assert (
            con.execute(
                "SELECT COUNT(*) FROM recommendation_run_shelf_matches WHERE run_id=?",
                (discover_run_id,),
            ).fetchone()[0]
            > 0
        )
        # digest_review records an incomplete digest_subset marker with no full-pool
        # replay payload, so run-level shelf matches are absent while exposure-level
        # shelf matches remain indexed for both Discover and digest_review runs.
        digest_ev_before = con.execute(
            "SELECT capture_status, reason, payload FROM recommendation_run_evidence WHERE run_id=?",
            (digest_run_id,),
        ).fetchone()
        assert digest_ev_before is not None
        assert digest_ev_before["capture_status"] == "incomplete"
        assert digest_ev_before["reason"] == "digest_subset"
        assert digest_ev_before["payload"] is None
        assert (
            con.execute(
                "SELECT COUNT(*) FROM recommendation_run_shelf_matches WHERE run_id=?",
                (digest_run_id,),
            ).fetchone()[0]
            == 0
        )
        for rid in (discover_run_id, digest_run_id):
            assert (
                con.execute(
                    "SELECT COUNT(*) FROM recommendation_exposure_shelf_matches "
                    "WHERE run_id=? AND candidate_id=501",
                    (rid,),
                ).fetchone()[0]
                > 0
            )
        con.execute("DELETE FROM jobs WHERE kind='score'")

    # Spy on archive decompression to verify #454 indexed lookup path stays zero-decompress.
    decompress_calls = 0
    real_read_zlib = decision_evidence_module.read_zlib_json_mapping

    def _spy_read_zlib(*args, **kwargs):
        nonlocal decompress_calls
        decompress_calls += 1
        return real_read_zlib(*args, **kwargs)

    monkeypatch.setattr(decision_evidence_module, "read_zlib_json_mapping", _spy_read_zlib)

    # Re-import Goodreads CSV dropping `Digest Shelf Boosted` from `to-read`.
    gr_csv_without_shelf = (
        "Title,Author,My Rating,Date Read,Date Added,Exclusive Shelf,ISBN13\n"
        "Hyperion,Dan Simmons,5,2025/01/05,2025/01/01,read,\n"
        "Kept Queue Pick,Author Kept,0,,2026/01/03,to-read,\n"
    ).encode("utf-8")
    assert import_goodreads_csv(gr_csv_without_shelf) == 1
    assert decompress_calls == 0

    with connect() as con:
        # Shelf-derived scoring batch, run replay snapshots, shelf-boosted exposures, and
        # #454 shelf match index rows are scrubbed across both Discover and digest_review runs.
        assert (
            con.execute(
                "SELECT 1 FROM scoring_batches WHERE id=?", (shared_batch_id,)
            ).fetchone()
            is None
        )
        assert (
            con.execute(
                "SELECT COUNT(*) FROM scoring_batch_shelf_matches WHERE batch_id=?",
                (shared_batch_id,),
            ).fetchone()[0]
            == 0
        )
        for rid in (discover_run_id, digest_run_id):
            assert (
                con.execute(
                    "SELECT 1 FROM recommendation_run_evidence WHERE run_id=?", (rid,)
                ).fetchone()
                is None
            )
            assert (
                con.execute(
                    "SELECT COUNT(*) FROM recommendation_run_shelf_matches WHERE run_id=?",
                    (rid,),
                ).fetchone()[0]
                == 0
            )
            assert (
                con.execute(
                    "SELECT 1 FROM recommendation_evidence_exposures "
                    "WHERE run_id=? AND candidate_id=501",
                    (rid,),
                ).fetchone()
                is None
            )
            assert (
                con.execute(
                    "SELECT COUNT(*) FROM recommendation_exposure_shelf_matches "
                    "WHERE run_id=? AND candidate_id=501",
                    (rid,),
                ).fetchone()[0]
                == 0
            )

        # Non-shelf exposures remain intact on both runs.
        assert (
            con.execute(
                "SELECT 1 FROM recommendation_evidence_exposures "
                "WHERE run_id=? AND candidate_id=502",
                (discover_run_id,),
            ).fetchone()
            is not None
        )
        assert (
            con.execute(
                "SELECT 1 FROM recommendation_evidence_exposures "
                "WHERE run_id=? AND candidate_id=503",
                (digest_run_id,),
            ).fetchone()
            is not None
        )

        # Both Discover and digest_review runs (including #373 surface provenance),
        # impressions, unrelated outcomes, and unrelated events remain intact.
        discover_meta = json.loads(
            con.execute(
                "SELECT metadata FROM recommendation_runs WHERE id=?",
                (discover_run_id,),
            ).fetchone()[0]
        )
        digest_meta = json.loads(
            con.execute(
                "SELECT metadata FROM recommendation_runs WHERE id=?",
                (digest_run_id,),
            ).fetchone()[0]
        )
        assert discover_meta["status"] == "recommended"
        assert digest_meta["surface"] == "digest_review"

        assert (
            con.execute(
                "SELECT COUNT(*) FROM recommendation_impressions WHERE run_id=?",
                (discover_run_id,),
            ).fetchone()[0]
            == 3
        )
        assert (
            con.execute(
                "SELECT COUNT(*) FROM recommendation_impressions WHERE run_id=?",
                (digest_run_id,),
            ).fetchone()[0]
            == 2
        )

        for cid, expected_run in ((502, discover_run_id), (503, digest_run_id)):
            ev_rows = [
                dict(r)
                for r in con.execute(
                    "SELECT id, run_id, event_type FROM recommendation_events "
                    "WHERE candidate_id=? ORDER BY id",
                    (cid,),
                ).fetchall()
            ]
            assert any(
                r["event_type"] == "save" and r["run_id"] == expected_run
                for r in ev_rows
            )
            live_outcomes = [
                dict(r)
                for r in con.execute(
                    "SELECT i.run_id, o.label, o.confidence "
                    "FROM recommendation_outcomes o "
                    "JOIN recommendation_impressions i ON i.id=o.impression_id "
                    "WHERE i.candidate_id=? AND i.run_id=?",
                    (cid, expected_run),
                ).fetchall()
            ]
            assert live_outcomes
            assert all(o["label"] == 1.0 for o in live_outcomes)
            arch_outcomes = [
                dict(r)
                for r in con.execute(
                    "SELECT label, confidence FROM recommendation_evidence_outcomes "
                    "WHERE run_id=? AND candidate_id=?",
                    (expected_run, cid),
                ).fetchall()
            ]
            assert arch_outcomes
            assert all(o["label"] == 1.0 for o in arch_outcomes)

        librarr_ev = con.execute(
            "SELECT run_id, event_type FROM recommendation_events WHERE event_key='librarr:503'"
        ).fetchone()
        assert librarr_ev is not None
        assert librarr_ev["run_id"] == digest_run_id
        assert librarr_ev["event_type"] == "librarr_import"

        post_expl_501 = json.loads(
            con.execute("SELECT explanation FROM candidates WHERE id=501").fetchone()[0]
        )
        assert not any(item in TO_READ_SHELF_EXPLANATIONS for item in post_expl_501)
        assert (
            con.execute(
                "SELECT COUNT(*) FROM jobs WHERE kind='score' AND status='queued'"
            ).fetchone()[0]
            == 1
        )

def test_mark_read_and_csv_shelf_sync_reconcile_hidden_overlaps_and_guard_unaccepted_work_ids(
    tmp_path: Path, monkeypatch
) -> None:
    from afterword_engine.database import connect, row, transaction
    from afterword_engine.ingestion import import_csv

    db_path = tmp_path / "mark_read_and_csv_overlap_reconcile.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)

    with transaction() as con:
        con.execute(
            "INSERT INTO sources(id, name, url, kind, weight, enabled) "
            "VALUES(998, 'Reconcile Feed', 'https://example.com/reconcile.xml', 'rss', 1.0, 1)"
        )
        # Accepted primary + alternate edition + distinct sequel
        con.executemany(
            "INSERT INTO candidates(id, source_id, title, author, status, score, explanation, normalized_key) "
            "VALUES(?, 998, ?, ?, ?, ?, '[]', ?)",
            [
                (401, "Piranesi", "Susanna Clarke", "recommended", 92.0, "piranesi-primary"),
                (402, "Piranesi: A Novel", "Susanna Clarke", "recommended", 88.0, "piranesi-alt"),
                (403, "The Dark Tower: The Drawing of the Three", "Stephen King", "recommended", 90.0, "dt-2"),
                (404, "Saved Unverified Candidate", "Author Q", "saved", 0.0, "saved-quarantine"),
                (405, "Shelf Suppressed Candidate", "Writer C", "recommended", 86.0, "shelf-suppressed"),
            ],
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted', provider='openlibrary', "
            "work_id='/works/OL20856847W', openlibrary_work_id='/works/OL20856847W' "
            "WHERE candidate_id IN (401, 402)"
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted', provider='openlibrary', "
            "work_id='/works/OL10002W', openlibrary_work_id='/works/OL10002W' "
            "WHERE candidate_id=403"
        )
        # Quarantined candidate carrying an unaccepted openlibrary_work_id must not delete unrelated shelf items
        con.execute(
            "UPDATE candidate_quality SET quality_status='quarantine', "
            "openlibrary_work_id='/works/OL_UNACCEPTED_999W', isbn13='9780307474278', isbn_verified=0 "
            "WHERE candidate_id=404"
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted', provider='openlibrary', "
            "work_id='/works/OL_SHELF_405W', openlibrary_work_id='/works/OL_SHELF_405W' "
            "WHERE candidate_id=405"
        )
        con.executemany(
            "INSERT INTO goodreads_shelf_items(shelf, source, title, author, openlibrary_work_id) "
            "VALUES(?, ?, ?, ?, ?)",
            [
                ("currently-reading", "storygraph_csv", "Piranesi (Audio)", "Susanna Clarke", "/works/OL20856847W"),
                ("to-read", "goodreads_csv", "Unrelated Book With Colliding Work ID", "Different Author", "/works/OL_UNACCEPTED_999W"),
            ],
        )

    with TestClient(app, headers=authenticated_headers()) as client:
        assert client.post("/api/recommendations/401/read", json={"rating": 5}).status_code == 200
        assert client.post("/api/recommendations/404/read", json={"rating": 4}).status_code == 200

    # 402 is hidden as read_overlap with quality_status='accepted'; 403 remains recommended;
    # Piranesi shelf item was promoted/deleted while the unrelated shelf item was NOT deleted by quarantined work ID.
    assert row("SELECT status FROM candidates WHERE id=402")["status"] == "hidden"
    assert row("SELECT quality_status, flags_json FROM candidate_quality WHERE candidate_id=402") == {
        "quality_status": "accepted",
        "flags_json": '["read_overlap"]',
    }
    assert row("SELECT status FROM candidates WHERE id=403")["status"] == "recommended"
    assert (
        row("SELECT openlibrary_work_id FROM reads WHERE title='Saved Unverified Candidate'")[
            "openlibrary_work_id"
        ]
        == ""
    )
    with connect() as con:
        remaining_titles = [
            r["title"] for r in con.execute("SELECT title FROM goodreads_shelf_items").fetchall()
        ]
    assert remaining_titles == ["Unrelated Book With Colliding Work ID"]

    # CSV import with include_shelves=True hides read overlaps immediately, returns synced shelf counts,
    # and restores a score_all shelf-hidden candidate when a subsequent CSV clears currently-reading.
    hide_csv = (
        "Title,Author,My Rating,Date Read,Exclusive Shelf\n"
        "The Dark Tower: The Drawing of the Three,Stephen King,5,2026/02/15,read\n"
        "Shelf Suppressed Candidate,Writer C,0,,currently-reading\n"
    ).encode("utf-8")
    assert import_csv(hide_csv, include_shelves=True) == {
        "imported": 1,
        "source": "goodreads_csv",
        "shelves": {"to-read": 0, "currently-reading": 1, "did-not-finish": 0},
    }
    assert row("SELECT status FROM candidates WHERE id=403")["status"] == "hidden"
    assert row("SELECT quality_status, flags_json FROM candidate_quality WHERE candidate_id=403") == {
        "quality_status": "accepted",
        "flags_json": '["read_overlap"]',
    }
    asyncio.run(score_all("local", "hashing-768"))
    assert row("SELECT status FROM candidates WHERE id=405")["status"] == "hidden"
    assert row("SELECT quality_status FROM candidate_quality WHERE candidate_id=405")["quality_status"] == "accepted"

    clear_csv = (
        "Title,Author,My Rating,Date Read,Exclusive Shelf\n"
        "AnotherQueuedBook,Writer Z,0,,to-read\n"
    ).encode("utf-8")
    assert import_csv(clear_csv, include_shelves=True) == {
        "imported": 0,
        "source": "goodreads_csv",
        "shelves": {"to-read": 1, "currently-reading": 0, "did-not-finish": 0},
    }
    assert row("SELECT status FROM candidates WHERE id=405")["status"] == "new"
    asyncio.run(score_all("local", "hashing-768"))
    assert row("SELECT status FROM candidates WHERE id=405")["status"] == "recommended"


def test_verified_metadata_indexer_and_single_read_projection_skip_invalid_ids_and_unrelated_copies() -> None:
    from collections.abc import Mapping
    from afterword_engine.identity import read_metadata_identity_hash
    from afterword_engine.ingestion import (
        _index_verified_read_metadata_rows,
        _project_read_identity_row,
        read_identity_rows_with_current_verified_work_ids,
    )

    class _CountingMetadataRow(Mapping):
        def __init__(self, payload: dict) -> None:
            self._payload = payload
            self.copy_iter_calls = 0

        def __getitem__(self, key):
            return self._payload[key]

        def __iter__(self):
            self.copy_iter_calls += 1
            return iter(self._payload)

        def __len__(self) -> int:
            return len(self._payload)

    target_read = {
        "id": 42,
        "title": "Good Omens",
        "author": "Neil Gaiman",
        "isbn": "9780060853983",
        "openlibrary_work_id": "",
    }
    second_read = {
        "id": 99,
        "title": "Piranesi",
        "author": "Susanna Clarke",
        "isbn": "9781635575637",
        "openlibrary_work_id": "",
    }
    target_hash = read_metadata_identity_hash(target_read)
    second_hash = read_metadata_identity_hash(second_read)

    unrelated_rows = [
        _CountingMetadataRow(
            {
                "read_id": idx,
                "verified_work_id": f"/works/OL{1000 + idx}W",
                "identity_provider": "openlibrary",
                "identity_provider_id": f"/works/OL{1000 + idx}W",
                "identity_hash": "unrelated-hash",
            }
        )
        for idx in range(1, 40)
    ]
    first_target_row = _CountingMetadataRow(
        {
            "read_id": "42",
            "verified_work_id": "/works/OL11111W",
            "identity_provider": "openlibrary",
            "identity_provider_id": "/works/OL11111W",
            "identity_hash": "stale-earlier-duplicate",
        }
    )
    second_target_row = _CountingMetadataRow(
        {
            "read_id": 42,
            "verified_work_id": "/works/OL262458W",
            "identity_provider": "openlibrary",
            "identity_provider_id": "/works/OL262458W",
            "identity_hash": target_hash,
        }
    )
    second_read_meta = _CountingMetadataRow(
        {
            "read_id": 99,
            "verified_work_id": "/works/OL20856847W",
            "identity_provider": "openlibrary",
            "identity_provider_id": "/works/OL20856847W",
            "identity_hash": second_hash,
        }
    )
    invalid_rows = [
        {},
        {"read_id": None, "verified_work_id": "/works/OL1W"},
        {"read_id": "not-an-int", "verified_work_id": "/works/OL2W"},
        {"read_id": float("inf"), "verified_work_id": "/works/OL3W"},
        None,
    ]
    metadata_rows = [
        *invalid_rows,
        *unrelated_rows[:20],
        first_target_row,
        *unrelated_rows[20:],
        second_target_row,
        second_read_meta,
    ]

    # Empty reads or empty metadata return early without scanning or copying metadata rows.
    assert read_identity_rows_with_current_verified_work_ids([], metadata_rows) == []
    assert read_identity_rows_with_current_verified_work_ids([target_read], []) == [target_read]
    assert read_identity_rows_with_current_verified_work_ids(
        [{"title": "Unsaved Read", "author": "Author"}], metadata_rows
    ) == [{"title": "Unsaved Read", "author": "Author"}]
    assert all(row.copy_iter_calls == 0 for row in unrelated_rows)
    assert first_target_row.copy_iter_calls == 0
    assert second_target_row.copy_iter_calls == 0

    # Single-read fast path skips invalid IDs, avoids copying unrelated rows, and keeps last-row-wins.
    single_projected = read_identity_rows_with_current_verified_work_ids(
        [target_read], metadata_rows
    )
    assert len(single_projected) == 1
    assert single_projected[0] is not target_read
    assert single_projected[0]["quality_work_id"] == "/works/OL262458W"
    assert single_projected[0]["read_metadata_work_id"] == "/works/OL262458W"
    assert single_projected[0]["read_metadata_identity_hash"] == target_hash
    assert all(row.copy_iter_calls == 0 for row in unrelated_rows)
    assert second_read_meta.copy_iter_calls == 0
    assert first_target_row.copy_iter_calls == 1
    assert second_target_row.copy_iter_calls == 1

    # Multi-read path indexes valid rows with last-row-wins and matches helper output.
    indexed = _index_verified_read_metadata_rows(metadata_rows)
    assert 42 in indexed and 99 in indexed
    assert len(indexed) == len(unrelated_rows) + 2
    assert indexed[42]["verified_work_id"] == "/works/OL262458W"
    multi_projected = read_identity_rows_with_current_verified_work_ids(
        [target_read, second_read], metadata_rows
    )
    assert multi_projected == [
        _project_read_identity_row(target_read, indexed),
        _project_read_identity_row(second_read, indexed),
    ]
    assert multi_projected[0] == single_projected[0]
    assert multi_projected[1]["read_metadata_work_id"] == "/works/OL20856847W"


def test_existing_read_reconciler_indexed_metadata_evicts_isbn_changes_and_preserves_coauthors_and_ratings(
    tmp_path: Path, monkeypatch
) -> None:
    from afterword_engine.database import transaction
    from afterword_engine.identity import read_metadata_identity_hash
    from afterword_engine.ingestion import ExistingReadReconciler

    db_path = tmp_path / "reconciler_indexed_metadata.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)

    with transaction() as con:
        con.execute(
            "INSERT OR IGNORE INTO sources(id, name, url, kind, enabled) "
            "VALUES(997, 'Shortlist Source', 'https://example.com/feed.xml', 'rss', 1)"
        )
        omens_id = con.execute(
            "INSERT INTO reads(title, author, additional_authors, rating, read_at, isbn, "
            "openlibrary_work_id, openlibrary_lookup_attempted_at, source) "
            "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "Good Omens",
                "Neil Gaiman",
                "Terry Pratchett",
                5.0,
                "2025/05/10",
                "9780060853983",
                "/works/OL262458W",
                "2026-01-01T00:00:00+00:00",
                "goodreads_csv",
            ),
        ).lastrowid
        piranesi_id = con.execute(
            "INSERT INTO reads(title, author, additional_authors, rating, read_at, isbn, "
            "openlibrary_work_id, source) VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "Piranesi",
                "Susanna Clarke",
                "",
                4.0,
                "2025/06/15",
                "9781635575637",
                "",
                "goodreads_csv",
            ),
        ).lastrowid
        # Read with non-ISBN UID whose stripped digits ('1') collide across 'uid-a-1' -> 'uid-b-1',
        # proving `_metadata_by_read_id.pop(read_id, None)` evicts stale decoupled work IDs even
        # when `read_metadata_identity_hash` would otherwise match.
        decoupled_id = con.execute(
            "INSERT INTO reads(title, author, additional_authors, rating, read_at, isbn, "
            "openlibrary_work_id, source) VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "Solenoid",
                "Mircea Cartarescu",
                "",
                4.5,
                "2025/07/01",
                "uid-a-1",
                "",
                "goodreads_rss",
            ),
        ).lastrowid

        for rid, work_id in (
            (omens_id, "/works/OL262458W"),
            (piranesi_id, "/works/OL20856847W"),
            (decoupled_id, "/works/OL999999W"),
        ):
            db_row = dict(con.execute("SELECT * FROM reads WHERE id=?", (rid,)).fetchone())
            con.execute(
                "INSERT INTO read_metadata(read_id, verified_work_id, identity_provider, "
                "identity_provider_id, identity_hash) VALUES(?, ?, 'openlibrary', ?, ?)",
                (rid, work_id, work_id, read_metadata_identity_hash(db_row)),
            )

        # Shortlisted candidates whose work IDs match Good Omens and Solenoid only via work ID.
        for cid, title, author, work_id in (
            (701, "Translated Good Omens Title", "Different Translator", "/works/OL262458W"),
            (702, "Piranesi (Translated Edition)", "Other Credit", "/works/OL20856847W"),
            (703, "Solenoid Foreign Edition", "Sean Cotter", "/works/OL999999W"),
        ):
            con.execute(
                "INSERT INTO candidates(id, source_id, title, author, status, normalized_key) "
                "VALUES(?, 997, ?, ?, 'saved', ?)",
                (cid, title, author, f"cand-{cid}"),
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted', provider='openlibrary', "
                "work_id=?, openlibrary_work_id=? WHERE candidate_id=?",
                (work_id, work_id, cid),
            )

        reconciler = ExistingReadReconciler(con)
        assert set(reconciler._metadata_by_read_id) == {omens_id, piranesi_id, decoupled_id}

        # 1) Canonical-equivalent ISBN-10 + empty co-author + unrated update on Good Omens, and
        #    older-dated variant + new co-author on Piranesi: metadata stays cached, co-authors
        #    and existing newer ratings/dates are preserved.
        reconciler.upsert_import_batch(
            [
                (
                    "Good Omens",
                    "Neil Gaiman",
                    "",
                    None,
                    "2025/05/12",
                    "0060853980",
                    "goodreads_rss",
                    True,
                ),
                (
                    "Piranesi: A Novel",
                    "Susanna Clarke",
                    "Introduction Writer",
                    2.0,
                    "2025/05/01",
                    "9781635575637",
                    "goodreads_csv",
                ),
            ]
        )
        assert set(reconciler._metadata_by_read_id) == {omens_id, piranesi_id, decoupled_id}
        by_id = {int(item["id"]): item for item in reconciler.items}
        assert by_id[omens_id]["additional_authors"] == "Terry Pratchett"
        assert by_id[omens_id]["rating"] == 5.0
        assert by_id[omens_id]["read_at"] == "2025/05/12"
        assert by_id[omens_id]["isbn"] == "9780060853983"
        assert by_id[omens_id]["read_metadata_work_id"] == "/works/OL262458W"

        assert by_id[piranesi_id]["additional_authors"] == "Introduction Writer"
        assert by_id[piranesi_id]["rating"] == 4.0
        assert by_id[piranesi_id]["read_at"] == "2025/06/15"
        assert by_id[piranesi_id]["read_metadata_work_id"] == "/works/OL20856847W"

        # 2) Changed ISBN on Good Omens and changed non-ISBN UID on Solenoid evict both read IDs
        #    from `_metadata_by_read_id` so stale verified work IDs cannot reattach.
        reconciler.upsert_import_batch(
            [
                (
                    "Good Omens",
                    "Neil Gaiman",
                    "",
                    4.5,
                    "2025/05/20",
                    "9780060853976",
                    "goodreads_rss",
                    True,
                ),
                (
                    "Solenoid",
                    "Mircea Cartarescu",
                    "",
                    5.0,
                    "2025/07/02",
                    "uid-b-1",
                    "goodreads_rss",
                ),
            ]
        )
        assert set(reconciler._metadata_by_read_id) == {piranesi_id}
        by_id = {int(item["id"]): item for item in reconciler.items}
        assert by_id[omens_id]["isbn"] == "9780060853976"
        assert by_id[omens_id]["openlibrary_work_id"] == ""
        assert "read_metadata_work_id" not in by_id[omens_id]
        assert "quality_work_id" not in by_id[omens_id]
        assert by_id[omens_id]["additional_authors"] == "Terry Pratchett"
        assert by_id[omens_id]["rating"] == 4.5

        assert by_id[decoupled_id]["isbn"] == "uid-b-1"
        assert "read_metadata_work_id" not in by_id[decoupled_id]
        assert "quality_work_id" not in by_id[decoupled_id]

        # Only Piranesi retains its verified work ID to transition candidate 702; 701 and 703 stay saved.
        transitioned = reconciler.reconcile_shortlist()
        assert transitioned == [702]


def test_upsert_imported_reads_preserves_first_seen_shelf_delete_order_and_promotes_variants(
    tmp_path: Path, monkeypatch
) -> None:
    from afterword_engine.database import connect, transaction
    from afterword_engine.identity import read_metadata_identity_hash

    db_path = tmp_path / "shelf_delete_order.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)

    with transaction() as con:
        con.execute(
            "INSERT OR IGNORE INTO sources(id, name, url, kind, enabled) "
            "VALUES(996, 'Order Feed', 'https://example.com/order.xml', 'rss', 1)"
        )
        piranesi_id = con.execute(
            "INSERT INTO reads(title, author, rating, read_at, isbn, source) "
            "VALUES('Piranesi', 'Susanna Clarke', 4.0, '2025/02/01', '9781635575637', 'goodreads_csv')"
        ).lastrowid
        piranesi_row = dict(
            con.execute("SELECT * FROM reads WHERE id=?", (piranesi_id,)).fetchone()
        )
        con.execute(
            "INSERT INTO read_metadata(read_id, verified_work_id, identity_provider, "
            "identity_provider_id, identity_hash) VALUES(?, '/works/OL20856847W', 'openlibrary', "
            "'/works/OL20856847W', ?)",
            (piranesi_id, read_metadata_identity_hash(piranesi_row)),
        )
        con.executemany(
            "INSERT INTO goodreads_shelf_items(shelf, source, title, author, openlibrary_work_id) "
            "VALUES(?, ?, ?, ?, ?)",
            [
                ("to-read", "goodreads_csv", "Piranesi", "Susanna Clarke", None),
                ("currently-reading", "goodreads_rss", "Piranesi (Foreign Title)", "Other Translator", "/works/OL20856847W"),
                ("to-read", "goodreads_csv", "Project Hail Mary", "Andy Weir", None),
                ("to-read", "storygraph_csv", "Hyperion", "Dan Simmons", None),
                ("to-read", "goodreads_csv", "Dune", "Frank Herbert", None),
            ],
        )
        con.execute(
            "INSERT INTO candidates(id, source_id, title, author, status, normalized_key) "
            "VALUES(801, 996, 'Project Hail Mary', 'Andy Weir', 'saved', 'phm-801')"
        )

    recorded_delete_calls: list[tuple[tuple[str, ...] | None, list[tuple[str, str]]]] = []
    real_delete = ingestion.delete_matching_goodreads_shelf_items_in_connection

    def _spy_delete(con, items, *, sources=None):
        recorded_delete_calls.append(
            (
                tuple(sources) if sources is not None else None,
                [(str(item.get("title") or ""), str(item.get("author") or "")) for item in items],
            )
        )
        return real_delete(con, items, sources=sources)

    monkeypatch.setattr(
        ingestion, "delete_matching_goodreads_shelf_items_in_connection", _spy_delete
    )

    with transaction() as con:
        ingestion._upsert_imported_reads(
            con,
            [
                # Variant match adds ('Piranesi: A Novel', 'Susanna Clarke') then matched ('Piranesi', 'Susanna Clarke')
                ("Piranesi: A Novel", "Susanna Clarke", "", 5.0, "2025/03/01", "9781635575637", "goodreads_csv"),
                ("Project Hail Mary", "Andy Weir", "", 5.0, "2025/03/02", "9780593135204", "goodreads_csv"),
                # Duplicate incoming key must not reorder first-seen sequence
                ("Piranesi: A Novel", "Susanna Clarke", "", 5.0, "2025/03/03", "9781635575637", "goodreads_rss"),
                ("Hyperion", "Dan Simmons", "", 4.5, "2025/03/04", "9780553283686", "storygraph_csv"),
            ],
            extra_shelf_delete_keys=[
                ("Project Hail Mary", "Andy Weir"),
                ("Extra Raw Key", "Author X"),
                ("Piranesi", "Susanna Clarke"),
            ],
            extra_shelf_delete_sources=("goodreads_csv", "goodreads_rss", "legacy"),
        )

    assert recorded_delete_calls == [
        (
            ("goodreads_csv", "goodreads_rss", "legacy"),
            [
                ("Piranesi: A Novel", "Susanna Clarke"),
                ("Piranesi", "Susanna Clarke"),
                ("Project Hail Mary", "Andy Weir"),
                ("Extra Raw Key", "Author X"),
            ],
        ),
        (
            ("storygraph_csv",),
            [("Hyperion", "Dan Simmons")],
        ),
    ]

    with connect() as con:
        remaining_shelves = con.execute(
            "SELECT shelf, source, title, author FROM goodreads_shelf_items"
        ).fetchall()
        cand_status = con.execute(
            "SELECT status FROM candidates WHERE id=801"
        ).fetchone()["status"]

    # Both exact shelf items and the work-ID-matched foreign shelf variant of Piranesi were promoted,
    # leaving only Dune on to-read, and shortlisted Project Hail Mary transitioned to 'read'.
    assert [(r["shelf"], r["source"], r["title"], r["author"]) for r in remaining_shelves] == [
        ("to-read", "goodreads_csv", "Dune", "Frank Herbert"),
    ]
    assert cand_status == "read"


def test_batch_import_indexes_metadata_once_without_quadratic_row_copies(
    tmp_path: Path, monkeypatch
) -> None:
    from collections.abc import Mapping
    from afterword_engine.database import connect, transaction
    from afterword_engine.identity import read_metadata_identity_hash
    from afterword_engine.ingestion import import_csv

    class _CountingMetadataRow(Mapping):
        def __init__(self, payload: dict) -> None:
            self._payload = payload
            self.copy_iter_calls = 0

        def __getitem__(self, key):
            return self._payload[key]

        def __iter__(self):
            self.copy_iter_calls += 1
            return iter(self._payload)

        def __len__(self) -> int:
            return len(self._payload)

    db_path = tmp_path / "large_import_scaling.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)

    existing_count = 120
    update_count = 90
    new_read_count = 90
    kept_shelf_count = 40

    with transaction() as con:
        for idx in range(existing_count):
            isbn13 = f"978000{idx:06d}"
            digits = isbn13[:12]
            check = (
                10
                - (
                    sum((1 if pos % 2 == 0 else 3) * int(ch) for pos, ch in enumerate(digits))
                    % 10
                )
            ) % 10
            valid_isbn13 = f"{digits}{check}"
            work_id = f"/works/OL{500_000 + idx}W"
            rid = con.execute(
                "INSERT INTO reads(title, author, additional_authors, rating, read_at, isbn, "
                "openlibrary_work_id, source) VALUES(?, ?, ?, ?, ?, ?, ?, 'goodreads_csv')",
                (
                    f"Catalog Book {idx:05d}",
                    f"Primary Author {idx:05d}",
                    "Existing Coauthor" if idx % 2 == 0 else "",
                    4.0,
                    "2025/01/15",
                    valid_isbn13,
                    work_id,
                ),
            ).lastrowid
            read_row = {
                "id": rid,
                "title": f"Catalog Book {idx:05d}",
                "author": f"Primary Author {idx:05d}",
                "isbn": valid_isbn13,
                "openlibrary_work_id": work_id,
            }
            con.execute(
                "INSERT INTO read_metadata(read_id, verified_work_id, identity_provider, "
                "identity_provider_id, identity_hash) VALUES(?, ?, 'openlibrary', ?, ?)",
                (rid, work_id, work_id, read_metadata_identity_hash(read_row)),
            )

        con.executemany(
            "INSERT INTO goodreads_shelf_items(shelf, source, title, author) VALUES(?, 'goodreads_rss', ?, ?)",
            [
                ("to-read", f"New Import Book {idx:05d}", f"New Author {idx:05d}")
                for idx in range(new_read_count)
            ]
            + [
                ("currently-reading", f"Kept RSS Shelf {idx:05d}", f"Shelf Author {idx:05d}")
                for idx in range(kept_shelf_count)
            ],
        )

    loaded_batches: list[list[_CountingMetadataRow]] = []
    real_load = ingestion.load_verified_read_metadata_rows_in_connection

    def _wrapping_load(con):
        wrapped = [_CountingMetadataRow(row) for row in real_load(con)]
        loaded_batches.append(wrapped)
        return wrapped

    index_calls = 0
    real_index = ingestion._index_verified_read_metadata_rows

    def _counting_index(metadata_rows):
        nonlocal index_calls
        index_calls += 1
        return real_index(metadata_rows)

    from collections import Counter

    project_callers: Counter[str] = Counter()
    real_project = ingestion._project_read_identity_row

    def _counting_project(read, metadata_by_read_id):
        import inspect

        project_callers[inspect.stack()[1].function] += 1
        return real_project(read, metadata_by_read_id)

    monkeypatch.setattr(
        ingestion, "load_verified_read_metadata_rows_in_connection", _wrapping_load
    )
    monkeypatch.setattr(ingestion, "_index_verified_read_metadata_rows", _counting_index)
    monkeypatch.setattr(ingestion, "_project_read_identity_row", _counting_project)

    csv_lines = [
        "Title,Author,Additional Authors,My Rating,Date Read,Exclusive Shelf"
    ]
    for idx in range(update_count):
        coauthor = f"Updated Coauthor {idx:05d}" if idx % 3 == 0 else ""
        rating = "0" if idx % 2 == 0 else "5"
        csv_lines.append(
            f"Catalog Book {idx:05d},Primary Author {idx:05d},{coauthor},{rating},2025/02/20,read"
        )
    for idx in range(new_read_count):
        csv_lines.append(
            f"New Import Book {idx:05d},New Author {idx:05d},,5,2025/03/01,read"
        )
    for idx in range(kept_shelf_count):
        csv_lines.append(
            f"CSV Queue Book {idx:05d},Queue Author {idx:05d},,0,,to-read"
        )
    payload = ("\n".join(csv_lines) + "\n").encode("utf-8")

    result = import_csv(payload, include_shelves=True)

    assert result == {
        "imported": update_count + new_read_count,
        "source": "goodreads_csv",
        "shelves": {
            "to-read": kept_shelf_count,
            "currently-reading": 0,
            "did-not-finish": 0,
        },
    }
    # ExistingReadReconciler loads and copies each read_metadata row once (1x vs 1 + 180x before),
    # and total metadata index builds across import_csv(..., include_shelves=True) stay O(1).
    assert len(loaded_batches) == 1
    assert len(loaded_batches[0]) == existing_count
    assert [row.copy_iter_calls for row in loaded_batches[0]] == [1] * existing_count
    assert index_calls == 3
    assert project_callers["_project_row"] == existing_count + update_count + new_read_count

    with connect() as con:
        total_reads = con.execute("SELECT COUNT(*) FROM reads").fetchone()[0]
        total_meta = con.execute("SELECT COUNT(*) FROM read_metadata").fetchone()[0]
        sample_even = con.execute(
            "SELECT additional_authors, rating, openlibrary_work_id FROM reads "
            "WHERE title='Catalog Book 00002'"
        ).fetchone()
        sample_coauthor_updated = con.execute(
            "SELECT additional_authors, rating, openlibrary_work_id FROM reads "
            "WHERE title='Catalog Book 00003'"
        ).fetchone()
        rss_shelves_left = con.execute(
            "SELECT COUNT(*) FROM goodreads_shelf_items WHERE source='goodreads_rss'"
        ).fetchone()[0]
        csv_shelves_left = con.execute(
            "SELECT COUNT(*) FROM goodreads_shelf_items WHERE source='goodreads_csv'"
        ).fetchone()[0]

    assert total_reads == existing_count + new_read_count
    assert total_meta == existing_count
    # idx=2 had rating='0' and empty coauthor -> preserved rating 4.0 and 'Existing Coauthor'
    assert (
        sample_even["additional_authors"],
        sample_even["rating"],
        sample_even["openlibrary_work_id"],
    ) == ("Existing Coauthor", 4.0, "/works/OL500002W")
    # idx=3 had rating='5' and 'Updated Coauthor 00003' -> updated both while keeping verified work_id
    assert (
        sample_coauthor_updated["additional_authors"],
        sample_coauthor_updated["rating"],
        sample_coauthor_updated["openlibrary_work_id"],
    ) == ("Updated Coauthor 00003", 5.0, "/works/OL500003W")
    assert rss_shelves_left == kept_shelf_count
    assert csv_shelves_left == kept_shelf_count


def test_calibre_and_librarything_unrated_undated_imports_preserve_shortlist_and_discover(
    tmp_path: Path, monkeypatch
) -> None:
    from afterword_engine.database import connect, row, transaction
    from afterword_engine.ingestion import import_csv

    db_path = tmp_path / "neutral_shelves_shortlist_discover.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)

    with transaction() as con:
        con.execute(
            "INSERT INTO sources(id, name, url, kind, enabled) "
            "VALUES(910, 'Curated Feed', 'https://example.test/feed', 'rss', 1)"
        )
        for cid, title, author, status in (
            (701, "Untagged Calibre Ebook", "Ursula K. Le Guin", "saved"),
            (702, "Blank LibraryThing Catalog Book", "Octavia E. Butler", "recommended"),
            (703, "False Read Flag Rated Ebook", "Ted Chiang", "recommended"),
        ):
            con.execute(
                "INSERT INTO candidates(id, source_id, title, author, description, genres, status, score, normalized_key) "
                "VALUES(?, 910, ?, ?, 'Speculative fiction', '[\"science fiction\"]', ?, 0.85, ?)",
                (cid, title, author, status, normalize_key(title, author)),
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted', quality_score=0.95, "
                "metadata_confidence=1.0 WHERE candidate_id=?",
                (cid,),
            )

    calibre_backlog_csv = (
        "Title,Authors,Author Sort,ISBN,Rating,Tags,#read,UUID\n"
        '"Untagged Calibre Ebook","Ursula K. Le Guin","Le Guin, Ursula K.",9780441478125,0,"",,u-1\n'
        '"Genre Tagged Backlog","Dan Simmons","Simmons, Dan",9780553283686,0,"Science Fiction, Hugo",,u-2\n'
        '"False Read Flag Rated Ebook","Ted Chiang","Chiang, Ted",9781101972120,10,"Favorites",False,u-3\n'
        '"Abandoned Rated Ebook","Jeff VanderMeer","VanderMeer, Jeff",,6,"did-not-finish",,u-4\n'
    ).encode("utf-8")
    assert import_csv(calibre_backlog_csv) == {"imported": 0, "source": "calibre_csv"}

    librarything_backlog_tsv = (
        "Book ID\tTitle\tPrimary Author\tISBNs\tRating\tCollections\tDate Read\n"
        "1\tBlank LibraryThing Catalog Book\tButler, Octavia E.\t[9780807083697]\t\tYour library\t\n"
        "2\tEmpty Collection Entry\tClarke, Susanna\t\t0\t\t\n"
        "3\tAbandoned Rated Entry\tMiéville, China\t\t4\tYour library, Abandoned\t\n"
    ).encode("utf-8")
    assert import_csv(librarything_backlog_tsv) == {"imported": 0, "source": "librarything_tsv"}

    for blank_payload, expected_source in (
        (
            b"Title,Author,My Rating,Date Read,Exclusive Shelf\nBlank GR Shelf,Writer A,0,,\n",
            "goodreads_csv",
        ),
        (
            b"Title,Authors,ISBN/UID,Read Status,Last Date Read,Star Rating\nBlank SG Status,Writer B,,,,\n",
            "storygraph_csv",
        ),
        (
            b"remote_id,title,author_text,shelf_name,rating,finish_dates\nhttps://bw.example/9,Blank BW Shelf,Writer C,,,\n",
            "bookwyrm_csv",
        ),
        (
            b"Work ID,Title,Authors,Bookshelf,My Ratings,RatingsDate\nOL77W,Blank OL Shelf,Writer D,,0,\n",
            "openlibrary_csv",
        ),
        (
            b"title,author,olid,status,rating,finish_date\nBlank OR Status,Writer E,OL88W,,,\n",
            "openreads_csv",
        ),
    ):
        assert import_csv(blank_payload) == {"imported": 0, "source": expected_source}

    assert row("SELECT COUNT(*) count FROM reads")["count"] == 0
    assert row("SELECT COUNT(*) count FROM goodreads_shelf_items")["count"] == 2
    with connect() as con:
        abandoned_shelves = {
            (r["shelf"], r["source"], r["title"])
            for r in con.execute(
                "SELECT shelf, source, title FROM goodreads_shelf_items"
            ).fetchall()
        }
    assert abandoned_shelves == {
        ("did-not-finish", "calibre_csv", "Abandoned Rated Ebook"),
        ("did-not-finish", "librarything_tsv", "Abandoned Rated Entry"),
    }
    assert row("SELECT status FROM candidates WHERE id=701")["status"] == "saved"
    assert row("SELECT status FROM candidates WHERE id=702")["status"] == "recommended"
    assert row("SELECT status FROM candidates WHERE id=703")["status"] == "recommended"

    # Requirement 4: legacy Goodreads CSV without a shelf column still imports unrated/undated rows.
    legacy_goodreads_no_shelf = (
        "Title,Author,My Rating,Date Read\n"
        "Legacy Read Only Export,Frank Herbert,0,\n"
    ).encode("utf-8")
    assert import_csv(legacy_goodreads_no_shelf) == {"imported": 1, "source": "goodreads_csv"}
    with connect() as con:
        imported_titles = [r["title"] for r in con.execute("SELECT title FROM reads").fetchall()]
    assert imported_titles == ["Legacy Read Only Export"]


@pytest.mark.parametrize(
    ("expected_source", "payload"),
    [
        (
            "goodreads_csv",
            (
                "Title,Author,My Rating,Date Read,Exclusive Shelf\n"
                "Rated Favorites Book,Author One,5,,Favorites\n"
                "Dated Favorites Book,Author Two,0,2025/06/15,Favorites\n"
                "Unrated Undated Favorites,Author Three,0,,Favorites\n"
                "Rated Abandoned Book,Author Four,4,2025/06/10,did-not-finish\n"
            ).encode("utf-8"),
        ),
        (
            "storygraph_csv",
            (
                "Title,Authors,ISBN/UID,Read Status,Last Date Read,Star Rating\n"
                "Rated Favorites Book,Author One,,Favorites,,4.5\n"
                "Dated Favorites Book,Author Two,,Favorites,2025/06/15,\n"
                "Unrated Undated Favorites,Author Three,,Favorites,,\n"
                "Rated Abandoned Book,Author Four,,did-not-finish,2025/06/10,3.5\n"
            ).encode("utf-8"),
        ),
        (
            "bookwyrm_csv",
            (
                "remote_id,title,author_text,shelf_name,rating,finish_dates\n"
                "https://bw.example/1,Rated Favorites Book,Author One,Favorites,4.5,\n"
                "https://bw.example/2,Dated Favorites Book,Author Two,Favorites,,2025-06-15\n"
                "https://bw.example/3,Unrated Undated Favorites,Author Three,Favorites,,\n"
                "https://bw.example/4,Rated Abandoned Book,Author Four,Stopped Reading,4.0,2025-06-10\n"
            ).encode("utf-8"),
        ),
        (
            "calibre_csv",
            (
                "Title,Authors,Rating,Tags,#date_read,UUID\n"
                "Rated Favorites Book,Author One,9,Favorites,,u1\n"
                "Dated Favorites Book,Author Two,0,Favorites,2025-06-15,u2\n"
                "Unrated Undated Favorites,Author Three,0,Favorites,,u3\n"
                "Rated Abandoned Book,Author Four,8,abandoned,2025-06-10,u4\n"
            ).encode("utf-8"),
        ),
        (
            "openlibrary_csv",
            (
                "Work ID,Title,Authors,Bookshelf,My Ratings,Date Read\n"
                "OL101W,Rated Favorites Book,Author One,Favorites,5,\n"
                "OL102W,Dated Favorites Book,Author Two,Favorites,0,2025-06-15\n"
                "OL103W,Unrated Undated Favorites,Author Three,Favorites,0,\n"
                "OL104W,Rated Abandoned Book,Author Four,Abandoned,4,2025-06-10\n"
            ).encode("utf-8"),
        ),
        (
            "openreads_csv",
            (
                "title,author,olid,status,rating,finish_date\n"
                "Rated Favorites Book,Author One,OL201W,Favorites,4.5,\n"
                "Rated Abandoned Book,Author Four,OL204W,unfinished,4.0,2025-06-10\n"
                "Dated Favorites Book,Author Two,OL202W,Favorites,,2025-06-15\n"
                "Unrated Undated Favorites,Author Three,OL203W,Favorites,,\n"
            ).encode("utf-8"),
        ),
        (
            "librarything_tsv",
            (
                "Book ID\tTitle\tPrimary Author\tRating\tCollections\tDate Read\n"
                "1\tRated Favorites Book\tOne, Author\t4.5\tFavorites\t\n"
                "2\tDated Favorites Book\tTwo, Author\t\tFavorites\t2025-06-15\n"
                "3\tUnrated Undated Favorites\tThree, Author\t\tFavorites\t\n"
                "4\tRated Abandoned Book\tFour, Author\t4\tFavorites, Abandoned\t2025-06-10\n"
            ).encode("utf-8"),
        ),
    ],
)
def test_rated_or_dated_custom_shelves_import_across_all_seven_trackers(
    tmp_path: Path, monkeypatch, expected_source: str, payload: bytes
) -> None:
    from afterword_engine.database import connect
    from afterword_engine.ingestion import import_csv

    db_path = tmp_path / f"{expected_source}_favorites.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)

    assert import_csv(payload) == {"imported": 2, "source": expected_source}
    with connect() as con:
        imported = {
            r["title"]: (r["author"], r["rating"], r["read_at"], r["source"])
            for r in con.execute(
                "SELECT title, author, rating, read_at, source FROM reads"
            ).fetchall()
        }
    assert set(imported) == {"Rated Favorites Book", "Dated Favorites Book"}
    assert imported["Rated Favorites Book"][0] == "Author One"
    assert imported["Rated Favorites Book"][1] and imported["Rated Favorites Book"][1] >= 4.5
    expected_date = (
        "2025/06/15"
        if expected_source in {"goodreads_csv", "storygraph_csv"}
        else "2025-06-15"
    )
    assert imported["Dated Favorites Book"] == (
        "Author Two",
        None,
        expected_date,
        expected_source,
    )


def test_isbnless_work_id_imports_populate_reads_and_shelves_hide_variants_and_survive_reconcile(
    tmp_path: Path, monkeypatch
) -> None:
    from afterword_engine.database import connect, row, transaction
    from afterword_engine.ingestion import import_csv
    from afterword_engine.main import tracked_recommendations
    from afterword_engine.scoring import score_all

    db_path = tmp_path / "isbnless_work_ids.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)

    with transaction() as con:
        con.execute(
            "INSERT INTO sources(id, name, url, kind, enabled) "
            "VALUES(920, 'Curated Feed', 'https://example.test/feed', 'rss', 1)"
        )
        for cid, title, author, work_id in (
            # Variant-title edition of read Open Library work OL45804W
            (801, "La Mano Izquierda de la Oscuridad", "Ursula K. Le Guin", "/works/OL45804W"),
            # Variant-title edition of currently-reading BookWyrm work OL20856847W
            (802, "Piranesi (Collector Edition)", "Susanna Clarke", "/works/OL20856847W"),
            # Variant-title edition of to-read OpenReads work OL16805660W
            (803, "Estación Once", "Emily St. John Mandel", "/works/OL16805660W"),
            # Variant-title edition of Calibre read work OL55555W
            (804, "Northern Lights", "Philip Pullman", "/works/OL55555W"),
        ):
            con.execute(
                "INSERT INTO candidates(id, source_id, title, author, description, genres, status, score, normalized_key) "
                "VALUES(?, 920, ?, ?, 'Literary speculative fiction', '[\"science fiction\"]', 'new', 0.0, ?)",
                (cid, title, author, normalize_key(title, author)),
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted', quality_score=0.95, "
                "metadata_confidence=1.0, provider='openlibrary', provider_id=?, work_id=? "
                "WHERE candidate_id=?",
                (work_id, work_id, cid),
            )

    # 1. Open Library CSV: Work ID OL45804W stored, Edition ID OL7353617M ignored on edition-only row.
    openlibrary_csv = (
        "Work ID,Title,Authors,Edition ID,ISBN,Bookshelf,My Ratings,RatingsDate\n"
        "OL45804W,The Left Hand of Darkness,Ursula K. Le Guin,OL7353617M,,Already Read,5,2025-01-15\n"
        "OL7353617M,Edition Key Only Book,Another Author,OL7353617M,,Already Read,4,2025-01-16\n"
    ).encode("utf-8")
    assert import_csv(openlibrary_csv) == {"imported": 2, "source": "openlibrary_csv"}
    assert row(
        "SELECT isbn, openlibrary_work_id FROM reads WHERE title='The Left Hand of Darkness'"
    ) == {"isbn": None, "openlibrary_work_id": "/works/OL45804W"}
    assert row(
        "SELECT openlibrary_work_id FROM reads WHERE title='Edition Key Only Book'"
    ) == {"openlibrary_work_id": ""}
    # Variant candidate 801 is hidden immediately via reconcile_hidden_candidates!
    assert row("SELECT status FROM candidates WHERE id=801")["status"] == "hidden"
    assert row("SELECT quality_status, flags_json FROM candidate_quality WHERE candidate_id=801") == {
        "quality_status": "accepted",
        "flags_json": '["read_overlap"]',
    }

    # 2. BookWyrm CSV: URL work key extracted, untrusted host and /books/OL...M ignored.
    bookwyrm_csv = (
        "remote_id,title,author_text,openlibrary_key,shelf_name,rating,finish_dates\n"
        "https://bw.example/1,Piranesi,Susanna Clarke,https://openlibrary.org/works/OL20856847W,Currently Reading,,\n"
        "https://bw.example/2,Untrusted Host Shelf,Evil Author,https://evil.example/works/OL9999W,To Read,,\n"
        "https://bw.example/3,Edition URL Shelf,Edition Author,https://openlibrary.org/books/OL8888M,To Read,,\n"
    ).encode("utf-8")
    assert import_csv(bookwyrm_csv) == {"imported": 0, "source": "bookwyrm_csv"}
    with connect() as con:
        bw_shelves = {
            r["title"]: (r["shelf"], r["openlibrary_work_id"])
            for r in con.execute(
                "SELECT title, shelf, openlibrary_work_id FROM goodreads_shelf_items WHERE source='bookwyrm_csv'"
            ).fetchall()
        }
    assert bw_shelves == {
        "Piranesi": ("currently-reading", "/works/OL20856847W"),
        "Untrusted Host Shelf": ("to-read", None),
        "Edition URL Shelf": ("to-read", None),
    }

    # 3. OpenReads CSV: /works/OL16805660W persisted on to-read shelf.
    openreads_csv = (
        "title,author,isbn,olid,status,rating,finish_date\n"
        "Station Eleven,Emily St. John Mandel,,OL16805660W,for_later,,\n"
    ).encode("utf-8")
    assert import_csv(openreads_csv) == {"imported": 0, "source": "openreads_csv"}
    assert row(
        "SELECT shelf, openlibrary_work_id FROM goodreads_shelf_items WHERE source='openreads_csv'"
    ) == {"shelf": "to-read", "openlibrary_work_id": "/works/OL16805660W"}

    # 4. Calibre CSV: identifiers openlibrary:OL55555W extracted & merged across duplicate rows;
    # re-import adding an ISBN preserves openlibrary_work_id despite the SQLite clear trigger!
    calibre_initial = (
        "Title,Authors,ISBN,Identifiers,Rating,Tags,#date_read,UUID\n"
        '"The Golden Compass","Philip Pullman",,"goodreads:111,openlibrary:OL55555W",9,"read",2025-02-01,u1\n'
        '"The Golden Compass","Philip Pullman",,"mobi-asin:B001",10,"read",2025-03-01,u2\n'
    ).encode("utf-8")
    assert import_csv(calibre_initial) == {"imported": 1, "source": "calibre_csv"}
    assert row(
        "SELECT rating, read_at, isbn, openlibrary_work_id FROM reads WHERE title='The Golden Compass'"
    ) == {
        "rating": 5.0,
        "read_at": "2025-03-01",
        "isbn": None,
        "openlibrary_work_id": "/works/OL55555W",
    }
    assert row("SELECT status FROM candidates WHERE id=804")["status"] == "hidden"

    calibre_with_isbn = (
        "Title,Authors,ISBN,Identifiers,Rating,Tags,#date_read,UUID\n"
        '"The Golden Compass","Philip Pullman",9780440418320,"openlibrary:OL55555W",10,"read",2025-03-01,u2\n'
    ).encode("utf-8")
    assert import_csv(calibre_with_isbn) == {"imported": 1, "source": "calibre_csv"}
    assert row(
        "SELECT isbn, openlibrary_work_id FROM reads WHERE title='The Golden Compass'"
    ) == {
        "isbn": "9780440418320",
        "openlibrary_work_id": "/works/OL55555W",
    }

    # 5. Scoring hides variant currently-reading candidate 802 and boosts variant to-read candidate 803!
    import json

    asyncio.run(score_all("local", "hashing-768"))
    assert row("SELECT status FROM candidates WHERE id=802")["status"] == "hidden"
    assert row("SELECT status FROM candidates WHERE id=803")["status"] == "recommended"
    recs, _ = tracked_recommendations(status="recommended", limit=20, offset=0)
    rec_ids = {item["id"] for item in recs}
    assert 801 not in rec_ids
    assert 802 not in rec_ids
    assert 804 not in rec_ids
    assert 803 in rec_ids
    expl_803 = json.loads(row("SELECT explanation FROM candidates WHERE id=803")["explanation"])
    assert expl_803[0] == "On your OpenReads to-read shelf"


def test_dnf_reimport_keeps_suppressed_candidates_hidden_clears_demo_reads_and_handles_stopped_date_and_skip_tokens(
    tmp_path: Path, monkeypatch
) -> None:
    from afterword_engine.database import connect, normalize_key, row, transaction
    from afterword_engine.ingestion import import_csv
    from afterword_engine.scoring import score_all

    db_path = tmp_path / "dnf_transitions_and_demo.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=True)

    assert row("SELECT COUNT(*) AS count FROM reads WHERE source='demo'")["count"] > 0

    # 1. Onboarding upload with ONLY did-not-finish rows clears seeded demo reads.
    dnf_only_sg = (
        "Title,Authors,Read Status,Star Rating,Last Date Read\n"
        "Quit Onboarding Book,Onboarding Writer,did-not-finish,1.0,2026/01/15\n"
    ).encode("utf-8")
    assert import_csv(dnf_only_sg, include_shelves=True) == {
        "imported": 0,
        "source": "storygraph_csv",
        "shelves": {"to-read": 0, "currently-reading": 0, "did-not-finish": 1},
    }
    assert row("SELECT COUNT(*) AS count FROM reads WHERE source='demo'")["count"] == 0
    assert row("SELECT COUNT(*) AS count FROM reads")["count"] == 0

    # 2. Candidate suppressed on currently-reading stays hidden when re-imported as did-not-finish,
    #    and recovers when removed from all suppressed shelves.
    with transaction() as con:
        con.execute(
            "INSERT OR IGNORE INTO sources(id, name, url, kind, enabled) "
            "VALUES(88, 'DNF Test Feed', 'https://example.test/dnf-feed', 'rss', 1)"
        )
        for cid, title, author in (
            (8801, "Transition Quit Candidate", "Writer Quit"),
            (8802, "Baseline Eligible Novel", "Writer Keep"),
        ):
            con.execute(
                "INSERT INTO candidates(id, source_id, title, author, description, status, normalized_key) "
                "VALUES(?, 88, ?, ?, 'A thoughtful speculative novel.', 'new', ?)",
                (cid, title, author, normalize_key(title, author)),
            )
            con.execute(
                "INSERT OR REPLACE INTO candidate_quality(candidate_id, quality_status, quality_score, audit_version) "
                "VALUES(?, 'accepted', 0.9, 1)",
                (cid,),
            )

    active_sg = (
        "Title,Authors,Read Status,Star Rating,Last Date Read\n"
        "Transition Quit Candidate,Writer Quit,currently-reading,,\n"
    ).encode("utf-8")
    assert import_csv(active_sg, include_shelves=True) == {
        "imported": 0,
        "source": "storygraph_csv",
        "shelves": {"to-read": 0, "currently-reading": 1, "did-not-finish": 0},
    }
    asyncio.run(score_all("local", "hashing-768"))
    assert row("SELECT status FROM candidates WHERE id=8801")["status"] == "hidden"

    transition_to_dnf_sg = (
        "Title,Authors,Read Status,Star Rating,Last Date Read\n"
        "Transition Quit Candidate,Writer Quit,did-not-finish,1.5,2026/02/20\n"
        "Paused StoryGraph Book,Writer Paused,paused,,\n"
    ).encode("utf-8")
    assert import_csv(transition_to_dnf_sg, include_shelves=True) == {
        "imported": 0,
        "source": "storygraph_csv",
        "shelves": {"to-read": 0, "currently-reading": 0, "did-not-finish": 1},
    }
    assert row("SELECT status FROM candidates WHERE id=8801")["status"] == "hidden"
    asyncio.run(score_all("local", "hashing-768"))
    assert row("SELECT status FROM candidates WHERE id=8801")["status"] == "hidden"

    clear_sg = (
        "Title,Authors,Read Status,Star Rating,Last Date Read\n"
    ).encode("utf-8")
    assert import_csv(clear_sg, include_shelves=True) == {
        "imported": 0,
        "source": "storygraph_csv",
        "shelves": {"to-read": 0, "currently-reading": 0, "did-not-finish": 0},
    }
    assert row("SELECT status FROM candidates WHERE id=8801")["status"] == "new"
    asyncio.run(score_all("local", "hashing-768"))
    assert row("SELECT status FROM candidates WHERE id=8801")["status"] == "recommended"

    # 3. BookWyrm singular `stopped_date` and `stopped date` headers persist blank-shelf rows
    #    as did-not-finish outside `reads`, and empty stopped_date exports clear them.
    bw_singular_stopped = (
        "remote_id,title,author_text,shelf_name,stopped_date\n"
        "https://bw.example/10,Singular Stopped Book,Writer Ten,,2026-02-11\n"
    ).encode("utf-8")
    assert import_csv(bw_singular_stopped, include_shelves=True) == {
        "imported": 0,
        "source": "bookwyrm_csv",
        "shelves": {"to-read": 0, "currently-reading": 0, "did-not-finish": 1},
    }
    bw_spaced_stopped = (
        "title,author,stopped date,finish_date\n"
        "Spaced Stopped Book,Writer Eleven,2026-02-12,\n"
        "Stopped Then Finished,Writer Twelve,2026-01-05,2026-02-15\n"
    ).encode("utf-8")
    assert import_csv(bw_spaced_stopped, include_shelves=True) == {
        "imported": 1,
        "source": "bookwyrm_csv",
        "shelves": {"to-read": 0, "currently-reading": 0, "did-not-finish": 1},
    }
    with connect() as con:
        bw_shelves = [
            tuple(r)
            for r in con.execute(
                "SELECT shelf, title, author FROM goodreads_shelf_items WHERE source='bookwyrm_csv'"
            ).fetchall()
        ]
        bw_reads = [
            tuple(r)
            for r in con.execute(
                "SELECT title, author FROM reads WHERE source='bookwyrm_csv'"
            ).fetchall()
        ]
    assert bw_shelves == [("did-not-finish", "Spaced Stopped Book", "Writer Eleven")]
    assert bw_reads == [("Stopped Then Finished", "Writer Twelve")]

    empty_bw_stopped = b"title,author,stopped_date\n"
    assert import_csv(empty_bw_stopped, include_shelves=True) == {
        "imported": 0,
        "source": "bookwyrm_csv",
        "shelves": {"to-read": 0, "currently-reading": 0, "did-not-finish": 0},
    }
    assert row("SELECT COUNT(*) AS count FROM goodreads_shelf_items WHERE source='bookwyrm_csv'")["count"] == 0

    # 4. OpenReads numeric status `3` maps to did-not-finish while unread/not-read/paused/unrated-wishlist map to skip.
    openreads_numeric = (
        "title,author,olid,status,rating\n"
        "OpenReads Numeric DNF,Writer OR,OL300W,3,1.5\n"
        "OpenReads Paused,Writer Paused,OL301W,paused,3.0\n"
        "OpenReads Unread,Writer Unread,OL302W,unread,\n"
    ).encode("utf-8")
    assert import_csv(openreads_numeric, include_shelves=True) == {
        "imported": 0,
        "source": "openreads_csv",
        "shelves": {"to-read": 0, "currently-reading": 0, "did-not-finish": 1},
    }
    with connect() as con:
        or_shelves = [
            tuple(r)
            for r in con.execute(
                "SELECT shelf, title FROM goodreads_shelf_items WHERE source='openreads_csv'"
            ).fetchall()
        ]
    assert or_shelves == [("did-not-finish", "OpenReads Numeric DNF")]

    gr_skip_edges = (
        "Title,Author,My Rating,Date Read,Exclusive Shelf\n"
        "GR Unread Shelf,Writer U,3,,unread\n"
        "GR Not Read Shelf,Writer NR,0,,not-read\n"
        "GR Paused Shelf,Writer P,4,,paused\n"
        "GR Unrated Wishlist,Writer W,0,,wishlist\n"
        "GR Quit Shelf,Writer Q,2,,did-not-finish\n"
    ).encode("utf-8")
    assert import_csv(gr_skip_edges, include_shelves=True) == {
        "imported": 0,
        "source": "goodreads_csv",
        "shelves": {"to-read": 0, "currently-reading": 0, "did-not-finish": 1},
    }
    with connect() as con:
        gr_shelves = [
            tuple(r)
            for r in con.execute(
                "SELECT shelf, title FROM goodreads_shelf_items WHERE source='goodreads_csv'"
            ).fetchall()
        ]
        gr_reads_count = con.execute(
            "SELECT COUNT(*) FROM reads WHERE source='goodreads_csv'"
        ).fetchone()[0]
    assert gr_shelves == [("did-not-finish", "GR Quit Shelf")]
    assert gr_reads_count == 0


def test_zero_shelf_reimport_with_completed_reads_clears_stale_shelves_across_all_tracker_formats(
    tmp_path: Path, monkeypatch
) -> None:
    import json
    from afterword_engine.database import connect, transaction
    from afterword_engine.ingestion import SHELF_CAPABLE_HEADERS_BY_SOURCE, import_csv

    db_path = tmp_path / "zero_shelf_reimport_all_formats.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)

    # Seed a Goodreads RSS shelf row that must never be cleared by any CSV/TSV re-import.
    with transaction() as con:
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf, title, author, source) "
            "VALUES('to-read', 'RSS Anchor Book', 'RSS Author', 'goodreads_rss')"
        )

    tracker_cases: list[tuple[str, bytes, bytes]] = [
        (
            "goodreads_csv",
            (
                "Title,Author,My Rating,Date Read,Exclusive Shelf\n"
                "GR Shelf Book,GR Author,0,,to-read\n"
                "GR Reading Book,GR Author Two,0,,currently-reading\n"
            ).encode("utf-8"),
            (
                "Title,Author,My Rating,Date Read,Exclusive Shelf\n"
                "GR Finished Book,GR Finisher,5,2026/02/14,read\n"
            ).encode("utf-8"),
        ),
        (
            "storygraph_csv",
            (
                "Title,Authors,Read Status,Star Rating,Last Date Read\n"
                "SG Shelf Book,SG Author,to-read,,\n"
                "SG DNF Book,SG Author Two,did-not-finish,2.0,2026/01/10\n"
            ).encode("utf-8"),
            (
                "Title,Authors,Read Status,Star Rating,Last Date Read\n"
                "SG Finished Book,SG Finisher,read,4.5,2026/02/14\n"
            ).encode("utf-8"),
        ),
        (
            "bookwyrm_csv",
            (
                "remote_id,title,author_text,shelf_name,finish_date\n"
                "https://bw.example/1,BW Shelf Book,BW Author,to-read,\n"
            ).encode("utf-8"),
            (
                "remote_id,title,author_text,shelf_name,finish_date\n"
                "https://bw.example/2,BW Finished Book,BW Finisher,read,2026-02-14\n"
            ).encode("utf-8"),
        ),
        (
            "openlibrary_csv",
            (
                "Work ID,Title,Authors,Bookshelf,My Ratings,Date Read\n"
                "OL1001W,OL Shelf Book,OL Author,Want to Read,,\n"
            ).encode("utf-8"),
            (
                "Work ID,Title,Authors,Bookshelf,My Ratings,Date Read\n"
                "OL1002W,OL Finished Book,OL Finisher,Already Read,5,2026-02-14\n"
            ).encode("utf-8"),
        ),
        (
            "openreads_csv",
            (
                "title,author,olid,status,rating,finish_date\n"
                "OR Shelf Book,OR Author,OL2001W,2,,\n"
            ).encode("utf-8"),
            (
                "title,author,olid,status,rating,finish_date\n"
                "OR Finished Book,OR Finisher,OL2002W,0,4.5,2026-02-14\n"
            ).encode("utf-8"),
        ),
        (
            "calibre_csv",
            (
                "title,authors,author_sort,#status,rating\n"
                "Calibre Shelf Book,Calibre Author,Author Calibre,to-read,\n"
            ).encode("utf-8"),
            (
                "title,authors,author_sort,#status,rating\n"
                "Calibre Finished Book,Calibre Finisher,Finisher Calibre,read,5\n"
            ).encode("utf-8"),
        ),
        (
            "librarything_tsv",
            (
                "Book ID\tTitle\tPrimary Author\tCollections\tRating\tDate Read\n"
                "LT1\tLT Shelf Book\tLT Author\tTo Read\t\t\n"
            ).encode("utf-8"),
            (
                "Book ID\tTitle\tPrimary Author\tCollections\tRating\tDate Read\n"
                "LT2\tLT Finished Book\tLT Finisher\tYour library\t4.5\t2026-02-14\n"
            ).encode("utf-8"),
        ),
        (
            "hardcover_csv",
            (
                "Title,Author,Status,Rating,Date Finished,Slug\n"
                "HC Shelf Book,HC Author,Want to Read,,,hc-shelf-book\n"
            ).encode("utf-8"),
            (
                "Title,Author,Status,Rating,Date Finished,Slug\n"
                "HC Finished Book,HC Finisher,Read,5,2026-02-14,hc-finished-book\n"
            ).encode("utf-8"),
        ),
        (
            "fable_csv",
            (
                "title,author,bookshelves,rating,date_finished,review\n"
                "Fable Shelf Book,Fable Author,want to read,,,\n"
            ).encode("utf-8"),
            (
                "title,author,bookshelves,rating,date_finished,review\n"
                "Fable Finished Book,Fable Finisher,finished,5,2026-02-14,Great\n"
            ).encode("utf-8"),
        ),
        (
            "custom_csv",
            (
                "Title,Author,Rating,Status,Date Read,ISBN\n"
                "Custom Shelf Book,Custom Author,,to-read,,\n"
            ).encode("utf-8"),
            (
                "Title,Author,Rating,Status,Date Read,ISBN\n"
                "Custom Finished Book,Custom Finisher,5,read,2026-02-14,\n"
            ).encode("utf-8"),
        ),
        (
            "calibre_db",
            (
                lambda path: (
                    lambda con: (
                        con.executescript(
                            "CREATE TABLE books(id INTEGER PRIMARY KEY,title TEXT);"
                            "CREATE TABLE authors(id INTEGER PRIMARY KEY,name TEXT);"
                            "CREATE TABLE books_authors_link(id INTEGER PRIMARY KEY,book INTEGER,author INTEGER);"
                            "CREATE TABLE tags(id INTEGER PRIMARY KEY,name TEXT);"
                            "CREATE TABLE books_tags_link(id INTEGER PRIMARY KEY,book INTEGER,tag INTEGER);"
                            "INSERT INTO books VALUES(1,'Calibre DB Shelf Book');"
                            "INSERT INTO authors VALUES(1,'Calibre DB Author');"
                            "INSERT INTO books_authors_link VALUES(1,1,1);"
                            "INSERT INTO tags VALUES(1,'to-read');"
                            "INSERT INTO books_tags_link VALUES(1,1,1);"
                        ),
                        con.commit(),
                        con.close(),
                        path.read_bytes(),
                    )[-1]
                )(sqlite3.connect(path))
            )(tmp_path / "calibre_shelf_init.db"),
            (
                lambda path: (
                    lambda con: (
                        con.executescript(
                            "CREATE TABLE books(id INTEGER PRIMARY KEY,title TEXT);"
                            "CREATE TABLE authors(id INTEGER PRIMARY KEY,name TEXT);"
                            "CREATE TABLE books_authors_link(id INTEGER PRIMARY KEY,book INTEGER,author INTEGER);"
                            "CREATE TABLE ratings(id INTEGER PRIMARY KEY,rating INTEGER);"
                            "CREATE TABLE books_ratings_link(id INTEGER PRIMARY KEY,book INTEGER,rating INTEGER);"
                            "INSERT INTO books VALUES(1,'Calibre DB Finished Book');"
                            "INSERT INTO authors VALUES(1,'Calibre DB Finisher');"
                            "INSERT INTO books_authors_link VALUES(1,1,1);"
                            "INSERT INTO ratings VALUES(1,10);"
                            "INSERT INTO books_ratings_link VALUES(1,1,1);"
                        ),
                        con.commit(),
                        con.close(),
                        path.read_bytes(),
                    )[-1]
                )(sqlite3.connect(path))
            )(tmp_path / "calibre_shelf_reimport.db"),
        ),
        (
            "epub_metadata",
            json.dumps(
                {
                    "format": "bookward_epub_metadata_v1",
                    "items": [
                        {
                            "filename": "shelf.epub",
                            "title": "EPUB Shelf Book",
                            "author": "EPUB Author",
                            "status": "to-read",
                            "tags": ["to-read"],
                        }
                    ],
                    "skipped": [],
                }
            ).encode("utf-8"),
            json.dumps(
                {
                    "format": "bookward_epub_metadata_v1",
                    "items": [
                        {
                            "filename": "done.epub",
                            "title": "EPUB Finished Book",
                            "author": "EPUB Finisher",
                            "rating": 5,
                            "read_at": "2026-02-14",
                            "status": "read",
                            "tags": [],
                        }
                    ],
                    "skipped": [],
                }
            ).encode("utf-8"),
        ),
        (
            "libby_timeline",
            (
                "cover,title,author,publisher,isbn,timestamp,activity,details,library\n"
                ",Libby Hold Book,Libby Author,Pub,9780441478125,2026-02-01 10:00:00,Placed on hold,ebook,Seattle Public Library\n"
            ).encode("utf-8"),
            (
                "cover,title,author,publisher,isbn,timestamp,activity,details,library\n"
                ",Libby Returned Book,Libby Returner,Pub,9780143127741,2026-02-10 10:00:00,Borrowed,ebook,Seattle Public Library\n"
                ",Libby Returned Book,Libby Returner,Pub,9780143127741,2026-02-14 10:00:00,Returned,ebook,Seattle Public Library\n"
            ).encode("utf-8"),
        ),
    ]

    assert {source for source, _, _ in tracker_cases} == set(SHELF_CAPABLE_HEADERS_BY_SOURCE)

    # First import shelves for every tracker so cross-source isolation is exercised simultaneously.
    for expected_source, initial_payload, _ in tracker_cases:
        initial_result = import_csv(initial_payload, include_shelves=True)
        assert initial_result["source"] == expected_source
        assert sum(initial_result["shelves"].values()) >= 1

    # Re-import each tracker with completed read(s) and 0 shelf rows; verify only that source clears.
    remaining_sources = {source for source, _, _ in tracker_cases}
    for expected_source, _, reimport_payload in tracker_cases:
        reimport_result = import_csv(reimport_payload, include_shelves=True)
        assert reimport_result == {
            # A Libby return closes a loan but is not a finished read.
            "imported": 0 if expected_source == "libby_timeline" else 1,
            "source": expected_source,
            "shelves": {"to-read": 0, "currently-reading": 0, "did-not-finish": 0},
        }
        remaining_sources.remove(expected_source)
        with connect() as con:
            rows_by_source = {
                str(r["source"]): int(r["total"])
                for r in con.execute(
                    "SELECT source, COUNT(*) AS total FROM goodreads_shelf_items GROUP BY source"
                ).fetchall()
            }
        assert rows_by_source.get(expected_source, 0) == 0
        assert rows_by_source.get("goodreads_rss") == 1
        for untouched_source in remaining_sources:
            assert rows_by_source.get(untouched_source, 0) >= 1

    # Verify /api/import/csv response matches the cleared DB state on 0-shelf re-import with reads.
    api_initial = (
        "Title,Authors,Read Status,Star Rating,Last Date Read\n"
        "API Stale Book,API Author,currently-reading,,\n"
    ).encode("utf-8")
    api_reimport = (
        "Title,Authors,Read Status,Star Rating,Last Date Read\n"
        "API Completed Book,API Finisher,read,5,2026/02/15\n"
    ).encode("utf-8")
    with TestClient(app, headers=authenticated_headers()) as client:
        res_initial = client.post(
            "/api/import/csv",
            files={"file": ("storygraph.csv", api_initial, "text/csv")},
        )
        assert res_initial.status_code == 200
        assert res_initial.json()["shelf_items"] == 1

        res_reimport = client.post(
            "/api/import/csv",
            files={"file": ("storygraph.csv", api_reimport, "text/csv")},
        )
        assert res_reimport.status_code == 200
        body = res_reimport.json()
        assert body["imported"] == 1
        assert body["source"] == "storygraph_csv"
        assert body["shelves"] == {"to-read": 0, "currently-reading": 0, "did-not-finish": 0}
        assert body["shelf_items"] == 0
    with connect() as con:
        assert (
            con.execute(
                "SELECT COUNT(*) FROM goodreads_shelf_items WHERE source='storygraph_csv'"
            ).fetchone()[0]
            == 0
        )


def test_zero_shelf_reimport_with_completed_reads_unhides_removed_candidates_and_respects_guards(
    tmp_path: Path, monkeypatch
) -> None:
    from afterword_engine.database import connect, transaction
    from afterword_engine.ingestion import import_csv

    db_path = tmp_path / "zero_shelf_reimport_unhide.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)

    candidates = [
        (101, "Removed Reading Book", "Author One"),
        (102, "Removed DNF Book", "Author Two"),
        (103, "Cross Tracker Book", "Author Three"),
        (104, "Rejected DNF Book", "Author Four"),
        (105, "Maybe Later Book", "Author Five"),
        (106, "Promoted Read Book", "Author Six"),
    ]
    with transaction() as con:
        con.execute(
            "INSERT INTO sources(id, name, url, kind, enabled) "
            "VALUES(999, 'Curated Feed', 'https://example.com/feed', 'rss', 1)"
        )
        for cid, title, author in candidates:
            con.execute(
                "INSERT INTO candidates(id, source_id, title, author, normalized_key, status) "
                "VALUES(?, 999, ?, ?, ?, 'new')",
                (cid, title, author, normalize_key(title, author)),
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted', metadata_confidence=1.0 "
                "WHERE candidate_id=?",
                (cid,),
            )
        # Active user feedback guards on candidates 104 and 105.
        con.execute(
            "INSERT INTO feedback(candidate_id, action) VALUES(104, 'reject')"
        )
        con.execute(
            "INSERT INTO feedback(candidate_id, action) VALUES(105, 'maybe_later')"
        )
        con.execute("UPDATE candidates SET status='hidden' WHERE id IN (104, 105)")

    # Keep candidate 103 suppressed on StoryGraph as well.
    sg_initial = (
        "Title,Authors,Read Status,Star Rating,Last Date Read\n"
        "Cross Tracker Book,Author Three,currently-reading,,\n"
    ).encode("utf-8")
    assert import_csv(sg_initial, include_shelves=True)["shelves"]["currently-reading"] == 1

    # Import Goodreads shelves covering all six candidates so they are suppressed.
    gr_initial = (
        "Title,Author,My Rating,Date Read,Exclusive Shelf\n"
        "Removed Reading Book,Author One,0,,currently-reading\n"
        "Removed DNF Book,Author Two,1,,did-not-finish\n"
        "Cross Tracker Book,Author Three,0,,currently-reading\n"
        "Rejected DNF Book,Author Four,1,,did-not-finish\n"
        "Maybe Later Book,Author Five,0,,currently-reading\n"
        "Promoted Read Book,Author Six,0,,currently-reading\n"
    ).encode("utf-8")
    assert import_csv(gr_initial, include_shelves=True) == {
        "imported": 0,
        "source": "goodreads_csv",
        "shelves": {"to-read": 0, "currently-reading": 4, "did-not-finish": 2},
    }
    asyncio.run(score_all())

    with connect() as con:
        statuses_before = {
            int(r["id"]): str(r["status"])
            for r in con.execute("SELECT id, status FROM candidates").fetchall()
        }
    assert statuses_before == {cid: "hidden" for cid, _, _ in candidates}

    # Re-import Goodreads CSV with completed reads (including promoting candidate 106) and 0 shelf rows.
    gr_reimport = (
        "Title,Author,My Rating,Date Read,Exclusive Shelf\n"
        "Promoted Read Book,Author Six,5,2026/02/15,read\n"
        "Unrelated Completed Book,Author Seven,4,2026/02/16,read\n"
    ).encode("utf-8")
    assert import_csv(gr_reimport, include_shelves=True) == {
        "imported": 2,
        "source": "goodreads_csv",
        "shelves": {"to-read": 0, "currently-reading": 0, "did-not-finish": 0},
    }

    with connect() as con:
        statuses_after = {
            int(r["id"]): str(r["status"])
            for r in con.execute("SELECT id, status FROM candidates").fetchall()
        }
        gr_shelf_count = con.execute(
            "SELECT COUNT(*) FROM goodreads_shelf_items WHERE source='goodreads_csv'"
        ).fetchone()[0]
        sg_shelf_count = con.execute(
            "SELECT COUNT(*) FROM goodreads_shelf_items WHERE source='storygraph_csv'"
        ).fetchone()[0]

    assert gr_shelf_count == 0
    assert sg_shelf_count == 1
    assert statuses_after[101] == "new"
    assert statuses_after[102] == "new"
    assert statuses_after[103] == "hidden"  # Still on StoryGraph currently-reading
    assert statuses_after[104] == "hidden"  # Active reject feedback
    assert statuses_after[105] == "hidden"  # Active maybe_later feedback
    assert statuses_after[106] == "hidden"  # Promoted into reads


def test_header_minimal_readonly_and_calibre_custom_non_shelf_columns_preserve_shelves(
    tmp_path: Path, monkeypatch
) -> None:
    from afterword_engine.database import connect
    from afterword_engine.ingestion import import_csv

    db_path = tmp_path / "preserve_readonly_and_calibre_custom.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)

    # 1. Header-minimal read-only Goodreads CSV must preserve existing Goodreads shelves.
    gr_initial = (
        "Title,Author,My Rating,Date Read,Exclusive Shelf\n"
        "GR Preserved Queue,GR Author,0,,to-read\n"
    ).encode("utf-8")
    assert import_csv(gr_initial, include_shelves=True)["shelves"]["to-read"] == 1

    gr_minimal_readonly = (
        "Title,Author,My Rating,Date Read\n"
        "GR Minimal Read,GR Reader,5,2026/02/14\n"
    ).encode("utf-8")
    assert import_csv(gr_minimal_readonly, include_shelves=True) == {
        "imported": 1,
        "source": "goodreads_csv",
        "shelves": {"to-read": 0, "currently-reading": 0, "did-not-finish": 0},
    }
    with connect() as con:
        assert [
            tuple(r)
            for r in con.execute(
                "SELECT title FROM goodreads_shelf_items WHERE source='goodreads_csv'"
            ).fetchall()
        ] == [("GR Preserved Queue",)]

    # 2. Calibre CSV with non-shelf custom '#' columns (#rating, #date_read) must preserve Calibre shelves.
    calibre_initial = (
        "title,authors,author_sort,#status,rating\n"
        "Calibre Preserved Queue,Calibre Author,Author Calibre,to-read,\n"
    ).encode("utf-8")
    assert import_csv(calibre_initial, include_shelves=True)["shelves"]["to-read"] == 1

    calibre_custom_non_shelf = (
        "title,authors,author_sort,#rating,#date_read\n"
        "Calibre Rated Read,Calibre Reader,Reader Calibre,5,2026-02-14\n"
    ).encode("utf-8")
    assert import_csv(calibre_custom_non_shelf, include_shelves=True) == {
        "imported": 1,
        "source": "calibre_csv",
        "shelves": {"to-read": 0, "currently-reading": 0, "did-not-finish": 0},
    }
    with connect() as con:
        assert [
            tuple(r)
            for r in con.execute(
                "SELECT title FROM goodreads_shelf_items WHERE source='calibre_csv'"
            ).fetchall()
        ] == [("Calibre Preserved Queue",)]

    # 3. Calibre CSV with 'Exclusive Shelf' header IS shelf-capable and clears prior Calibre shelves when 0 shelf rows.
    calibre_exclusive_shelf_reads_only = (
        "title,authors,author_sort,Exclusive Shelf,rating\n"
        "Calibre Exclusive Read,Calibre Finisher,Finisher Calibre,read,4\n"
    ).encode("utf-8")
    assert import_csv(calibre_exclusive_shelf_reads_only, include_shelves=True) == {
        "imported": 1,
        "source": "calibre_csv",
        "shelves": {"to-read": 0, "currently-reading": 0, "did-not-finish": 0},
    }
    with connect() as con:
        assert (
            con.execute(
                "SELECT COUNT(*) FROM goodreads_shelf_items WHERE source='calibre_csv'"
            ).fetchone()[0]
            == 0
        )


def test_legacy_schema_zero_shelf_non_goodreads_reimport_preserves_goodreads_shelves(
    tmp_path: Path, monkeypatch
) -> None:
    from afterword_engine.database import connect, transaction
    from afterword_engine.ingestion import import_csv

    db_path = tmp_path / "legacy_schema_preserve_gr.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)

    # Simulate an older schema whose CHECK constraint does not include 'storygraph_csv'.
    with transaction() as con:
        con.execute("DROP TABLE goodreads_shelf_items")
        con.execute(
            """
            CREATE TABLE goodreads_shelf_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                shelf TEXT NOT NULL CHECK (shelf IN ('to-read', 'currently-reading', 'did-not-finish')),
                title TEXT NOT NULL,
                author TEXT NOT NULL,
                additional_authors TEXT DEFAULT '',
                isbn TEXT DEFAULT '',
                openlibrary_work_id TEXT DEFAULT '',
                added_at TEXT,
                source TEXT NOT NULL DEFAULT 'goodreads_csv' CHECK (source IN ('goodreads_rss', 'goodreads_csv', 'legacy')),
                created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(shelf, title, author, source)
            )
            """
        )
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf, title, author, source) "
            "VALUES('to-read', 'Legacy GR Shelf Book', 'Legacy Author', 'goodreads_csv')"
        )

    sg_reads_only = (
        "Title,Authors,Read Status,Star Rating,Last Date Read\n"
        "SG Completed Book,SG Author,read,5,2026/02/15\n"
    ).encode("utf-8")
    assert import_csv(sg_reads_only, include_shelves=True) == {
        "imported": 1,
        "source": "storygraph_csv",
        "shelves": {"to-read": 0, "currently-reading": 0, "did-not-finish": 0},
    }
    with connect() as con:
        assert [
            tuple(r)
            for r in con.execute(
                "SELECT title, source FROM goodreads_shelf_items"
            ).fetchall()
        ] == [("Legacy GR Shelf Book", "goodreads_csv")]

