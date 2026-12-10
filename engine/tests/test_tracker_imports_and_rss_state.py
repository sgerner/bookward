from __future__ import annotations

import asyncio
import json
from pathlib import Path
import uuid

from fastapi.testclient import TestClient
import pytest

from auth_helpers import authenticated_headers
from afterword_engine import database as db_module
from afterword_engine import ingestion, learning as learning_module
from afterword_engine.config import settings
from afterword_engine.database import (
    GOODREADS_RSS_STATE_REPAIR_MIGRATION_VERSION,
    MIGRATIONS,
    connect,
    initialize,
    row,
    rows,
    transaction,
)
from afterword_engine.decision_evidence import (
    build_decision_evidence,
    load_decision_evidence,
    verify_decision_evidence_replay,
)
from afterword_engine.identity import read_metadata_identity_hash
from afterword_engine.ingestion import (
    ExistingReadReconciler,
    import_csv,
    import_goodreads_rss,
    import_goodreads_shelves,
)
from afterword_engine.learning import (
    HISTORICAL_READ_SOURCES,
    _read_time,
    attribute_read_outcomes,
    create_recommendation_run,
    record_event_in_connection,
)
from afterword_engine.main import app
from afterword_engine.overlap_migration import REVERSIBLE_OVERLAP_MIGRATION_VERSION
from afterword_engine.read_dates import read_recency_key
from afterword_engine.scoring import score_all


def _auth_headers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, db_name: str) -> dict[str, str]:
    db_path = tmp_path / db_name
    monkeypatch.setattr(settings, "db", str(db_path))
    monkeypatch.setattr(settings, "backup_dir", str(tmp_path / f"{db_name}-backups"))
    initialize(seed_demo=False)
    return authenticated_headers()


def _seed_discover_candidate(
    con,
    *,
    source_id: int,
    title: str,
    author: str,
    description: str = "Speculative space opera novel about empire and memory.",
    genres: list[str] | None = None,
    isbn13: str | None = None,
    work_id: str = "",
    provider: str = "openlibrary",
    score: float = 88.5,
    status: str = "recommended",
) -> int:
    key = f"{title.casefold()}|{author.casefold()}|{uuid.uuid4().hex[:8]}"
    cand_id = int(
        con.execute(
            "INSERT INTO candidates("
            "source_id, title, author, description, genres, isbn13, score, status, normalized_key"
            ") VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING id",
            (
                source_id,
                title,
                author,
                description,
                json.dumps(genres or ["Science Fiction"]),
                isbn13 or "",
                score,
                status,
                key,
            ),
        ).fetchone()["id"]
    )
    con.execute(
        "INSERT OR IGNORE INTO candidate_sources(candidate_id, source_id, source_url) "
        "VALUES(?, ?, ?)",
        (cand_id, source_id, f"https://example.com/books/{cand_id}"),
    )
    con.execute(
        "UPDATE candidate_quality SET quality_status='accepted', quality_score=0.95, "
        "metadata_confidence=0.95, provider=?, work_id=?, isbn13=?, isbn_verified=? "
        "WHERE candidate_id=?",
        (
            provider,
            work_id,
            isbn13 or "",
            1 if isbn13 else 0,
            cand_id,
        ),
    )
    return cand_id


def _create_discover_run_for_candidates(
    monkeypatch: pytest.MonkeyPatch,
    candidate_ids: list[int],
    *,
    presented_at: str,
) -> str:
    with transaction() as con:
        cand_dicts = []
        for cid in candidate_ids:
            item = dict(
                con.execute(
                    "SELECT c.*, s.name AS source_name, s.weight AS source_weight, "
                    "q.quality_score, q.quality_status, q.metadata_confidence "
                    "FROM candidates c "
                    "JOIN sources s ON s.id = c.source_id "
                    "JOIN candidate_quality q ON q.candidate_id = c.id "
                    "WHERE c.id = ?",
                    (cid,),
                ).fetchone()
            )
            item["genres"] = json.loads(item["genres"] or "[]")
            item["explanation"] = json.loads(item["explanation"] or "[]")
            item["catalog_confidence"] = 0.95
            cand_dicts.append(item)
        evidence = build_decision_evidence(
            con,
            base_pool=cand_dicts,
            personalized_pool=cand_dicts,
            final_pool=cand_dicts,
            interaction_events=[],
            cached_vectors={},
            ranking_metadata={"mode": "baseline", "scope": "installation", "applied": False},
            discovery_slate_metadata={"policy_version": "discovery-slate-v1", "applied": False},
            request_context={"status": "recommended", "limit": 24, "offset": 0},
        )
    orig_utc_now = learning_module.utc_now
    monkeypatch.setattr(learning_module, "utc_now", lambda: presented_at)
    try:
        run_id = create_recommendation_run(
            cand_dicts,
            decision_evidence=evidence,
        )
    finally:
        monkeypatch.setattr(learning_module, "utc_now", orig_utc_now)
    return run_id


