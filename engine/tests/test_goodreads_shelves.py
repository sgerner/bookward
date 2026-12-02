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
        "Title,Author,My Rating,Date Read,Date Added,Exclusive Shelf,ISBN13\n"
        "Project Hail Mary,Andy Weir,5,2026/03/10,2026/01/10,read,=\"9780593135204\"\n"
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

    # Exact BINARY collation preserves differently cased non-matching shelf rows
    # while deleting both to-read and currently-reading rows for promoted books.
    assert remaining == [
        ("to-read", "Dune", "Frank Herbert"),
        ("to-read", "project hail mary", "Andy Weir"),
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
        'Piranesi,"Susanna Clarke, Coauthor","Ken Liu (Translator), Extra Author (Author)",b4f901a2-7c4d-4f1b-9a2e-1234567890ab,digital,currently-reading,2026/02/01,,,\n'
        'Paused Odyssey,"Walter M. Miller, Jr.","Charles Vess (Illustrator)",9780553273816,paperback,paused,2026/02/05,,,\n'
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
            "SELECT shelf, title, author, additional_authors, isbn "
            "FROM goodreads_shelf_items ORDER BY shelf, title"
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
        ("currently-reading", "Paused Odyssey", "Walter M. Miller, Jr.", "", "9780553273816"),
        ("currently-reading", "Piranesi", "Susanna Clarke", "Coauthor, Extra Author", None),
        ("did-not-finish", "Abandoned Tome", "Some Writer", "", "9780306406157"),
        ("to-read", "Project Hail Mary", "Andy Weir", "", "9780593135204"),
    ]
    assert shortlist_count == 0

    followup_csv = (
        "Title,Authors,ISBN/UID,Read Status,Last Date Read,Star Rating\n"
        "Project Hail Mary,Andy Weir,9780593135204,read,2026/03/01,5.0\n"
    ).encode("utf-8")
    assert import_csv(followup_csv) == {"imported": 1, "source": "storygraph_csv"}

    con = sqlite3.connect(db_path)
    try:
        remaining_shelves = con.execute(
            "SELECT shelf, title, author FROM goodreads_shelf_items ORDER BY shelf, title"
        ).fetchall()
    finally:
        con.close()

    assert remaining_shelves == [
        ("currently-reading", "Paused Odyssey", "Walter M. Miller, Jr."),
        ("currently-reading", "Piranesi", "Susanna Clarke"),
        ("did-not-finish", "Abandoned Tome", "Some Writer"),
    ]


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
        assert rescored[51] == ("rejected", 79.5)
        # #309 rescores deferred candidates; the migration must only preserve the user status.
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

    # 1) HTTP 404 private-shelf disconnect path deletes 'goodreads_rss' on to-read
    #    without deleting pre-v32 'legacy' CSV rows.
    async def private_to_read_fetch(url: str, **kwargs):
        if "shelf=to-read" in url:
            req = httpx.Request("GET", url)
            resp = httpx.Response(404, request=req)
            raise httpx.HTTPStatusError("404 Not Found", request=req, response=resp)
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

    # 2. HTTP 404 on private to-read feed clears 'goodreads_rss' to-read row while keeping CSV.
    async def private_to_read_fetch(url: str, **kwargs):
        if "shelf=to-read" in url:
            req = httpx.Request("GET", url)
            resp = httpx.Response(404, request=req)
            raise httpx.HTTPStatusError("404 Not Found", request=req, response=resp)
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
        con.execute("UPDATE candidates SET status='saved' WHERE id=101")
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
    async def rss_empty(url: str, **kwargs):
        return empty_xml, "application/xml"

    monkeypatch.setattr("afterword_engine.ingestion.fetch_bytes", rss_empty)
    assert asyncio.run(import_goodreads_shelves(rss_url)) == {
        "to-read": 0,
        "currently-reading": 0,
    }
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
        assert client.put("/api/settings/goodreads-rss", json={"url": ""}).status_code == 200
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
    assert import_goodreads_csv(csv_after_drop) == 1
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


