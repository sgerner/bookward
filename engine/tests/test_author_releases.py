import asyncio
from datetime import UTC, datetime
import json
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from afterword_engine import author_releases, ingestion
from afterword_engine.config import settings
from afterword_engine.database import initialize, row, rows, transaction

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


def _stub_enrichment(monkeypatch):
    async def passthrough_prh(items):
        return items

    async def passthrough_enrich(items, **_kwargs):
        return items

    monkeypatch.setattr(ingestion, "enrich_penguin_random_house_items", passthrough_prh)
    monkeypatch.setattr(ingestion, "_call_enrich_book_metadata", passthrough_enrich)


def _author_releases_source():
    source = row("SELECT * FROM sources WHERE url=?", (author_releases.AUTHOR_RELEASES_URL,))
    assert source is not None
    return dict(source)


def test_fresh_install_empty_author_releases_scan_finalizes_ok_zero(library, monkeypatch):
    with transaction() as con:
        con.execute("DELETE FROM reads")
    catalog(monkeypatch)
    source = _author_releases_source()

    collected = asyncio.run(ingestion.scan_source(source))

    assert collected == 0
    updated = row("SELECT last_status, last_scanned_at, last_attempted_at FROM sources WHERE id=?", (source["id"],))
    assert updated is not None
    assert updated["last_status"] == "ok:0"
    assert updated["last_scanned_at"] is not None
    assert updated["last_attempted_at"] is not None


def test_zero_release_rescan_prunes_stale_author_releases_candidates(library, monkeypatch):
    _stub_enrichment(monkeypatch)
    catalog(monkeypatch)
    source = _author_releases_source()

    assert asyncio.run(ingestion.scan_source(source)) == 2
    initial_candidates = {
        c["title"]: c["id"]
        for c in rows("SELECT id, title FROM candidates WHERE source_id=?", (source["id"],))
    }
    assert set(initial_candidates) == {"Great Book", "Fair Book"}

    # Link one candidate to a second source so we verify unreferenced rows are
    # deleted while shared rows are retained and reassigned.
    with transaction() as con:
        other_source_id = con.execute(
            "INSERT INTO sources(name, url, kind, enabled) VALUES(?, ?, 'web', 1)",
            ("Other Feed", "https://books.example.test/other-feed.xml"),
        ).lastrowid
        con.execute(
            "INSERT INTO candidate_sources(candidate_id, source_id, source_url) VALUES(?, ?, ?)",
            (initial_candidates["Fair Book"], other_source_id, "https://books.example.test/fair-book"),
        )
        con.execute(
            "UPDATE sources SET last_scanned_at='2020-01-01 00:00:00' WHERE id=?",
            (source["id"],),
        )
        con.execute("DELETE FROM reads")

    assert asyncio.run(ingestion.scan_source(source)) == 0
    updated = row("SELECT last_status, last_scanned_at, last_attempted_at FROM sources WHERE id=?", (source["id"],))
    assert updated is not None
    assert updated["last_status"] == "ok:0"
    assert updated["last_scanned_at"] is not None
    assert updated["last_scanned_at"] != "2020-01-01 00:00:00"
    assert updated["last_attempted_at"] is not None

    assert rows("SELECT * FROM candidate_sources WHERE source_id=?", (source["id"],)) == []
    assert row("SELECT id FROM candidates WHERE id=?", (initial_candidates["Great Book"],)) is None
    assert row(
        "SELECT title, source_id FROM candidates WHERE id=?",
        (initial_candidates["Fair Book"],),
    ) == {"title": "Fair Book", "source_id": other_source_id}