def test_unread_calibre_librarything_and_bookwyrm_rows_insert_zero_reads_and_preserve_discover_scores(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _auth_headers(tmp_path, monkeypatch, "tracker-guards.db")

    with transaction() as con:
        src_id = int(
            con.execute(
                "INSERT INTO sources(name, url, kind, enabled) "
                "VALUES('Sci-Fi Feed', 'https://example.com/scifi.xml', 'rss', 1) RETURNING id"
            ).fetchone()["id"]
        )
        # Seed a real completed read and two Discover candidates so score_all computes real Taste scores.
        con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source) "
            "VALUES('Hyperion', 'Dan Simmons', 5.0, '2025-01-10', 'manual_history')"
        )
        cand_scifi = _seed_discover_candidate(
            con,
            source_id=src_id,
            title="Children of Memory",
            author="Adrian Tchaikovsky",
            description="Deep-space colony ship encounters alien intelligence.",
            genres=["Science Fiction"],
        )
        cand_mystery = _seed_discover_candidate(
            con,
            source_id=src_id,
            title="The Thursday Murder Club",
            author="Richard Osman",
            description="Cozy retirement village murder mystery investigation.",
            genres=["Mystery"],
        )

    asyncio.run(score_all())
    baseline_scores = {
        int(item["id"]): float(item["score"])
        for item in rows(
            "SELECT id, score FROM candidates WHERE id IN (?, ?) ORDER BY id",
            (cand_scifi, cand_mystery),
        )
    }

    # 1. Unread Calibre export with metadata ratings (including 10/10 and invalid-if-parsed metadata)
    # on unmarked, #read=false, to-read, and currently-reading rows -> 0 reads inserted, scores unchanged!
    unread_calibre_csv = (
        "id,title,authors,author_sort,isbn,rating,#rating,#read,tags,timestamp,#date_read,uuid\n"
        '1,"Cozy Detective Catalog Item","Richard Osman","Osman, Richard",9781984880987,10,,,"Mystery",2025-02-01,,u-1\n'
        '2,"Queued Space Opera","Alastair Reynolds","Reynolds, Alastair",9780575088894,9,,,"to-read",2025-02-02,,u-2\n'
        '3,"In Progress Thriller","Tana French","French, Tana",9780143113492,8,,false,"currently-reading",2025-02-03,,u-3\n'
        '4,"Abandoned Metadata Book","Some Writer","Writer, Some",,10,,,"dnf",2025-02-04,2025-02-05,u-4\n'
    ).encode("utf-8")
    assert import_csv(unread_calibre_csv) == {"imported": 0, "source": "calibre_csv"}
    assert row("SELECT COUNT(*) count FROM reads WHERE source='calibre_csv'")["count"] == 0
    calibre_shelves = {
        (item["title"], item["shelf"])
        for item in rows("SELECT title, shelf FROM goodreads_shelf_items WHERE source='calibre_csv'")
    }
    assert calibre_shelves == {
        ("Queued Space Opera", "to-read"),
        ("In Progress Thriller", "currently-reading"),
        ("Abandoned Metadata Book", "did-not-finish"),
    }

    asyncio.run(score_all())
    after_unread_calibre_scores = {
        int(item["id"]): float(item["score"])
        for item in rows(
            "SELECT id, score FROM candidates WHERE id IN (?, ?) ORDER BY id",
            (cand_scifi, cand_mystery),
        )
    }
    assert after_unread_calibre_scores == pytest.approx(baseline_scores)

    # 2. Calibre #rating column takes strict precedence over metadata rating when #rating header is present
    # (blank #rating stays unrated NULL rather than falling back to metadata rating=10).
    completed_calibre_csv = (
        "id,title,authors,author_sort,isbn,rating,#rating,#read,tags,timestamp,#date_read,uuid\n"
        '10,"Dated Completion","Ursula K. Le Guin","Le Guin, Ursula K.",,10,6,,"Fiction",2025-02-01,2025-03-01,u-10\n'
        '11,"Unrated Personal Completion","Octavia E. Butler","Butler, Octavia E.",,10,,true,"Science Fiction",2025-02-01,,u-11\n'
        '12,"Tag Completion","Ann Leckie","Leckie, Ann",,8,9,,"read, sci-fi",2025-02-01,,u-12\n'
    ).encode("utf-8")
    assert import_csv(completed_calibre_csv) == {"imported": 3, "source": "calibre_csv"}
    assert row("SELECT rating, read_at FROM reads WHERE title='Dated Completion'") == {
        "rating": 3.0,
        "read_at": "2025-03-01",
    }
    assert row("SELECT rating, read_at FROM reads WHERE title='Unrated Personal Completion'") == {
        "rating": None,
        "read_at": None,
    }
    assert row("SELECT rating FROM reads WHERE title='Tag Completion'")["rating"] == 4.5

    # 3. LibraryThing TSV: unrated/undated "Your library" and empty-collection rows insert 0 reads;
    # completed collection, completed tag, read_at, or positive personal rating import as read.
    unread_librarything_tsv = (
        "Book ID\tTitle\tAuthor (First, Last)\tStars\tCollections\tTags\tDate Read\n"
        "201\tOwned Unread LT\tWriter One\t\tYour library\tfiction\t\n"
        "202\tZero Star Owned LT\tWriter Two\t0\tYour library\t\t\n"
        "203\tEmpty Collection LT\tWriter Three\t\t\t\t\n"
        "204\tWishlist LT\tWriter Four\t\tTo read\t\t\n"
        "205\tReading LT\tWriter Five\t\tCurrently reading\t\t\n"
    ).encode("utf-8")
    assert import_csv(unread_librarything_tsv) == {"imported": 0, "source": "librarything_tsv"}
    assert row("SELECT COUNT(*) count FROM reads WHERE source='librarything_tsv'")["count"] == 0
    lt_shelves = {
        (item["title"], item["shelf"])
        for item in rows("SELECT title, shelf FROM goodreads_shelf_items WHERE source='librarything_tsv'")
    }
    assert lt_shelves == {
        ("Wishlist LT", "to-read"),
        ("Reading LT", "currently-reading"),
    }

    completed_librarything_tsv = (
        "Book ID\tTitle\tAuthor (First, Last)\tStars\tCollections\tTags\tDate Read\n"
        "210\tRated LibraryThing\tWriter Six\t4.5\tYour library\t\t\n"
        "211\tCompleted Collection LT\tWriter Seven\t\tRead but unowned\t\t\n"
        "212\tCompleted Tag LT\tWriter Eight\t\tYour library\tfinished\t\n"
        "213\tDated LibraryThing\tWriter Nine\t\t\t\t2024-09-15\n"
    ).encode("utf-8")
    assert import_csv(completed_librarything_tsv) == {"imported": 4, "source": "librarything_tsv"}

    # 4. BookWyrm CSV: a positive rating or finish date imports a completed read; stopped-only rows do not.
    unread_bookwyrm_csv = (
        "remote_id,title,author_text,shelf_name,rating,finish_dates,stopped_dates\n"
        "https://bw.example/1,Unshelved Undated BW,Author BW1,,4,  ,\n"
        "https://bw.example/2,Stopped With Finish BW,Author BW2,,3,2025-02-14,2025-02-10\n"
        "https://bw.example/3,Stopped Only BW,Author BW3,,,,2025-02-10\n"
    ).encode("utf-8")
    assert import_csv(unread_bookwyrm_csv) == {"imported": 2, "source": "bookwyrm_csv"}
    assert row("SELECT COUNT(*) count FROM reads WHERE source='bookwyrm_csv'")["count"] == 2
    assert row("SELECT rating, read_at FROM reads WHERE title='Unshelved Undated BW'") == {
        "rating": 4.0,
        "read_at": None,
    }
    assert row("SELECT read_at FROM reads WHERE title='Stopped With Finish BW'")["read_at"] == "2025-02-14"

    completed_bookwyrm_csv = (
        "remote_id,title,author_text,shelf_name,rating,finish_dates,stopped_dates\n"
        "https://bw.example/4,Blank Shelf Finished BW,Author BW4,,4.5,2025-02-18,\n"
    ).encode("utf-8")
    assert import_csv(completed_bookwyrm_csv) == {"imported": 1, "source": "bookwyrm_csv"}
    assert row("SELECT rating, read_at FROM reads WHERE title='Blank Shelf Finished BW'") == {
        "rating": 4.5,
        "read_at": "2025-02-18",
    }