def test_migration_37_widens_shelf_sources_preserves_extra_schema_and_keeps_hidden_candidates(
    tmp_path: Path, monkeypatch
) -> None:
    from afterword_engine.database import MIGRATIONS, _execute_migration_script, connect
    from afterword_engine.ingestion import import_csv, import_goodreads_shelves

    db_path = tmp_path / "v36_storygraph_upgrade.db"
    monkeypatch.setattr(settings, "db", str(db_path))

    con = sqlite3.connect(db_path)
    try:
        con.execute(
            "CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
        )
        for version, script in MIGRATIONS:
            if version >= 37:
                continue
            _execute_migration_script(con, script)
            con.execute("INSERT INTO schema_migrations(version) VALUES(?)", (version,))
        con.execute(
            "ALTER TABLE goodreads_shelf_items ADD COLUMN shelf_custom_tag TEXT NOT NULL DEFAULT ''"
        )
        con.execute(
            "CREATE INDEX idx_goodreads_shelf_items_custom_tag "
            "ON goodreads_shelf_items(shelf_custom_tag)"
        )
        source_id = con.execute(
            "INSERT INTO sources(name, url, kind, weight, enabled) "
            "VALUES('Test Feed', 'https://example.com/feed.xml', 'rss', 1.0, 1)"
        ).lastrowid
        hidden_cid = con.execute(
            "INSERT INTO candidates(title, author, status, normalized_key, source_id) "
            "VALUES('Currently Reading Candidate', 'Susanna Clarke', 'hidden', 'currently reading candidate susanna clarke', ?)",
            (source_id,),
        ).lastrowid
        con.executemany(
            "INSERT INTO goodreads_shelf_items("
            "shelf, source, title, author, additional_authors, isbn, shelf_custom_tag, updated_at"
            ") VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    "to-read",
                    "goodreads_csv",
                    "Goodreads Only Queue",
                    "Ursula K. Le Guin",
                    "",
                    "9780441478125",
                    "gr-tag",
                    "2026-03-01 00:00:00",
                ),
                (
                    "currently-reading",
                    "legacy",
                    "Legacy Reading Book",
                    "Octavia E. Butler",
                    "",
                    None,
                    "legacy-tag",
                    "2026-03-02 00:00:00",
                ),
            ],
        )
        con.commit()
    finally:
        con.close()

    # Repeated initialize() calls apply Migration 37 once and never reset status='hidden'.
    initialize(seed_demo=False)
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
        hidden_status = con.execute(
            "SELECT status FROM candidates WHERE id=?", (hidden_cid,)
        ).fetchone()[0]
    finally:
        con.close()

    assert "shelf_custom_tag" in cols
    assert "idx_goodreads_shelf_items_custom_tag" in indexes
    assert hidden_status == "hidden"

    # Connect Goodreads RSS shelf alongside Goodreads CSV shelf, then import StoryGraph CSV.
    to_read_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Goodreads RSS Queue</title>
        <author_name>Ted Chiang</author_name>
      </item>
    </channel></rss>"""
    reading_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel></channel></rss>"""

    async def fake_rss_fetch(url: str, **kwargs):
        if "shelf=to-read" in url:
            return to_read_xml, "application/xml"
        return reading_xml, "application/xml"

    monkeypatch.setattr("afterword_engine.ingestion.fetch_bytes", fake_rss_fetch)
    asyncio.run(
        import_goodreads_shelves(
            "https://www.goodreads.com/review/list_rss/12345?shelf=read"
        )
    )

    storygraph_csv_v1 = (
        "Title,Authors,Contributors,ISBN/UID,Format,Read Status,Date Added,Last Date Read,Dates Read,Read Count,Moods,Pace,Character- or Plot-Driven?,Strong Character Development?,Loveable Characters?,Diverse Cast of Characters?,Flawed Characters?,Star Rating,Review,Content Warnings,Content Warning Description,Tags,Owned?\n"
        "Piranesi,Susanna Clarke,,9781635575637,hardcover,read,2026/01/02,2026/01/15,2026/01/05-2026/01/15,1,,,,,,,,,,,4.75,,,\n"
        "StoryGraph Queue One,N. K. Jemisin,,9780316229296,paperback,to-read,2026/02/01,,,, ,,,,,,,,,, ,,,\n"
        "StoryGraph Queue Two,Becky Chambers,,9780062936059,paperback,to-read,2026/02/02,,,, ,,,,,,,,,, ,,,\n"
    ).encode("utf-8")
    sg_result = import_csv(storygraph_csv_v1)
    assert sg_result == {"imported": 1, "source": "storygraph_csv"}

    with connect() as con:
        shelf_rows = con.execute(
            "SELECT source, shelf, title FROM goodreads_shelf_items ORDER BY source, title"
        ).fetchall()
        saved_candidates = con.execute(
            "SELECT COUNT(*) FROM candidates WHERE status='saved'"
        ).fetchone()[0]
    assert [(r["source"], r["shelf"], r["title"]) for r in shelf_rows] == [
        ("goodreads_csv", "to-read", "Goodreads Only Queue"),
        ("goodreads_rss", "to-read", "Goodreads RSS Queue"),
        ("legacy", "currently-reading", "Legacy Reading Book"),
        ("storygraph_csv", "to-read", "StoryGraph Queue One"),
        ("storygraph_csv", "to-read", "StoryGraph Queue Two"),
    ]
    assert saved_candidates == 0

    # Re-importing StoryGraph CSV updates StoryGraph shelves only without touching Goodreads CSV/RSS/legacy.
    storygraph_csv_v2 = (
        "Title,Authors,Read Status,Star Rating,ISBN/UID,Date Added,Last Date Read\n"
        "Piranesi,Susanna Clarke,read,4.75,9781635575637,2026/01/02,2026/01/15\n"
        "StoryGraph Queue One,N. K. Jemisin,to-read,,9780316229296,2026/02/01,\n"
    ).encode("utf-8")
    assert import_csv(storygraph_csv_v2) == {"imported": 1, "source": "storygraph_csv"}

    with connect() as con:
        after_sg_update = con.execute(
            "SELECT source, shelf, title FROM goodreads_shelf_items ORDER BY source, title"
        ).fetchall()
    assert [(r["source"], r["shelf"], r["title"]) for r in after_sg_update] == [
        ("goodreads_csv", "to-read", "Goodreads Only Queue"),
        ("goodreads_rss", "to-read", "Goodreads RSS Queue"),
        ("legacy", "currently-reading", "Legacy Reading Book"),
        ("storygraph_csv", "to-read", "StoryGraph Queue One"),
    ]

    # Re-importing Goodreads CSV replaces Goodreads CSV + legacy shelves without deleting StoryGraph shelves.
    goodreads_csv_v2 = (
        "Title,Author,My Rating,Date Read,Date Added,Exclusive Shelf,ISBN13\n"
        "Dune,Frank Herbert,5,2025/10/01,2025/09/20,read,=\"9780441172719\"\n"
        "Goodreads Updated Queue,Ann Leckie,0,,2026/03/05,to-read,=\"9780316246620\"\n"
    ).encode("utf-8")
    assert import_csv(goodreads_csv_v2) == {"imported": 1, "source": "goodreads_csv"}

    with connect() as con:
        after_gr_update = con.execute(
            "SELECT source, shelf, title FROM goodreads_shelf_items ORDER BY source, title"
        ).fetchall()
    assert [(r["source"], r["shelf"], r["title"]) for r in after_gr_update] == [
        ("goodreads_csv", "to-read", "Goodreads Updated Queue"),
        ("goodreads_rss", "to-read", "Goodreads RSS Queue"),
        ("storygraph_csv", "to-read", "StoryGraph Queue One"),
    ]