def test_filtered_zero_author_releases_scan_keeps_warning_and_candidates(library, monkeypatch):
    _stub_enrichment(monkeypatch)
    catalog(monkeypatch)
    source = _author_releases_source()

    assert asyncio.run(ingestion.scan_source(source)) == 2
    prior_scan = "2020-01-01 00:00:00"
    filters_json = json.dumps({"include_genres": ["Cooking"]})
    with transaction() as con:
        con.execute(
            "UPDATE sources SET filters=?, last_scanned_at=? WHERE id=?",
            (filters_json, prior_scan, source["id"]),
        )

    tagged_releases = [
        release(50, "OL3A", "Fair Book", isbn=["9780306406157"], subject=["Fantasy"]),
        release(51, "OL1A", "Great Book", language=["eng"], subject=["Science Fiction"]),
    ]

    async def tagged_request(_client, path):
        query = {key: value[0] for key, value in parse_qs(urlsplit(path).query).items()}
        if query["q"].startswith("key:"):
            docs = [
                {"key": key, "author_key": keys, "author_name": names}
                for key, (keys, names) in AUTHORS.items()
                if key in query["q"]
            ]
            return SimpleNamespace(json=lambda: {"numFound": len(docs), "docs": docs})
        docs = tagged_releases if query["page"] == "1" else []
        return SimpleNamespace(json=lambda: {"numFound": len(docs), "docs": docs})

    monkeypatch.setattr(ingestion, "_request_openlibrary_json", tagged_request)

    filtered_source = _author_releases_source()
    assert asyncio.run(ingestion.scan_source(filtered_source)) == 0
    updated = row("SELECT last_status, last_scanned_at, last_attempted_at FROM sources WHERE id=?", (source["id"],))
    assert updated is not None
    assert updated["last_status"] == "filtered:0"
    assert updated["last_scanned_at"] == prior_scan
    assert updated["last_attempted_at"] is not None
    assert len(rows("SELECT * FROM candidate_sources WHERE source_id=?", (source["id"],))) == 2
    assert {
        c["title"]
        for c in rows("SELECT title FROM candidates WHERE source_id=?", (source["id"],))
    } == {"Great Book", "Fair Book"}


def test_regular_web_source_zero_items_keeps_empty_zero_and_candidates(library, monkeypatch):
    prior_scan = "2020-01-01 00:00:00"
    with transaction() as con:
        source_id = con.execute(
            "INSERT INTO sources(name, url, kind, enabled, last_scanned_at, last_status) "
            "VALUES(?, ?, 'web', 1, ?, 'ok:1')",
            ("Regular Feed", "https://books.example.test/regular-feed.xml", prior_scan),
        ).lastrowid
        candidate_id = con.execute(
            "INSERT INTO candidates(title, author, normalized_key, source_id, source_url, status) "
            "VALUES('Existing Book', 'Some Author', 'existing book::some author', ?, "
            "'https://books.example.test/existing', 'new')",
            (source_id,),
        ).lastrowid

    async def empty_fetch(_url, **_kwargs):
        return "application/rss+xml", []

    monkeypatch.setattr(ingestion, "_fetch_and_parse_source", empty_fetch)
    web_source = dict(row("SELECT * FROM sources WHERE id=?", (source_id,)))

    assert asyncio.run(ingestion.scan_source(web_source)) == 0
    updated = row("SELECT last_status, last_scanned_at, last_attempted_at FROM sources WHERE id=?", (source_id,))
    assert updated is not None
    assert updated["last_status"] == "empty:0"
    assert updated["last_scanned_at"] == prior_scan
    assert updated["last_attempted_at"] is not None
    assert len(rows("SELECT * FROM candidate_sources WHERE source_id=?", (source_id,))) == 1
    assert rows("SELECT title FROM candidates WHERE id=?", (candidate_id,)) == [{"title": "Existing Book"}]


def _scanned(monkeypatch):
    _stub_enrichment(monkeypatch)
    catalog(monkeypatch)
    source = _author_releases_source()
    assert asyncio.run(ingestion.scan_source(source)) == 2
    return source


def _status(source):
    return row("SELECT last_status FROM sources WHERE id=?", (source["id"],))["last_status"]


def _linked(source):
    return len(rows("SELECT * FROM candidate_sources WHERE source_id=?", (source["id"],)))