def test_goodreads_rss_rfc2822_normalization_sorting_and_historical_attribution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers = _auth_headers(tmp_path, monkeypatch, "goodreads-rss-rfc2822.db")
    assert "goodreads_rss" in HISTORICAL_READ_SOURCES

    # Direct _read_time parity on RFC 2822 midnight vs timestamped values
    midnight_dt, midnight_day = _read_time("Wed, 18 Feb 2021 00:00:00 -0800")
    assert midnight_day is True
    assert midnight_dt is not None and midnight_dt.isoformat() == "2021-02-18T00:00:00+00:00"

    ts_dt, ts_day = _read_time("Thu, 19 Feb 2026 14:30:00 -0800")
    assert ts_day is False
    assert ts_dt is not None and ts_dt.isoformat() == "2026-02-19T22:30:00+00:00"

    with transaction() as con:
        src_id = int(
            con.execute(
                "INSERT INTO sources(name, url, kind, enabled) "
                "VALUES('RSS Test Feed', 'https://example.com/rss.xml', 'rss', 1) RETURNING id"
            ).fetchone()["id"]
        )
        cand_undated = _seed_discover_candidate(
            con, source_id=src_id, title="Undated RSS Match", author="Author One", score=91.0
        )
        cand_pre = _seed_discover_candidate(
            con, source_id=src_id, title="Pre-Impression 2021 RSS", author="Author Two", score=89.0
        )
        cand_post = _seed_discover_candidate(
            con, source_id=src_id, title="Post-Impression 2026 RSS", author="Author Three", score=87.5
        )
        con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source) "
            "VALUES('Old 1995 Classic', 'Author Zero', 4.0, '1995-01-01', 'goodreads_csv')"
        )
    _create_discover_run_for_candidates(
        monkeypatch,
        [cand_undated, cand_pre, cand_post],
        presented_at="2026-02-19T18:00:00+00:00",
    )

    read_rss_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Undated RSS Match</title>
        <author_name>Author One</author_name>
        <user_rating>5</user_rating>
        <user_read_at></user_read_at>
      </item>
      <item>
        <title>Pre-Impression 2021 RSS</title>
        <author_name>Author Two</author_name>
        <user_rating>4</user_rating>
        <user_read_at>Wed, 18 Feb 2021 00:00:00 -0800</user_read_at>
      </item>
      <item>
        <title>Post-Impression 2026 RSS</title>
        <author_name>Author Three</author_name>
        <user_rating>5</user_rating>
        <user_read_at>Thu, 19 Feb 2026 14:30:00 -0800</user_read_at>
      </item>
    </channel></rss>"""

    shelf_rss_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Queued Midnight Shelf</title>
        <author_name>Shelf Author One</author_name>
        <user_date_added>Mon, 10 Mar 2025 00:00:00 -0700</user_date_added>
      </item>
      <item>
        <title>Queued Timestamp Shelf</title>
        <author_name>Shelf Author Two</author_name>
        <user_date_added>Tue, 11 Mar 2025 09:15:00 -0700</user_date_added>
      </item>
    </channel></rss>"""

    async def fake_fetch_bytes(url: str, **kwargs):
        if "shelf=to-read" in url:
            return shelf_rss_xml, "application/rss+xml"
        if "shelf=currently-reading" in url:
            return b"<rss version='2.0'><channel></channel></rss>", "application/rss+xml"
        return read_rss_xml, "application/rss+xml"

    monkeypatch.setattr(ingestion, "fetch_bytes", fake_fetch_bytes)
    rss_url = "https://www.goodreads.com/review/list_rss/12345?key=secret&shelf=read"
    assert asyncio.run(import_goodreads_rss(rss_url)) == 3
    assert asyncio.run(import_goodreads_shelves(rss_url)) == {
        "to-read": 2,
        "currently-reading": 0,
    }

    assert row("SELECT read_at FROM reads WHERE title='Pre-Impression 2021 RSS'")["read_at"] == "2021-02-18"
    assert (
        row("SELECT read_at FROM reads WHERE title='Post-Impression 2026 RSS'")["read_at"]
        == "2026-02-19T22:30:00+00:00"
    )
    assert row("SELECT read_at FROM reads WHERE title='Undated RSS Match'")["read_at"] is None

    shelf_dates = {
        item["title"]: item["added_at"]
        for item in rows("SELECT title, added_at FROM goodreads_shelf_items WHERE source='goodreads_rss'")
    }
    assert shelf_dates == {
        "Queued Midnight Shelf": "2025-03-10",
        "Queued Timestamp Shelf": "2025-03-11T16:15:00+00:00",
    }

    # Undated and pre-impression RSS reads produce zero recommendation_outcomes; only post-impression attributes
    attributed_titles = [
        item["title"]
        for item in rows(
            "SELECT r.title FROM recommendation_outcomes o JOIN reads r ON r.id = o.read_id ORDER BY r.title"
        )
    ]
    assert attributed_titles == ["Post-Impression 2026 RSS"]

    with TestClient(app, headers=headers) as client:
        resp = client.get("/api/reading-history")
        assert resp.status_code == 200
        history_items = resp.json()

    titles_in_order = [item["title"] for item in history_items]
    # Dated reads sort newest-first (2026 > 2021 > 1995), above undated RSS read
    assert titles_in_order == [
        "Post-Impression 2026 RSS",
        "Pre-Impression 2021 RSS",
        "Old 1995 Classic",
        "Undated RSS Match",
    ]
    scores_by_title = {item["title"]: item["rank_score"] for item in history_items}
    assert scores_by_title["Undated RSS Match"] is None
    assert scores_by_title["Pre-Impression 2021 RSS"] is None
    assert scores_by_title["Post-Impression 2026 RSS"] == pytest.approx(87.5)

    # Verify Python read_recency_key order matches SQLite READS_RECENT_ORDER_SQL order
    db_reads = [dict(r) for r in rows("SELECT * FROM reads")]
    python_sorted = [
        item["title"]
        for item in sorted(db_reads, key=lambda r: read_recency_key(r), reverse=True)
    ]
    assert python_sorted == titles_in_order