def test_schema_36_upgrade_and_repeat_imports_with_goodreads_shelf_retain_lossless_ratings(
    tmp_path: Path, monkeypatch
) -> None:
    import json
    from afterword_engine.database import MIGRATIONS, _execute_migration_script, connect, transaction
    from afterword_engine.ingestion import import_csv, import_goodreads_shelves
    from afterword_engine.scoring_evidence import load_scoring_batch, verify_scoring_batch_replay

    db_path = tmp_path / "schema_36_repeat_import.db"
    monkeypatch.setattr(settings, "db", str(db_path))

    # Build an authentic schema-36 database with existing Goodreads CSV + legacy shelves,
    # v36 candidate_quality triggers, and a hidden candidate.
    raw_con = sqlite3.connect(db_path)
    try:
        raw_con.execute(
            "CREATE TABLE schema_migrations ("
            "version INTEGER PRIMARY KEY, "
            "applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
        )
        for version, script in MIGRATIONS:
            if version > 36:
                break
            _execute_migration_script(raw_con, script)
            raw_con.execute("INSERT INTO schema_migrations(version) VALUES(?)", (version,))

        assert raw_con.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0] == 36
        # Schema 36 rejected both storygraph_csv source and did-not-finish shelf.
        with pytest.raises(sqlite3.IntegrityError):
            raw_con.execute(
                "INSERT INTO goodreads_shelf_items(shelf, source, title, author) "
                "VALUES('did-not-finish', 'storygraph_csv', 'Blocked Pre-37', 'Author')"
            )

        source_id = raw_con.execute(
            "INSERT INTO sources(name, url, kind, weight, enabled) "
            "VALUES('Curated Feed', 'https://example.com/curated.xml', 'rss', 1.0, 1)"
        ).lastrowid
        pre_hidden_cid = raw_con.execute(
            "INSERT INTO candidates(source_id, title, author, status, normalized_key) "
            "VALUES(?, 'Preexisting Hidden', 'Author H', 'hidden', 'preexisting hidden author h')",
            (source_id,),
        ).lastrowid
        temp_cid = raw_con.execute(
            "INSERT INTO candidates(source_id, title, author, status, normalized_key) "
            "VALUES(?, 'Trigger Probe', 'Author P', 'new', 'trigger probe author p')",
            (source_id,),
        ).lastrowid
        raw_con.executemany(
            "INSERT INTO goodreads_shelf_items("
            "shelf, source, title, author, isbn, openlibrary_work_id, updated_at"
            ") VALUES(?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    "to-read",
                    "goodreads_csv",
                    "Goodreads Kept Queue",
                    "Ursula K. Le Guin",
                    "9780441478125",
                    "/works/OL59863W",
                    "2026-03-01 00:00:00",
                ),
                (
                    "currently-reading",
                    "goodreads_csv",
                    "Shared Active Read",
                    "Susanna Clarke",
                    "9781635575637",
                    "/works/OL20899838W",
                    "2026-03-01 00:00:00",
                ),
                (
                    "to-read",
                    "legacy",
                    "Legacy Carried WorkId",
                    "Octavia E. Butler",
                    "9780446675505",
                    "/works/OL19812W",
                    "2026-03-01 00:00:00",
                ),
            ],
        )
        raw_con.commit()
    finally:
        raw_con.close()

    # Upgrade schema 36 -> 37 cleanly and verify idempotency across repeated initialize().
    initialize(seed_demo=False)
    initialize(seed_demo=False)

    with transaction() as con:
        versions = [
            r[0] for r in con.execute("SELECT version FROM schema_migrations ORDER BY version").fetchall()
        ]
        assert versions[-2:] == [36, 37]
        assert (
            con.execute("SELECT status FROM candidates WHERE id=?", (pre_hidden_cid,)).fetchone()[0]
            == "hidden"
        )
        # Verify v36 candidate_quality_after_delete trigger remained intact.
        assert (
            con.execute(
                "SELECT COUNT(*) FROM candidate_quality WHERE candidate_id=?", (temp_cid,)
            ).fetchone()[0]
            == 1
        )
        con.execute("DELETE FROM candidates WHERE id=?", (temp_cid,))
        assert (
            con.execute(
                "SELECT COUNT(*) FROM candidate_quality WHERE candidate_id=?", (temp_cid,)
            ).fetchone()[0]
            == 0
        )

        # Add candidates matching Goodreads, StoryGraph, shared shelves, paused, and DNF.
        candidate_specs = [
            (301, "Goodreads Kept Queue", "Ursula K. Le Guin", "new"),
            (302, "StoryGraph Kept Queue", "N. K. Jemisin", "new"),
            (303, "Both Queues Book", "Ted Chiang", "new"),
            (304, "Dropped StoryGraph DNF", "Some Writer", "new"),
            (305, "Paused StoryGraph Book", "Paused Writer", "new"),
            (306, "Shared Active Read", "Susanna Clarke", "new"),
            (307, "User Rejected DNF", "Rejected Writer", "rejected"),
        ]
        for cid, title, author, initial_status in candidate_specs:
            con.execute(
                "INSERT INTO candidates("
                "id, source_id, title, author, description, genres, status, normalized_key"
                ") VALUES(?, ?, ?, ?, 'Speculative fiction novel', '[\"science fiction\"]', ?, ?)",
                (cid, source_id, title, author, initial_status, normalize_key(title, author)),
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted', quality_score=0.95, "
                "metadata_confidence=1.0 WHERE candidate_id=?",
                (cid,),
            )
        con.execute(
            "INSERT INTO feedback(candidate_id, action, previous_status) "
            "VALUES(307, 'reject', 'recommended')"
        )

    # Also add Goodreads `Both Queues Book` via Goodreads RSS shelf sync so both sources share a to-read item.
    rss_to_read = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Both Queues Book</title>
        <author_name>Ted Chiang</author_name>
      </item>
    </channel></rss>"""
    rss_empty = b"""<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel></channel></rss>"""

    async def fake_rss_fetch(url: str, **kwargs):
        return (rss_to_read if "shelf=to-read" in url else rss_empty), "application/xml"

    monkeypatch.setattr("afterword_engine.ingestion.fetch_bytes", fake_rss_fetch)
    asyncio.run(import_goodreads_shelves("https://www.goodreads.com/review/list_rss/12345?shelf=read"))

    # First StoryGraph CSV import with lossless fractional ratings (both quarter-star and arbitrary decimal),
    # plus to-read, paused, and did-not-finish shelves.
    sg_import_1 = (
        "Title,Authors,Contributors,ISBN/UID,Read Status,Date Added,Last Date Read,Star Rating\n"
        "Quarter Star Gem, Ursula K. Le Guin ,,9780441007318,read,2026/01/01,2026/01/05,4.75\n"
        "NonQuarter Decimal Import, Ted Chiang ,,9781101972120,read,2026/01/02,2026/01/06,4.3\n"
        "Tiny Fractional Import, Experimental Author ,,,read,2026/01/03,2026/01/07,0.1\n"
        "StoryGraph Kept Queue,N. K. Jemisin,,9780316229296,to-read,2026/02/01,,\n"
        "Both Queues Book,Ted Chiang,,,to-read,2026/02/02,,\n"
        "Paused StoryGraph Book,Paused Writer,,,paused,2026/02/03,,\n"
        "Dropped StoryGraph DNF,Some Writer,,,did-not-finish,2026/02/04,2026/02/10,1.25\n"
        "User Rejected DNF,Rejected Writer,,,did-not-finish,2026/02/05,,\n"
        "Shared Active Read,Susanna Clarke,,9781635575637,currently-reading,2026/02/06,,\n"
    ).encode("utf-8")
    assert import_csv(sg_import_1) == {"imported": 3, "source": "storygraph_csv"}

    with transaction() as con:
        con.execute(
            "UPDATE goodreads_shelf_items SET openlibrary_work_id='/works/OL_SG_KEPT' "
            "WHERE source='storygraph_csv' AND title='StoryGraph Kept Queue'"
        )

    assert asyncio.run(score_all("local", "hashing-768")) >= 3

    with connect() as con:
        batch_id = con.execute(
            "SELECT score_batch_id FROM candidates WHERE id=302"
        ).fetchone()[0]
        assert batch_id is not None
        loaded_batch = load_scoring_batch(con, batch_id)
        assert verify_scoring_batch_replay(loaded_batch)["matches_archived"] is True

        status_by_id = {
            r["id"]: (r["status"], json.loads(r["explanation"] or "[]"))
            for r in con.execute(
                "SELECT id, status, explanation FROM candidates WHERE id BETWEEN 301 AND 307"
            ).fetchall()
        }
    assert status_by_id[301][0] == "recommended"
    assert "On your Goodreads to-read shelf" in status_by_id[301][1]
    assert status_by_id[302][0] == "recommended"
    assert "On your StoryGraph to-read shelf" in status_by_id[302][1]
    assert status_by_id[303][0] == "recommended"
    assert "On your Goodreads and StoryGraph to-read shelves" in status_by_id[303][1]
    assert status_by_id[304][0] == "hidden"
    assert status_by_id[305][0] == "hidden"
    assert status_by_id[306][0] == "hidden"
    assert status_by_id[307][0] == "rejected"

    # Repeat StoryGraph import:
    # - Drops `Dropped StoryGraph DNF`, `Paused StoryGraph Book`, `User Rejected DNF`, and `Shared Active Read`
    # - Keeps `StoryGraph Kept Queue` (with blank ISBN so fallback + openlibrary_work_id retention are tested)
    # - Re-exports the fractional reads as unrated (blank Star Rating) -> lossless ratings 4.75, 4.3, 0.1 must survive!
    sg_import_2 = (
        "Title,Authors,ISBN/UID,Read Status,Date Added,Last Date Read,Star Rating\n"
        "Quarter Star Gem,Ursula K. Le Guin,9780441007318,read,2026/01/01,2026/01/05,\n"
        "NonQuarter Decimal Import,Ted Chiang,9781101972120,read,2026/01/02,2026/01/06,\n"
        "Tiny Fractional Import,Experimental Author,,read,2026/01/03,2026/01/07,0\n"
        "StoryGraph Kept Queue,N. K. Jemisin,,to-read,2026/02/01,,\n"
    ).encode("utf-8")
    assert import_csv(sg_import_2) == {"imported": 3, "source": "storygraph_csv"}

    # Repeat Goodreads CSV import carrying forward `Legacy Carried WorkId` work_id while keeping StoryGraph untouched.
    gr_repeat = (
        "Title,Author,My Rating,Date Read,Date Added,Exclusive Shelf,ISBN13\n"
        "NonQuarter Decimal Import,Ted Chiang,0,2026/01/06,2026/01/02,read,=\"9781101972120\"\n"
        "Goodreads Kept Queue,Ursula K. Le Guin,0,,2026/03/01,to-read,\n"
        "Shared Active Read,Susanna Clarke,0,,2026/03/01,currently-reading,=\"9781635575637\"\n"
        "Legacy Carried WorkId,Octavia E. Butler,0,,2026/03/01,to-read,\n"
    ).encode("utf-8")
    assert import_csv(gr_repeat) == {"imported": 1, "source": "goodreads_csv"}

    with connect() as con:
        stored_ratings = {
            r["title"]: r["rating"]
            for r in con.execute("SELECT title, rating FROM reads").fetchall()
        }
        shelves_after = {
            (r["source"], r["title"]): (r["shelf"], r["isbn"], r["openlibrary_work_id"])
            for r in con.execute(
                "SELECT source, title, shelf, isbn, openlibrary_work_id FROM goodreads_shelf_items"
            ).fetchall()
        }
        statuses_after_purge = {
            r["id"]: r["status"]
            for r in con.execute(
                "SELECT id, status FROM candidates WHERE id IN (?, 304, 305, 306, 307)",
                (pre_hidden_cid,),
            ).fetchall()
        }

    assert stored_ratings["Quarter Star Gem"] == pytest.approx(4.75)
    assert stored_ratings["NonQuarter Decimal Import"] == pytest.approx(4.3)
    assert stored_ratings["Tiny Fractional Import"] == pytest.approx(0.1)

    # Goodreads CSV & RSS shelves and StoryGraph surviving shelf coexist with work_ids and fallback ISBNs intact.
    assert shelves_after[("goodreads_csv", "Goodreads Kept Queue")] == (
        "to-read",
        "9780441478125",
        "/works/OL59863W",
    )
    assert shelves_after[("goodreads_csv", "Legacy Carried WorkId")] == (
        "to-read",
        "9780446675505",
        "/works/OL19812W",
    )
    assert shelves_after[("goodreads_rss", "Both Queues Book")] == ("to-read", None, None)
    assert shelves_after[("storygraph_csv", "StoryGraph Kept Queue")] == (
        "to-read",
        "9780316229296",
        "/works/OL_SG_KEPT",
    )
    assert ("storygraph_csv", "Dropped StoryGraph DNF") not in shelves_after
    assert ("storygraph_csv", "Paused StoryGraph Book") not in shelves_after

    # Candidates suppressed only by removed StoryGraph shelves unhide to 'new', while
    # Goodreads-suppressed (306) and user-rejected (307) candidates keep their statuses.
    assert statuses_after_purge[304] == "new"
    assert statuses_after_purge[305] == "new"
    assert statuses_after_purge[306] == "hidden"
    assert statuses_after_purge[307] == "rejected"
    assert statuses_after_purge[pre_hidden_cid] == "hidden"