@pytest.mark.parametrize(
    ("lookup", "releases"),
    [
        ({"numFound": 0, "docs": []}, None),
        ({"numFound": 1, "docs": [{"error": "degraded"}]}, None),
        (None, {"numFound": 500, "docs": []}),
        (None, {"numFound": 1, "docs": [{"key": "/works/OL50W", "language": ["eng"]}]}),
    ],
)
def test_implausibly_empty_results_fail_the_scan_and_prune_nothing(
    library, monkeypatch, lookup, releases
):
    source = _scanned(monkeypatch)
    healthy = ingestion._request_openlibrary_json

    async def degraded(client, path):
        is_lookup = parse_qs(urlsplit(path).query)["q"][0].startswith("key:")
        payload = lookup if is_lookup else releases
        if payload is None:
            return await healthy(client, path)
        return SimpleNamespace(json=lambda: payload)

    monkeypatch.setattr(ingestion, "_request_openlibrary_json", degraded)

    with pytest.raises(ValueError, match="Open Library search"):
        asyncio.run(ingestion.scan_source(source))
    assert _linked(source) == 2


@pytest.mark.parametrize(
    "releases",
    [[], [release(60, "OL1A", "Buch", language=["ger"], isbn=["9783161484100"])]],
)
def test_no_releases_or_only_filtered_ones_stays_healthy(library, monkeypatch, releases):
    source = _scanned(monkeypatch)
    monkeypatch.setattr("test_author_releases.RELEASES", releases)

    assert asyncio.run(ingestion.scan_source(source)) == 0
    assert _status(source) == "ok:0"
    assert _linked(source) == 0


def test_rated_books_waiting_for_work_ids_prune_nothing(library, monkeypatch):
    source = _scanned(monkeypatch)
    with transaction() as con:
        # A title change clears the resolved work ID until it is looked up again.
        con.execute("UPDATE reads SET title=title || ' (reissue)'")

    assert asyncio.run(ingestion.scan_source(source)) == 0
    assert _status(source) == "deferred:0"
    assert _linked(source) == 2


@pytest.mark.parametrize("keeps_a_release", [False, True])
def test_pruning_keeps_listed_and_loaned_candidates(library, monkeypatch, keeps_a_release):
    source = _scanned(monkeypatch)
    ids = {c["title"]: c["id"] for c in rows("SELECT id, title FROM candidates")}
    listed, loaned = ids["Great Book"], ids["Fair Book"]
    with transaction() as con:
        list_id = con.execute("INSERT INTO custom_lists(name) VALUES('Later')").lastrowid
        con.execute(
            "INSERT INTO custom_list_items(list_id, candidate_id, position) VALUES(?, ?, 1)",
            (list_id, listed),
        )
        con.execute(
            "INSERT INTO book_loans(candidate_id, direction, counterparty, loaned_at) "
            "VALUES(?, 'borrowed', 'Sam', '2026-01-01')",
            (loaned,),
        )
        con.execute("UPDATE candidates SET status='recommended' WHERE id=?", (listed,))
        con.execute("DELETE FROM reads WHERE ?=0", (keeps_a_release,))
    if keeps_a_release:
        # Both books drop off a non-empty result.
        monkeypatch.setattr(
            "test_author_releases.RELEASES",
            [release(61, "OL1A", "Newer Book", isbn=["9780306406157"])],
        )

    asyncio.run(ingestion.scan_source(source))

    for candidate_id in (listed, loaned):
        assert row(
            "SELECT status, source_id FROM candidates WHERE id=?", (candidate_id,)
        ) == {"status": "new", "source_id": None}
    assert len(rows("SELECT * FROM custom_list_items")) == 1
    assert row("SELECT candidate_id FROM book_loans") == {"candidate_id": loaned}