def test_migration_44_repairs_rfc2822_read_dates_clears_fabricated_rss_outcomes_preserves_evidence_and_is_idempotent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "v42-upgrade.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    monkeypatch.setattr(settings, "backup_dir", str(tmp_path / "v42-backups"))

    full_migrations = list(MIGRATIONS)
    assert full_migrations[-1][0] >= GOODREADS_RSS_STATE_REPAIR_MIGRATION_VERSION == 44
    migrations_through_44 = [
        entry for entry in full_migrations if entry[0] <= GOODREADS_RSS_STATE_REPAIR_MIGRATION_VERSION
    ]
    monkeypatch.setattr(
        db_module,
        "MIGRATIONS",
        [entry for entry in full_migrations if entry[0] <= REVERSIBLE_OVERLAP_MIGRATION_VERSION],
    )
    initialize(seed_demo=False)
    assert [
        item["version"] for item in rows("SELECT version FROM schema_migrations ORDER BY version")
    ] == list(range(1, REVERSIBLE_OVERLAP_MIGRATION_VERSION + 1))

    with transaction() as con:
        src_id = int(
            con.execute(
                "INSERT INTO sources(name, url, kind, enabled) "
                "VALUES('Mig44 Feed', 'https://example.com/mig44.xml', 'rss', 1) RETURNING id"
            ).fetchone()["id"]
        )
        cand_pre_midnight = _seed_discover_candidate(
            con, source_id=src_id, title="Pre Midnight Book", author="Writer A", score=92.0
        )
        cand_pre_ts = _seed_discover_candidate(
            con, source_id=src_id, title="Pre Timestamp Book", author="Writer B", score=90.0
        )
        cand_undated = _seed_discover_candidate(
            con, source_id=src_id, title="Undated RSS Book", author="Writer C", score=88.0
        )
        cand_valid_post = _seed_discover_candidate(
            con, source_id=src_id, title="Genuine Post RSS Book", author="Writer D", score=86.0
        )
    run_id = _create_discover_run_for_candidates(
        monkeypatch,
        [cand_pre_midnight, cand_pre_ts, cand_undated, cand_valid_post],
        presented_at="2026-01-10T10:00:00+00:00",
    )
    with transaction() as con:

        # Insert v42 legacy Goodreads RSS reads (RFC 2822 midnight, RFC 2822 timestamp, undated, and genuine post-impression)
        r_pre_mid = int(
            con.execute(
                "INSERT INTO reads(title, author, rating, read_at, isbn, openlibrary_work_id, "
                "openlibrary_lookup_attempted_at, source, created_at) "
                "VALUES('Pre Midnight Book', 'Writer A', 5.0, 'Wed, 15 Jan 2020 00:00:00 -0800', "
                "'9780441172719', '/works/OL100W', '2026-01-12T00:00:00+00:00', "
                "'goodreads_rss', '2026-01-12 02:00:00') RETURNING id"
            ).fetchone()["id"]
        )
        seeded_mid = dict(con.execute("SELECT * FROM reads WHERE id=?", (r_pre_mid,)).fetchone())
        con.execute(
            "INSERT INTO read_metadata("
            "read_id, verified_work_id, identity_provider, identity_provider_id, "
            "identity_evidence, metadata_provenance, identity_hash, description, "
            "description_kind, genres, metadata_checked_at"
            ") VALUES(?, '/works/OL100W', 'openlibrary', '9780441172719', '{}', '{}', ?, "
            "'Preserved synopsis.', 'work_description', '[\"Sci-Fi\"]', '2026-01-12T00:00:00+00:00')",
            (r_pre_mid, read_metadata_identity_hash(seeded_mid)),
        )
        con.execute(
            "INSERT INTO metadata_field_provenance("
            "entity_type, entity_id, field, provider, provider_id, confidence"
            ") VALUES('read', ?, 'description', 'openlibrary', '/works/OL100W', 0.95)",
            (r_pre_mid,),
        )

        r_pre_ts = int(
            con.execute(
                "INSERT INTO reads(title, author, rating, read_at, source, created_at) "
                "VALUES('Pre Timestamp Book', 'Writer B', 4.0, 'Wed, 15 Jan 2020 14:30:00 -0800', "
                "'goodreads_rss', '2026-01-12 02:00:00') RETURNING id"
            ).fetchone()["id"]
        )
        r_undated = int(
            con.execute(
                "INSERT INTO reads(title, author, rating, read_at, source, created_at) "
                "VALUES('Undated RSS Book', 'Writer C', 5.0, NULL, "
                "'goodreads_rss', '2026-01-12 02:00:00') RETURNING id"
            ).fetchone()["id"]
        )
        r_valid_post = int(
            con.execute(
                "INSERT INTO reads(title, author, rating, read_at, source, created_at) "
                "VALUES('Genuine Post RSS Book', 'Writer D', 5.0, 'Thu, 12 Feb 2026 15:45:00 -0800', "
                "'goodreads_rss', '2026-02-13 02:00:00') RETURNING id"
            ).fetchone()["id"]
        )

        # Simulate v42 fabricated outcomes (created via created_at fallback when RFC 2822 & undated fell through)
        for rid, cid, occ in (
            (r_pre_mid, cand_pre_midnight, "Wed, 15 Jan 2020 00:00:00 -0800"),
            (r_pre_ts, cand_pre_ts, "Wed, 15 Jan 2020 14:30:00 -0800"),
            (r_undated, cand_undated, "2026-01-12 02:00:00"),
            (r_valid_post, cand_valid_post, "Thu, 12 Feb 2026 15:45:00 -0800"),
        ):
            record_event_in_connection(
                con,
                event_key=f"read:{rid:08d}",
                candidate_id=cid,
                event_type="read",
                run_id=run_id,
                value=5.0 if rid != r_pre_ts else 4.0,
                source="read_import",
                metadata={"read_source": "goodreads_rss", "time_precision": "timestamp"},
                occurred_at=occ,
                label=1.0 if rid != r_pre_ts else 0.875,
                label_kind="rating_positive",
                confidence=1.0 if rid != r_pre_ts else 0.85,
                read_id=rid,
            )

        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf, source, title, author, added_at) "
            "VALUES('to-read', 'goodreads_rss', 'Shelf RFC Book', 'Writer E', 'Mon, 10 Mar 2025 00:00:00 -0700')"
        )

    assert row("SELECT COUNT(*) count FROM recommendation_outcomes")["count"] == 4
    pre_evidence_events_count = row("SELECT COUNT(*) count FROM recommendation_evidence_events")["count"]
    pre_evidence_outcomes_count = row("SELECT COUNT(*) count FROM recommendation_evidence_outcomes")["count"]
    assert pre_evidence_events_count == 4
    assert pre_evidence_outcomes_count == 4
    assert row("SELECT COUNT(*) count FROM jobs WHERE kind='score'")["count"] == 0

    # Upgrade v42 -> v44 (the outcome evidence index is migration 43).
    monkeypatch.setattr(db_module, "MIGRATIONS", migrations_through_44)
    initialize(seed_demo=False)

    assert [
        item["version"] for item in rows("SELECT version FROM schema_migrations ORDER BY version")
    ] == list(range(1, GOODREADS_RSS_STATE_REPAIR_MIGRATION_VERSION + 1))

    # Stored RFC 2822 dates converted to ISO-8601
    assert row("SELECT read_at FROM reads WHERE id=?", (r_pre_mid,))["read_at"] == "2020-01-15"
    assert (
        row("SELECT read_at FROM reads WHERE id=?", (r_pre_ts,))["read_at"]
        == "2020-01-15T22:30:00+00:00"
    )
    assert row("SELECT read_at FROM reads WHERE id=?", (r_undated,))["read_at"] is None
    assert (
        row("SELECT read_at FROM reads WHERE id=?", (r_valid_post,))["read_at"]
        == "2026-02-12T23:45:00+00:00"
    )
    assert (
        row("SELECT added_at FROM goodreads_shelf_items WHERE title='Shelf RFC Book'")["added_at"]
        == "2025-03-10"
    )

    # Updating read_at did not trigger read_metadata_clear_on_source_identity_change
    assert row("SELECT openlibrary_work_id FROM reads WHERE id=?", (r_pre_mid,))[
        "openlibrary_work_id"
    ] == "/works/OL100W"
    assert row("SELECT COUNT(*) count FROM read_metadata WHERE read_id=?", (r_pre_mid,))["count"] == 1
    assert (
        row(
            "SELECT COUNT(*) count FROM metadata_field_provenance "
            "WHERE entity_type='read' AND entity_id=?",
            (r_pre_mid,),
        )["count"]
        == 1
    )

    # Fabricated pre-impression and undated goodreads_rss outcomes cleared; genuine post-impression kept
    surviving_outcomes = rows("SELECT read_id, label_kind FROM recommendation_outcomes")
    assert [int(item["read_id"]) for item in surviving_outcomes] == [r_valid_post]

    # Append-only evidence rows preserved while replay sees only the surviving valid outcome
    after_evidence_events_count = row("SELECT COUNT(*) count FROM recommendation_evidence_events")["count"]
    after_evidence_outcomes_count = row("SELECT COUNT(*) count FROM recommendation_evidence_outcomes")["count"]
    assert after_evidence_events_count >= pre_evidence_events_count + 3
    assert after_evidence_outcomes_count >= pre_evidence_outcomes_count
    with connect() as con:
        replayed = load_decision_evidence(con, run_id)
        assert replayed is not None
        assert [int(item["candidate_id"]) for item in replayed["outcomes"]] == [cand_valid_post]
        assert verify_decision_evidence_replay(replayed)["matches_archived"] is True

    # Exactly one score job queued
    score_jobs = rows("SELECT id, status FROM jobs WHERE kind='score'")
    assert len(score_jobs) == 1
    assert score_jobs[0]["status"] == "queued"

    # Idempotency: mark the queued job done and re-run initialize + migration 44 helper directly
    with transaction() as con:
        con.execute("UPDATE jobs SET status='done' WHERE kind='score'")
    initialize(seed_demo=False)
    with transaction() as con:
        db_module._repair_goodreads_rss_state_migration(con)
    assert row("SELECT COUNT(*) count FROM jobs WHERE kind='score' AND status='queued'")["count"] == 0
    assert row("SELECT COUNT(*) count FROM recommendation_evidence_events")["count"] == after_evidence_events_count