@pytest.mark.parametrize("keeps_a_release", [False, True])
def test_pruning_keeps_all_user_linked_candidates(library, monkeypatch, keeps_a_release):
    monkeypatch.setattr(
        "test_author_releases.RELEASES",
        [
            release(80, "OL1A", "Untouched Book", language=["eng"]),
            release(81, "OL1A", "Listed Book", language=["eng"]),
            release(82, "OL1A", "Loaned Book", language=["eng"]),
            release(83, "OL1A", "Awarded Book", language=["eng"]),
            release(84, "OL1A", "Copied Book", language=["eng"]),
            release(85, "OL1A", "Related Source Book", language=["eng"]),
            release(86, "OL1A", "Related Target Book", language=["eng"]),
            release(87, "OL1A", "Challenge Book", language=["eng"]),
        ],
    )
    _stub_enrichment(monkeypatch)
    catalog(monkeypatch)
    source = _author_releases_source()
    assert asyncio.run(ingestion.scan_source(source)) == 8
    ids = {c["title"]: c["id"] for c in rows("SELECT id, title FROM candidates")}
    untouched = ids["Untouched Book"]
    listed = ids["Listed Book"]
    loaned = ids["Loaned Book"]
    awarded = ids["Awarded Book"]
    copied = ids["Copied Book"]
    rel_source = ids["Related Source Book"]
    rel_target = ids["Related Target Book"]
    challenged = ids["Challenge Book"]
    keep_ids = (listed, loaned, awarded, copied, rel_source, rel_target, challenged)

    with transaction() as con:
        read_id = con.execute("SELECT id FROM reads ORDER BY id LIMIT 1").fetchone()["id"]
        list_id = con.execute("INSERT INTO custom_lists(name) VALUES('Keepers')").lastrowid
        con.execute(
            "INSERT INTO custom_list_items(list_id, candidate_id, position) VALUES(?, ?, 1)",
            (list_id, listed),
        )
        con.execute(
            "INSERT INTO book_loans(candidate_id, direction, counterparty, loaned_at) "
            "VALUES(?, 'borrowed', 'Sam', '2026-01-01')",
            (loaned,),
        )
        con.execute(
            "INSERT INTO book_awards(candidate_id, award_name, honor_level) "
            "VALUES(?, 'Hugo Award', 'winner')",
            (awarded,),
        )
        con.execute(
            "INSERT INTO book_copies(candidate_id, is_primary, book_format) "
            "VALUES(?, 1, 'print')",
            (copied,),
        )
        con.execute(
            "INSERT INTO book_relationships(source_candidate_id, target_read_id, relationship_type) "
            "VALUES(?, ?, 'companion')",
            (rel_source, read_id),
        )
        con.execute(
            "INSERT INTO book_relationships(source_read_id, target_candidate_id, relationship_type) "
            "VALUES(?, ?, 'prequel')",
            (read_id, rel_target),
        )
        challenge_id = con.execute(
            "INSERT INTO reading_challenges(title, year) VALUES('2026 Challenge', '2026')"
        ).lastrowid
        con.execute(
            "INSERT INTO reading_challenge_prompts(challenge_id, title, position, candidate_id) "
            "VALUES(?, 'Award winner', 1, ?)",
            (challenge_id, challenged),
        )
        for cid in (untouched, *keep_ids):
            con.execute("UPDATE candidates SET status='recommended' WHERE id=?", (cid,))
        con.execute("DELETE FROM reads WHERE ?=0 AND id != ?", (keeps_a_release, read_id))
        if not keeps_a_release:
            # Keep the read row used by book_relationships, but clear its work IDs/ratings so
            # author_releases produces an empty scan without awaiting work IDs.
            con.execute("UPDATE reads SET rating=1 WHERE id=?", (read_id,))

    if keeps_a_release:
        monkeypatch.setattr(
            "test_author_releases.RELEASES",
            [release(88, "OL1A", "Brand New Release", isbn=["9780306406157"])],
        )

    asyncio.run(ingestion.scan_source(source))

    assert row("SELECT id FROM candidates WHERE id=?", (untouched,)) is None
    for candidate_id in keep_ids:
        assert row(
            "SELECT status, source_id FROM candidates WHERE id=?", (candidate_id,)
        ) == {"status": "new", "source_id": None}
    assert row("SELECT candidate_id FROM custom_list_items") == {"candidate_id": listed}
    assert row("SELECT candidate_id FROM book_loans") == {"candidate_id": loaned}
    assert row("SELECT candidate_id FROM book_awards") == {"candidate_id": awarded}
    assert row("SELECT candidate_id FROM book_copies") == {"candidate_id": copied}
    assert {
        (item["source_candidate_id"], item["target_candidate_id"])
        for item in rows(
            "SELECT source_candidate_id, target_candidate_id FROM book_relationships"
        )
    } == {(rel_source, None), (None, rel_target)}
    assert row("SELECT candidate_id FROM reading_challenge_prompts") == {
        "candidate_id": challenged
    }


def test_isbn_fallback_applies_only_when_language_metadata_is_absent(library, monkeypatch):
    monkeypatch.setattr(
        "test_author_releases.RELEASES",
        [
            release(70, "OL1A", "El Resplandor", language=["spa"], isbn=["9798891234567"]),
            release(71, "OL1A", "Le Roman Nouveau", language=["fre"], isbn=["9780306406157"]),
            release(72, "OL1A", "Bilingual Edition", language=["eng", "spa"]),
            release(73, "OL1A", "URI English Book", language=["/languages/eng"]),
            release(74, "OL1A", "Undetermined English ISBN", language=["und"], isbn=["9781402894626"]),
            release(75, "OL1A", "Undetermined Foreign ISBN", language=["und"], isbn=["9788437604947"]),
            release(76, "OL3A", "Untagged English ISBN", isbn=["9780306406157"]),
            release(77, "OL3A", "Untagged Foreign ISBN", isbn=["9788437604947"]),
        ],
    )
    catalog(monkeypatch)

    items = fetch()

    assert [item["title"] for item in items] == [
        "Bilingual Edition",
        "URI English Book",
        "Undetermined English ISBN",
        "Untagged English ISBN",
    ]


def test_author_matching_handles_diacritics_inverted_names_initials_coauthors_and_translators(
    library, monkeypatch
):
    seeded_reads = (
        ("OL101W", "Gabriel Garcia Marquez", "Gregory Rabassa (Translator)", 5),
        ("OL102W", "Ursula Le Guin", "", 5),
        ("OL103W", "George Martin", "", 5),
        ("OL104W", "Neil Gaiman", "Terry Pratchett", 4),
        ("OL105W", "Stephen King", "", 3),
        ("OL106W", "King, Stephen", "", 1),
        ("OL107W", "King, Stephen", "", 1),
        ("OL108W", "Atwood, Margaret", "", 4),
    )
    openlibrary_authors = {
        "/works/OL101W": (
            ["OL10A", "OL98A", "OL99A"],
            ["Gabriel García Márquez", "Gregory Rabassa", "Uncredited Translator"],
        ),
        "/works/OL102W": (["OL11A"], ["Ursula K. Le Guin"]),
        "/works/OL103W": (["OL12A"], ["George R. R. Martin"]),
        "/works/OL104W": (["OL13A", "OL14A"], ["Neil Gaiman", "Terry Pratchett"]),
        "/works/OL105W": (["OL15A"], ["Stephen King"]),
        "/works/OL106W": (["OL15A"], ["Stephen King"]),
        "/works/OL107W": (["OL15A"], ["Stephen King"]),
        "/works/OL108W": (["OL16A"], ["Margaret Atwood"]),
    }
    release_docs = [
        {
            "key": "/works/OL201W",
            "title": "Marquez Release",
            "author_key": ["OL10A"],
            "author_name": ["Gabriel García Márquez"],
            "first_publish_year": YEAR,
            "language": ["eng"],
        },
        {
            "key": "/works/OL202W",
            "title": "Le Guin Release",
            "author_key": ["OL11A"],
            "author_name": ["Ursula K. Le Guin"],
            "first_publish_year": YEAR,
            "language": ["eng"],
        },
        {
            "key": "/works/OL203W",
            "title": "Martin Release",
            "author_key": ["OL12A"],
            "author_name": ["George R. R. Martin"],
            "first_publish_year": YEAR,
            "language": ["eng"],
        },
        {
            "key": "/works/OL204W",
            "title": "Pratchett Release",
            "author_key": ["OL14A"],
            "author_name": ["Terry Pratchett"],
            "first_publish_year": YEAR,
            "language": ["eng"],
        },
        {
            "key": "/works/OL205W",
            "title": "Atwood Release",
            "author_key": ["OL16A"],
            "author_name": ["Margaret Atwood"],
            "first_publish_year": YEAR,
            "language": ["eng"],
        },
    ]

    with transaction() as con:
        con.execute("DELETE FROM reads")
        for work, author, additional_authors, rating in seeded_reads:
            con.execute(
                "INSERT INTO reads(title,author,additional_authors,rating,source,openlibrary_work_id) "
                "VALUES(?,?,?,?,'test',?)",
                (f"Read {work}", author, additional_authors, rating, f"/works/{work}"),
            )

    queries = []

    async def request(_client, path):
        query = {key: value[0] for key, value in parse_qs(urlsplit(path).query).items()}
        queries.append(query)
        if query["q"].startswith("key:"):
            docs = [
                {"key": key, "author_key": keys, "author_name": names}
                for key, (keys, names) in openlibrary_authors.items()
                if key in query["q"]
            ]
            return SimpleNamespace(json=lambda: {"numFound": len(docs), "docs": docs})
        docs = release_docs if query["page"] == "1" else []
        return SimpleNamespace(json=lambda: {"numFound": len(docs), "docs": docs})

    monkeypatch.setattr(ingestion, "_request_openlibrary_json", request)
    items = fetch()

    assert len(queries) == 2
    author_query = queries[1]["q"]
    for included in ("OL10A", "OL11A", "OL12A", "OL13A", "OL14A", "OL16A"):
        assert included in author_query
    # OL15A (Stephen King) averages (3 + 1 + 1) / 3 = 1.67 < MIN_AUTHOR_AVERAGE (2.5).
    # OL98A (role-tagged translator) and OL99A (uncredited translator) are excluded.
    for excluded in ("OL15A", "OL98A", "OL99A"):
        assert excluded not in author_query

    assert [item["title"] for item in items] == [
        "Marquez Release",
        "Le Guin Release",
        "Martin Release",
        "Pratchett Release",
        "Atwood Release",
    ]


def test_collect_author_releases_accepts_string_read_author():
    async def stub_fetch(path):
        query = {key: value[0] for key, value in parse_qs(urlsplit(path).query).items()}
        if query["q"].startswith("key:"):
            return SimpleNamespace(
                json=lambda: {
                    "numFound": 1,
                    "docs": [
                        {
                            "key": "/works/OL101W",
                            "author_key": ["OL10A", "OL99A"],
                            "author_name": ["Gabriel García Márquez", "Gregory Rabassa"],
                        }
                    ],
                }
            )
        assert "OL10A" in query["q"]
        assert "OL99A" not in query["q"]
        return SimpleNamespace(
            json=lambda: {
                "numFound": 1,
                "docs": [
                    {
                        "key": "/works/OL201W",
                        "title": "Marquez Release",
                        "author_key": ["OL10A"],
                        "author_name": ["Gabriel García Márquez"],
                        "first_publish_year": YEAR,
                        "language": ["eng"],
                    }
                ],
            }
        )

    docs = asyncio.run(
        author_releases.collect_author_releases(
            stub_fetch,
            {"/works/OL101W": [("Gabriel Garcia Marquez", 5.0)]},
        )
    )
    assert [doc["title"] for doc in docs] == ["Marquez Release"]