def test_openlibrary_work_ids_persist_across_csv_imports_reconcile_variants_and_survive_isbn_updates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _auth_headers(tmp_path, monkeypatch, "openlibrary-work-ids.db")

    with transaction() as con:
        src_id = int(
            con.execute(
                "INSERT INTO sources(name, url, kind, enabled) "
                "VALUES('Catalog Feed', 'https://example.com/catalog.xml', 'rss', 1) RETURNING id"
            ).fetchone()["id"]
        )
        # ISBN-less Discover variants with distinct translated/subtitled titles linked ONLY via /works/OL...W
        cand_ol = _seed_discover_candidate(
            con,
            source_id=src_id,
            title="La Main gauche de la nuit",
            author="Ursula K. Le Guin",
            work_id="/works/OL45804W",
            score=91.5,
        )
        cand_bw = _seed_discover_candidate(
            con,
            source_id=src_id,
            title="Les Dépossédés",
            author="Ursula K. Le Guin",
            work_id="/works/OL45812W",
            score=89.0,
        )
        cand_or = _seed_discover_candidate(
            con,
            source_id=src_id,
            title="Station Eleven: Collector's Omnibus",
            author="Emily St. John Mandel",
            work_id="/works/OL16805660W",
            score=93.0,
        )
        cand_edition_only = _seed_discover_candidate(
            con,
            source_id=src_id,
            title="Unmatched Edition Key Candidate",
            author="Distinct Author",
            work_id="/works/OL7353617W",
            score=84.0,
        )
    _create_discover_run_for_candidates(
        monkeypatch,
        [cand_ol, cand_bw, cand_or, cand_edition_only],
        presented_at="2025-01-05T10:00:00+00:00",
    )
    with transaction() as con:
        con.execute("UPDATE candidates SET status='saved' WHERE id=?", (cand_or,))

    # 1. OpenLibrary CSV (ISBN-less): Work ID OL...W -> /works/OL...W on reads & shelf items; OL...M rejected
    openlibrary_csv = (
        "Work ID,Title,Authors,Edition ID,ISBN,Bookshelf,My Ratings,RatingsDate\n"
        'OL45804W,"The Left Hand of Darkness",Ursula K. Le Guin,OL7353617M,,Already Read,5,2025-02-10\n'
        'OL99999W,"Queued OL Work",Another Writer,OL1111111M,,Want to Read,0,2025-02-11\n'
        'OL7353617M,"Edition Token In Work Column",Distinct Author,OL7353617M,,Already Read,4,2025-02-12\n'
    ).encode("utf-8")
    assert import_csv(openlibrary_csv) == {"imported": 2, "source": "openlibrary_csv"}
    assert (
        row("SELECT openlibrary_work_id FROM reads WHERE title='The Left Hand of Darkness'")[
            "openlibrary_work_id"
        ]
        == "/works/OL45804W"
    )
    assert (
        row("SELECT openlibrary_work_id FROM reads WHERE title='Edition Token In Work Column'")[
            "openlibrary_work_id"
        ]
        == ""
    )
    assert (
        row("SELECT openlibrary_work_id FROM goodreads_shelf_items WHERE title='Queued OL Work'")[
            "openlibrary_work_id"
        ]
        == "/works/OL99999W"
    )

    # 2. BookWyrm CSV (ISBN-less): openlibrary_key (/works/OL...W and URL) on reads & shelves; /books/OL...M rejected
    bookwyrm_csv = (
        "remote_id,title,author_text,openlibrary_key,shelf_name,rating,finish_dates\n"
        "https://bw.example/10,The Dispossessed,Ursula K. Le Guin,/works/OL45812W,Read,4.5,2025-02-15\n"
        "https://bw.example/11,BookWyrm ToRead,Queue Author,https://openlibrary.org/works/OL88888W,To Read,,\n"
        "https://bw.example/12,BookWyrm Edition Only,Other Author,/books/OL55555M,To Read,,\n"
    ).encode("utf-8")
    assert import_csv(bookwyrm_csv) == {"imported": 1, "source": "bookwyrm_csv"}
    assert (
        row("SELECT openlibrary_work_id FROM reads WHERE title='The Dispossessed'")[
            "openlibrary_work_id"
        ]
        == "/works/OL45812W"
    )
    assert (
        row("SELECT openlibrary_work_id FROM goodreads_shelf_items WHERE title='BookWyrm ToRead'")[
            "openlibrary_work_id"
        ]
        == "/works/OL88888W"
    )
    assert (
        row("SELECT openlibrary_work_id FROM goodreads_shelf_items WHERE title='BookWyrm Edition Only'")[
            "openlibrary_work_id"
        ]
        is None
    )

    # 3. OpenReads CSV (ISBN-less): olid OL...W on reads & shelves; promotes matching shelf variant and shortlist
    openreads_shelf_csv = (
        "title,author,isbn,olid,status,rating,finish_date\n"
        '"Station Eleven (French Trade)",Emily St. John Mandel,,OL16805660W,2,,\n'
    ).encode("utf-8")
    assert import_csv(openreads_shelf_csv) == {"imported": 0, "source": "openreads_csv"}
    assert (
        row(
            "SELECT openlibrary_work_id FROM goodreads_shelf_items "
            "WHERE title='Station Eleven (French Trade)'"
        )["openlibrary_work_id"]
        == "/works/OL16805660W"
    )

    openreads_read_csv = (
        "title,author,isbn,olid,status,rating,finish_date\n"
        '"Station Eleven",Emily St. John Mandel,,OL16805660W,0,5,2025-02-20\n'
    ).encode("utf-8")
    assert import_csv(openreads_read_csv) == {"imported": 1, "source": "openreads_csv"}
    assert (
        row("SELECT openlibrary_work_id FROM reads WHERE title='Station Eleven'")[
            "openlibrary_work_id"
        ]
        == "/works/OL16805660W"
    )
    # Matching ISBN-less shelf variant was promoted/deleted via /works/OL16805660W
    assert (
        row(
            "SELECT COUNT(*) count FROM goodreads_shelf_items "
            "WHERE title='Station Eleven (French Trade)'"
        )["count"]
        == 0
    )

    # Matching Discover variants moved to hidden / read, edition-only non-match stayed recommended,
    # and all 3 prior Discover impressions were attributed!
    assert row("SELECT status FROM candidates WHERE id=?", (cand_ol,))["status"] == "hidden"
    assert row("SELECT status FROM candidates WHERE id=?", (cand_bw,))["status"] == "hidden"
    assert row("SELECT status FROM candidates WHERE id=?", (cand_or,))["status"] == "read"
    assert row("SELECT status FROM candidates WHERE id=?", (cand_edition_only,))["status"] == "recommended"
    attributed_cand_ids = {
        int(item["candidate_id"])
        for item in rows(
            "SELECT i.candidate_id FROM recommendation_outcomes o "
            "JOIN recommendation_impressions i ON i.id = o.impression_id"
        )
    }
    assert attributed_cand_ids == {cand_ol, cand_bw, cand_or}

    # 4. Trigger ordering guard: updating isbn in ExistingReadReconciler.upsert_import_batch
    # clears stale read_metadata via read_metadata_clear_on_source_identity_change and THEN
    # applies incoming openlibrary_work_id so /works/OL...W is preserved!
    left_hand_id = int(
        row("SELECT id FROM reads WHERE title='The Left Hand of Darkness'")["id"]
    )
    # Filling previously NULL isbn via CSV re-import while carrying Work ID OL45804W
    openlibrary_with_isbn_csv = (
        "Work ID,Title,Authors,ISBN,Bookshelf,My Ratings,RatingsDate\n"
        'OL45804W,"The Left Hand of Darkness",Ursula K. Le Guin,0441478123,Already Read,5,2025-02-10\n'
    ).encode("utf-8")
    assert import_csv(openlibrary_with_isbn_csv) == {"imported": 1, "source": "openlibrary_csv"}
    updated_left_hand = row(
        "SELECT isbn, openlibrary_work_id, openlibrary_lookup_attempted_at FROM reads WHERE id=?",
        (left_hand_id,),
    )
    assert updated_left_hand["isbn"] == "9780441478125"
    assert updated_left_hand["openlibrary_work_id"] == "/works/OL45804W"
    assert updated_left_hand["openlibrary_lookup_attempted_at"] is not None

    # Also verify explicit allow_isbn_update=True replacing an existing ISBN alongside incoming OL...W
    with transaction() as con:
        seeded_lh = dict(con.execute("SELECT * FROM reads WHERE id=?", (left_hand_id,)).fetchone())
        con.execute(
            "INSERT INTO read_metadata("
            "read_id, verified_work_id, identity_provider, identity_provider_id, "
            "identity_evidence, metadata_provenance, identity_hash, description"
            ") VALUES(?, '/works/OL45804W', 'openlibrary', '9780441478125', '{}', '{}', ?, 'Old desc')",
            (left_hand_id, read_metadata_identity_hash(seeded_lh)),
        )
        reconciler = ExistingReadReconciler(con)
        reconciler.upsert_import_batch(
            [
                (
                    "The Left Hand of Darkness",
                    "Ursula K. Le Guin",
                    "",
                    5.0,
                    "2025-02-10",
                    "9780441007318",
                    "openlibrary_csv",
                    True,
                    "OL45804W",
                )
            ]
        )
    replaced_left_hand = row(
        "SELECT isbn, openlibrary_work_id FROM reads WHERE id=?",
        (left_hand_id,),
    )
    assert replaced_left_hand == {
        "isbn": "9780441007318",
        "openlibrary_work_id": "/works/OL45804W",
    }
    assert row("SELECT COUNT(*) count FROM read_metadata WHERE read_id=?", (left_hand_id,))["count"] == 0


def test_openreads_calibre_and_goodreads_exports_with_status_and_date_added_avoid_hardcover_hijack(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _auth_headers(tmp_path, monkeypatch, "csv-precedence-regression.db")

    # 1. OpenReads export with date_added and numeric status values (0..3)
    openreads_csv = (
        "title,author,olid,status,rating,finish_date,date_added\n"
        '"The Lathe of Heaven",Ursula K. Le Guin,OL59863W,0,4.5,2025-01-12,2025-01-01\n'
        '"Unrated OpenReads",Octavia E. Butler,OL100001W,0,,2025-01-18,2025-01-05\n'
        '"Reading OpenReads",Ann Leckie,OL100002W,1,,,2025-01-20\n'
        '"Queued OpenReads",Becky Chambers,OL100003W,2,,,2025-01-21\n'
        '"Abandoned OpenReads",Other Author,OL100004W,3,2.0,,2025-01-22\n'
    ).encode("utf-8")
    assert import_csv(openreads_csv, include_shelves=True) == {
        "imported": 2,
        "source": "openreads_csv",
        "shelves": {"to-read": 1, "currently-reading": 1, "did-not-finish": 1},
    }
    assert row("SELECT COUNT(*) count FROM reads WHERE title='Abandoned OpenReads'")["count"] == 0
    assert row("SELECT rating, read_at, source FROM reads WHERE title='Unrated OpenReads'") == {
        "rating": None,
        "read_at": "2025-01-18",
        "source": "openreads_csv",
    }

    # 2. Custom Calibre export without CALIBRE_EXCLUSIVE_HEADERS, with status and date_added
    calibre_csv = (
        "title,authors,rating,formats,identifiers,#date_read,status,date_added\n"
        '"Embassytown",China Mieville,8,epub,isbn:9780345524492,2025-02-05,read,2025-02-01\n'
        '"Perdido Street Station",China Mieville,4,epub,isbn:9780345443021,2025-02-12,read,2025-02-02\n'
    ).encode("utf-8")
    assert import_csv(calibre_csv, include_shelves=True) == {
        "imported": 2,
        "source": "calibre_csv",
        "shelves": {"to-read": 0, "currently-reading": 0, "did-not-finish": 0},
    }
    assert row("SELECT rating, read_at, source FROM reads WHERE title='Embassytown'") == {
        "rating": 4.0,
        "read_at": "2025-02-05",
        "source": "calibre_csv",
    }
    assert row("SELECT rating, read_at, source FROM reads WHERE title='Perdido Street Station'") == {
        "rating": 2.0,
        "read_at": "2025-02-12",
        "source": "calibre_csv",
    }

    # 3. Goodreads export with Date Added and an extra Status column
    goodreads_csv = (
        "Book Id,Title,Author,ISBN13,My Rating,Date Read,Date Added,Exclusive Shelf,Status\n"
        '101,"Ancillary Justice",Ann Leckie,="9780316246620",5,2025/03/01,2025/02/15,read,owned\n'
        '102,"Ancillary Sword",Ann Leckie,="9780316246651",0,,2025/03/02,to-read,wishlist\n'
    ).encode("utf-8")
    assert import_csv(goodreads_csv, include_shelves=True) == {
        "imported": 1,
        "source": "goodreads_csv",
        "shelves": {"to-read": 1, "currently-reading": 0, "did-not-finish": 0},
    }
    assert row("SELECT rating, read_at, source FROM reads WHERE title='Ancillary Justice'") == {
        "rating": 5.0,
        "read_at": "2025/03/01",
        "source": "goodreads_csv",
    }
    assert row(
        "SELECT shelf, added_at, source FROM goodreads_shelf_items WHERE title='Ancillary Sword'"
    ) == {
        "shelf": "to-read",
        "added_at": "2025/03/02",
        "source": "goodreads_csv",
    }

