import asyncio
import json
import sqlite3
from pathlib import Path

import httpx
import numpy as np
import pytest
import respx
from fastapi.testclient import TestClient

from auth_helpers import authenticated_headers

from afterword_engine import profiles
from afterword_engine.associations import Association, persist_associations
from afterword_engine.config import settings
from afterword_engine.database import (
    CANDIDATE_USER_LINK_RETENTION_REFS,
    MIGRATIONS,
    candidate_without_user_links_sql,
    connect,
    demote_orphaned_recommended_candidates,
    initialize,
    normalize_key,
    recompute_candidate_sources,
    row,
    rows,
    transaction,
)
from afterword_engine.digest import _candidate_rows, digest_config
from afterword_engine.ingestion import refresh_read_work_identities, scan_source
from afterword_engine.main import app, toggle_source
from afterword_engine.quality import (
    QUALITY_VERSION,
    _dedupe_and_hide,
    candidate_quality_audit_candidates,
)
from afterword_engine.scoring import score_all


class FakeEmbedder:
    name = "fake"
    model = "fake-v1"

    async def embed(self, texts: list[str]) -> np.ndarray:
        vectors = []
        for text in texts:
            seed = sum(ord(ch) for ch in text) % 97
            vec = np.array(
                [1.0, (seed + 1) / 100.0, ((seed * 3) % 89 + 1) / 100.0, 0.5],
                dtype=np.float32,
            )
            vec /= np.linalg.norm(vec)
            vectors.append(vec)
        return np.vstack(vectors) if vectors else np.zeros((0, 4), dtype=np.float32)


@pytest.fixture()
def database(tmp_path: Path):
    settings.db = str(tmp_path / "candidate-sources.db")
    initialize(seed_demo=False)
    profiles.initialize_auth()
    return settings.db


def test_migration_backfills_candidate_sources_handles_null_and_dangling_sources_and_is_idempotent(
    tmp_path: Path,
):
    db_path = tmp_path / "upgrade-v28.db"
    settings.db = str(db_path)

    with sqlite3.connect(db_path) as con:
        con.execute("PRAGMA foreign_keys=ON")
        con.execute(
            "CREATE TABLE schema_migrations ("
            "version INTEGER PRIMARY KEY, "
            "applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
        )
        for version, script in MIGRATIONS:
            if version >= 29:
                break
            con.executescript(script)
            con.execute("INSERT INTO schema_migrations(version) VALUES(?)", (version,))

        disabled_sid = con.execute(
            "INSERT INTO sources(name,url,enabled,weight) VALUES(?,?,0,1.5) RETURNING id",
            ("Disabled Feed", "https://example.com/disabled"),
        ).fetchone()[0]
        enabled_sid = con.execute(
            "INSERT INTO sources(name,url,enabled,weight) VALUES(?,?,1,1.0) RETURNING id",
            ("Enabled Feed", "https://example.com/enabled"),
        ).fetchone()[0]
        assoc_sid = con.execute(
            "INSERT INTO sources(name,url,kind,enabled) VALUES(?,?,?,0) RETURNING id",
            ("Association · openlibrary_lists", "association://openlibrary_lists", "association"),
        ).fetchone()[0]
        read_id = con.execute(
            "INSERT INTO reads(title,author,rating,source) VALUES(?,?,5,'manual') RETURNING id",
            ("Seed Book", "Seed Author"),
        ).fetchone()[0]

        unchanged_cid = con.execute(
            "INSERT INTO candidates(title,author,source_url,source_id,status,normalized_key,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?) RETURNING id",
            (
                "Single Source Candidate",
                "Ada Writer",
                "https://example.com/disabled/work",
                disabled_sid,
                "new",
                "single source candidate ada writer",
                "2026-01-02 03:04:05",
                "2026-01-05 06:07:08",
            ),
        ).fetchone()[0]

        rejected_duplicate_cid = con.execute(
            "INSERT INTO candidates(title,author,source_url,source_id,status,normalized_key) "
            "VALUES(?,?,?,?,?,?) RETURNING id",
            (
                "Previously Rejected Duplicate",
                "Ada Writer",
                "https://example.com/enabled/dup",
                enabled_sid,
                "rejected",
                "previously rejected duplicate ada writer",
            ),
        ).fetchone()[0]
        con.execute(
            "UPDATE candidate_quality SET quality_status='rejected',quality_score=0.82,"
            "flags_json='[\"duplicate_identity\"]',provider='openlibrary',work_id='/works/OLMIG1' "
            "WHERE candidate_id=?",
            (rejected_duplicate_cid,),
        )

        cascade_cid = con.execute(
            "INSERT INTO candidates(title,author,source_url,source_id,status,normalized_key) "
            "VALUES(?,?,?,?,?,?) RETURNING id",
            (
                "Cascade Probe",
                "Temp Author",
                "https://example.com/enabled/cascade",
                enabled_sid,
                "new",
                "cascade probe temp author",
            ),
        ).fetchone()[0]
        con.execute(
            "INSERT INTO association_evidence("
            "provider,seed_read_id,candidate_id,external_id,source_url,fetched_at"
            ") VALUES(?,?,?,?,?,?)",
            (
                "openlibrary_lists",
                read_id,
                cascade_cid,
                "/works/OLCASCADE",
                "https://openlibrary.org/works/OLCASCADE",
                "2026-02-01 00:00:00",
            ),
        )

        null_unlinked_cid = con.execute(
            "INSERT INTO candidates(title,author,source_url,source_id,status,normalized_key,updated_at) "
            "VALUES(?,?,?,NULL,'saved',?,?) RETURNING id",
            (
                "Null Source Unlinked",
                "Null Author",
                "https://example.com/null-unlinked",
                "null source unlinked null author",
                "2026-01-09 00:00:00",
            ),
        ).fetchone()[0]

        null_with_assoc_cid = con.execute(
            "INSERT INTO candidates(title,author,source_url,source_id,status,normalized_key) "
            "VALUES(?,?,?,NULL,'new',?) RETURNING id",
            (
                "Null Source With Assoc",
                "Null Author",
                "https://example.com/null-assoc",
                "null source with assoc null author",
            ),
        ).fetchone()[0]
        con.execute(
            "INSERT INTO association_evidence("
            "provider,seed_read_id,candidate_id,external_id,source_url,fetched_at"
            ") VALUES(?,?,?,?,?,?)",
            (
                "openlibrary_lists",
                read_id,
                null_with_assoc_cid,
                "/works/OLNULLASSOC",
                "https://openlibrary.org/works/OLNULLASSOC",
                "2026-02-02 00:00:00",
            ),
        )

        con.commit()
        con.execute("PRAGMA foreign_keys=OFF")
        dangling_unlinked_cid = con.execute(
            "INSERT INTO candidates(title,author,source_url,source_id,status,normalized_key) "
            "VALUES(?,?,?,?,?,?) RETURNING id",
            (
                "Dangling Source Unlinked",
                "Ghost Author",
                "https://example.com/dangling-1",
                999999,
                "saved",
                "dangling source unlinked ghost author",
            ),
        ).fetchone()[0]
        dangling_with_assoc_cid = con.execute(
            "INSERT INTO candidates(title,author,source_url,source_id,status,normalized_key) "
            "VALUES(?,?,?,?,?,?) RETURNING id",
            (
                "Dangling Source With Assoc",
                "Ghost Author",
                "https://example.com/dangling-2",
                999998,
                "new",
                "dangling source with assoc ghost author",
            ),
        ).fetchone()[0]
        con.commit()
        con.execute("PRAGMA foreign_keys=ON")
        con.execute(
            "INSERT INTO association_evidence("
            "provider,seed_read_id,candidate_id,external_id,source_url,fetched_at"
            ") VALUES(?,?,?,?,?,?)",
            (
                "openlibrary_lists",
                read_id,
                dangling_with_assoc_cid,
                "/works/OLDANGLING",
                "https://openlibrary.org/works/OLDANGLING",
                "2026-02-03 00:00:00",
            ),
        )

    initialize(seed_demo=False)

    assert {item["version"] for item in rows("SELECT version FROM schema_migrations")} >= {29}
    assert {
        int(item["source_id"])
        for item in rows(
            "SELECT source_id FROM candidate_sources WHERE candidate_id=?",
            (cascade_cid,),
        )
    } == {enabled_sid, assoc_sid}
    assert row("SELECT source_id FROM candidates WHERE id=?", (cascade_cid,))["source_id"] == enabled_sid
    unchanged_membership = row(
        "SELECT * FROM candidate_sources WHERE candidate_id=? AND source_id=?",
        (unchanged_cid, disabled_sid),
    )
    assert unchanged_membership is not None
    assert unchanged_membership["source_url"] == "https://example.com/disabled/work"
    assert unchanged_membership["first_seen_at"] == "2026-01-02 03:04:05"
    assert unchanged_membership["last_seen_at"] == "2026-01-05 06:07:08"
    assert (
        row("SELECT updated_at FROM candidates WHERE id=?", (unchanged_cid,))["updated_at"]
        == "2026-01-05 06:07:08"
    )

    # Migration 36/42 recovers previously catalog-verified duplicate_identity candidates
    # into 'new' when unscored (score <= 0) so they await scoring before entering Discover.
    assert (
        row("SELECT status FROM candidates WHERE id=?", (rejected_duplicate_cid,))["status"]
        == "new"
    )
    assert row(
        "SELECT quality_status,flags_json FROM candidate_quality WHERE candidate_id=?",
        (rejected_duplicate_cid,),
    ) == {"quality_status": "accepted", "flags_json": "[]"}

    # NULL source_id and dangling source_id backfill cases obey the strict membership invariant.
    assert rows("SELECT * FROM candidate_sources WHERE candidate_id=?", (null_unlinked_cid,)) == []
    assert row("SELECT source_id,updated_at FROM candidates WHERE id=?", (null_unlinked_cid,)) == {
        "source_id": None,
        "updated_at": "2026-01-09 00:00:00",
    }

    assert [
        int(item["source_id"])
        for item in rows(
            "SELECT source_id FROM candidate_sources WHERE candidate_id=?",
            (null_with_assoc_cid,),
        )
    ] == [assoc_sid]
    assert (
        row("SELECT source_id FROM candidates WHERE id=?", (null_with_assoc_cid,))["source_id"]
        == assoc_sid
    )

    assert rows("SELECT * FROM candidate_sources WHERE candidate_id=?", (dangling_unlinked_cid,)) == []
    assert (
        row("SELECT source_id FROM candidates WHERE id=?", (dangling_unlinked_cid,))["source_id"]
        is None
    )

    assert [
        int(item["source_id"])
        for item in rows(
            "SELECT source_id FROM candidate_sources WHERE candidate_id=?",
            (dangling_with_assoc_cid,),
        )
    ] == [assoc_sid]
    assert (
        row("SELECT source_id FROM candidates WHERE id=?", (dangling_with_assoc_cid,))["source_id"]
        == assoc_sid
    )

    # Second initialize() call is strictly idempotent.
    before_candidates = rows("SELECT id,source_id,status,updated_at FROM candidates ORDER BY id")
    before_memberships = rows(
        "SELECT candidate_id,source_id,source_url,first_seen_at,last_seen_at "
        "FROM candidate_sources ORDER BY candidate_id,source_id"
    )
    before_migrations = rows("SELECT version,applied_at FROM schema_migrations ORDER BY version")

    initialize(seed_demo=False)

    assert (
        rows("SELECT id,source_id,status,updated_at FROM candidates ORDER BY id")
        == before_candidates
    )
    assert (
        rows(
            "SELECT candidate_id,source_id,source_url,first_seen_at,last_seen_at "
            "FROM candidate_sources ORDER BY candidate_id,source_id"
        )
        == before_memberships
    )
    assert (
        rows("SELECT version,applied_at FROM schema_migrations ORDER BY version")
        == before_migrations
    )

    # ON DELETE CASCADE removes memberships when a candidate row is deleted.
    with transaction() as con:
        con.execute("DELETE FROM candidates WHERE id=?", (cascade_cid,))
    assert rows("SELECT * FROM candidate_sources WHERE candidate_id=?", (cascade_cid,)) == []


def test_triggers_prevent_membership_accumulation_and_sync_source_updates(database):
    with transaction() as con:
        s1 = con.execute(
            "INSERT INTO sources(name,url,enabled,weight) VALUES('S1','https://example.com/s1',1,2.0) RETURNING id"
        ).fetchone()[0]
        s2 = con.execute(
            "INSERT INTO sources(name,url,enabled,weight) VALUES('S2','https://example.com/s2',1,1.5) RETURNING id"
        ).fetchone()[0]
        s3 = con.execute(
            "INSERT INTO sources(name,url,enabled,weight) VALUES('S3','https://example.com/s3',1,2.5) RETURNING id"
        ).fetchone()[0]
        s4 = con.execute(
            "INSERT INTO sources(name,url,enabled,weight) VALUES('S4','https://example.com/s4',1,3.0) RETURNING id"
        ).fetchone()[0]
        s_low = con.execute(
            "INSERT INTO sources(name,url,enabled,weight) VALUES('SLow','https://example.com/slow',1,1.0) RETURNING id"
        ).fetchone()[0]

        cid = con.execute(
            "INSERT INTO candidates(title,author,source_url,source_id,status,normalized_key) "
            "VALUES('Trigger Book','Writer','https://example.com/s1/book',?,'new','trigger book writer') RETURNING id",
            (s1,),
        ).fetchone()[0]
        con.execute(
            "INSERT INTO candidate_sources(candidate_id,source_id,source_url) VALUES(?,?,?)",
            (cid, s2, "https://example.com/s2/book"),
        )

    assert {
        int(item["source_id"])
        for item in rows("SELECT source_id FROM candidate_sources WHERE candidate_id=?", (cid,))
    } == {s1, s2}

    # Reassigning source_id via direct SQL when multiple memberships exist replaces OLD.source_id
    # rather than accumulating stale memberships.
    with transaction() as con:
        con.execute("UPDATE candidates SET source_id=? WHERE id=?", (s3, cid))
    assert {
        int(item["source_id"])
        for item in rows("SELECT source_id FROM candidate_sources WHERE candidate_id=?", (cid,))
    } == {s2, s3}
    assert row("SELECT source_id FROM candidates WHERE id=?", (cid,))["source_id"] == s3

    with transaction() as con:
        con.execute("UPDATE candidates SET source_id=? WHERE id=?", (s4, cid))
    assert {
        int(item["source_id"])
        for item in rows("SELECT source_id FROM candidate_sources WHERE candidate_id=?", (cid,))
    } == {s2, s4}
    assert row("SELECT source_id FROM candidates WHERE id=?", (cid,))["source_id"] == s4

    # Reassigning to a lower-weight source replaces s4 with s_low and keeps source_id synced to best (s2).
    with transaction() as con:
        con.execute("UPDATE candidates SET source_id=? WHERE id=?", (s_low, cid))
    assert {
        int(item["source_id"])
        for item in rows("SELECT source_id FROM candidate_sources WHERE candidate_id=?", (cid,))
    } == {s2, s_low}
    assert row("SELECT source_id FROM candidates WHERE id=?", (cid,))["source_id"] == s2

    # Updating source weight via direct SQL re-materializes candidates.source_id.
    with transaction() as con:
        con.execute("UPDATE sources SET weight=5.0 WHERE id=?", (s_low,))
    assert row("SELECT source_id FROM candidates WHERE id=?", (cid,))["source_id"] == s_low

    # Clearing source_id to NULL via direct SQL clears candidate_sources to preserve the invariant.
    with transaction() as con:
        con.execute("UPDATE candidates SET source_id=NULL WHERE id=?", (cid,))
    assert rows("SELECT * FROM candidate_sources WHERE candidate_id=?", (cid,)) == []
    assert row("SELECT source_id FROM candidates WHERE id=?", (cid,))["source_id"] is None


def test_scan_source_and_associations_promote_highest_weight_enabled_non_association_source(
    database, monkeypatch
):
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(id,title,author,rating,source) VALUES(1,'Seed','Author',5,'manual')"
        )
        disabled_feed_id = con.execute(
            "INSERT INTO sources(name,url,enabled,weight) VALUES(?,?,0,2.0) RETURNING id",
            ("Disabled High Weight", "https://example.com/disabled-high"),
        ).fetchone()[0]
        early_feed_id = con.execute(
            "INSERT INTO sources(name,url,enabled,weight) VALUES(?,?,1,1.2) RETURNING id",
            ("Early Enabled Feed", "https://example.com/early-enabled"),
        ).fetchone()[0]
        tied_feed_id = con.execute(
            "INSERT INTO sources(name,url,enabled,weight) VALUES(?,?,1,1.2) RETURNING id",
            ("Later Tied Feed", "https://example.com/later-tied"),
        ).fetchone()[0]
        heavier_feed_id = con.execute(
            "INSERT INTO sources(name,url,enabled,weight) VALUES(?,?,1,1.8) RETURNING id",
            ("Heavier Enabled Feed", "https://example.com/heavier-enabled"),
        ).fetchone()[0]

    persist_associations(
        [
            Association(
                provider="openlibrary_lists",
                seed_read_id=1,
                external_id="/works/OLSHARED",
                title="Shared Discovery",
                author="Clara Novelist",
                source_url="https://openlibrary.org/works/OLSHARED",
            )
        ]
    )
    assoc_source = row("SELECT id,enabled,kind FROM sources WHERE url='association://openlibrary_lists'")
    assert assoc_source["enabled"] == 0
    assert assoc_source["kind"] == "association"

    key = normalize_key("Shared Discovery", "Clara Novelist")
    candidate = row("SELECT id,source_id FROM candidates WHERE normalized_key=?", (key,))
    assert candidate["source_id"] == assoc_source["id"]

    async def fake_fetch(url):
        return "application/json", [
            {
                "title": "Shared Discovery",
                "author": "Clara Novelist",
                "source_url": f"{url}/book-1",
            }
        ]

    async def no_enrichment(items):
        return items

    monkeypatch.setattr("afterword_engine.ingestion._fetch_and_parse_source", fake_fetch)
    monkeypatch.setattr("afterword_engine.ingestion.enrich_book_metadata", no_enrichment)

    # Scanning a disabled source records membership and beats association among disabled sources,
    # while an explicitly enabled association source beats a disabled feed.
    assert asyncio.run(scan_source(row("SELECT * FROM sources WHERE id=?", (disabled_feed_id,)))) == 1
    assert row("SELECT source_id FROM candidates WHERE id=?", (candidate["id"],))["source_id"] == disabled_feed_id
    with transaction() as con:
        con.execute("UPDATE sources SET enabled=1 WHERE id=?", (assoc_source["id"],))
    assert row("SELECT source_id FROM candidates WHERE id=?", (candidate["id"],))["source_id"] == assoc_source["id"]
    with transaction() as con:
        con.execute("UPDATE sources SET enabled=0 WHERE id=?", (assoc_source["id"],))
        with pytest.raises(ValueError, match="Specify candidate_ids or source_id"):
            recompute_candidate_sources(con)
        with pytest.raises(ValueError, match="Specify candidate_ids or source_id"):
            demote_orphaned_recommended_candidates(con)
    assert row("SELECT source_id FROM candidates WHERE id=?", (candidate["id"],))["source_id"] == disabled_feed_id

    # Scanning an enabled feed promotes candidates.source_id to the enabled feed.
    assert asyncio.run(scan_source(row("SELECT * FROM sources WHERE id=?", (tied_feed_id,)))) == 1
    assert row("SELECT source_id FROM candidates WHERE id=?", (candidate["id"],))["source_id"] == tied_feed_id

    # Scanning an earlier (lower-id) enabled feed with equal weight wins the tie-breaker.
    assert asyncio.run(scan_source(row("SELECT * FROM sources WHERE id=?", (early_feed_id,)))) == 1
    assert row("SELECT source_id FROM candidates WHERE id=?", (candidate["id"],))["source_id"] == early_feed_id

    with transaction() as con:
        con.execute(
            "UPDATE candidate_sources SET first_seen_at='2026-01-01 00:00:00', "
            "last_seen_at='2026-01-01 00:00:00' WHERE candidate_id=? AND source_id=?",
            (candidate["id"], early_feed_id),
        )
    assert asyncio.run(scan_source(row("SELECT * FROM sources WHERE id=?", (early_feed_id,)))) == 1
    early_link = row(
        "SELECT first_seen_at,last_seen_at FROM candidate_sources WHERE candidate_id=? AND source_id=?",
        (candidate["id"], early_feed_id),
    )
    assert early_link["first_seen_at"] == "2026-01-01 00:00:00"
    assert early_link["last_seen_at"] != "2026-01-01 00:00:00"

    # Scanning a higher-weight enabled feed promotes candidates.source_id to the heavier feed.
    assert asyncio.run(scan_source(row("SELECT * FROM sources WHERE id=?", (heavier_feed_id,)))) == 1
    assert row("SELECT source_id FROM candidates WHERE id=?", (candidate["id"],))["source_id"] == heavier_feed_id

    # Subsequent association persistence refreshes association membership without stealing source_id.
    persist_associations(
        [
            Association(
                provider="openlibrary_lists",
                seed_read_id=1,
                external_id="/works/OLSHARED",
                title="Shared Discovery",
                author="Clara Novelist",
                source_url="https://openlibrary.org/works/OLSHARED",
            )
        ]
    )
    assert row("SELECT source_id FROM candidates WHERE id=?", (candidate["id"],))["source_id"] == heavier_feed_id
    all_source_ids = {
        int(item["source_id"])
        for item in rows(
            "SELECT source_id FROM candidate_sources WHERE candidate_id=?",
            (candidate["id"],),
        )
    }
    assert all_source_ids == {
        assoc_source["id"],
        disabled_feed_id,
        early_feed_id,
        tied_feed_id,
        heavier_feed_id,
    }


def test_demote_orphaned_recommended_candidates_reconcile_hidden_flag(
    database, monkeypatch: pytest.MonkeyPatch
):
    from afterword_engine import quality as quality_module

    orig_reconcile = quality_module.reconcile_hidden_candidates
    reconcile_calls = 0

    def spy_reconcile(*args, **kwargs):
        nonlocal reconcile_calls
        reconcile_calls += 1
        return orig_reconcile(*args, **kwargs)

    monkeypatch.setattr(quality_module, "reconcile_hidden_candidates", spy_reconcile)

    with transaction() as con:
        with pytest.raises(ValueError, match="Specify candidate_ids or source_id"):
            demote_orphaned_recommended_candidates(con)
        with pytest.raises(ValueError, match="Specify candidate_ids or source_id"):
            demote_orphaned_recommended_candidates(con, reconcile_hidden=False)
        assert reconcile_calls == 0

        disabled_s1 = int(
            con.execute(
                "INSERT INTO sources(name,url,enabled) VALUES('Disabled One','https://example.com/d1',0) RETURNING id"
            ).fetchone()[0]
        )
        disabled_s2 = int(
            con.execute(
                "INSERT INTO sources(name,url,enabled) VALUES('Disabled Two','https://example.com/d2',0) RETURNING id"
            ).fetchone()[0]
        )
        c1 = int(
            con.execute(
                "INSERT INTO candidates(title,author,source_id,status,score,normalized_key) "
                "VALUES('Orphan One','Author One',?,'recommended',80,'orphan-one::author-one') RETURNING id",
                (disabled_s1,),
            ).fetchone()[0]
        )
        c2 = int(
            con.execute(
                "INSERT INTO candidates(title,author,source_id,status,score,normalized_key) "
                "VALUES('Orphan Two','Author Two',?,'recommended',79,'orphan-two::author-two') RETURNING id",
                (disabled_s1,),
            ).fetchone()[0]
        )
        c3 = int(
            con.execute(
                "INSERT INTO candidates(title,author,source_id,status,score,normalized_key) "
                "VALUES('Orphan Three','Author Three',?,'recommended',78,'orphan-three::author-three') RETURNING id",
                (disabled_s2,),
            ).fetchone()[0]
        )
        c4 = int(
            con.execute(
                "INSERT INTO candidates(title,author,source_id,status,score,normalized_key) "
                "VALUES('Orphan Four','Author Four',?,'recommended',77,'orphan-four::author-four') RETURNING id",
                (disabled_s2,),
            ).fetchone()[0]
        )

        # Opting out skips reconcile_hidden_candidates for both source_id and candidate_ids paths.
        assert (
            demote_orphaned_recommended_candidates(
                con, source_id=disabled_s1, reconcile_hidden=False
            )
            == 2
        )
        assert reconcile_calls == 0
        assert (
            demote_orphaned_recommended_candidates(con, [c3], reconcile_hidden=False)
            == 1
        )
        assert reconcile_calls == 0

        # Default reconcile_hidden=True preserves reconciliation for both paths.
        assert demote_orphaned_recommended_candidates(con, [c4]) == 1
        assert reconcile_calls == 1
        con.execute("UPDATE candidates SET status='recommended', score=80 WHERE id=?", (c1,))
        assert demote_orphaned_recommended_candidates(con, source_id=disabled_s1) == 1
        assert reconcile_calls == 2

    for cid in (c1, c2, c3, c4):
        cand = row("SELECT status, score FROM candidates WHERE id=?", (cid,))
        assert cand["status"] == "new"
        assert cand["score"] == 0


def test_dedupe_and_hide_ranks_enabled_ahead_of_disabled_and_ignores_sourceless_rows(database):
    with transaction() as con:
        disabled_sid = con.execute(
            "INSERT INTO sources(name,url,enabled) VALUES('Disabled','https://example.com/d',0) RETURNING id"
        ).fetchone()[0]
        enabled_sid = con.execute(
            "INSERT INTO sources(name,url,enabled) VALUES('Enabled','https://example.com/e',1) RETURNING id"
        ).fetchone()[0]

        disabled_cid = con.execute(
            "INSERT INTO candidates(title,author,description,cover_url,source_id,status,normalized_key) "
            "VALUES('Work Deluxe','Writer','Full synopsis','https://example.com/c.jpg',?,'new','work deluxe writer') RETURNING id",
            (disabled_sid,),
        ).fetchone()[0]
        enabled_cid = con.execute(
            "INSERT INTO candidates(title,author,source_id,status,normalized_key) "
            "VALUES('Work Standard','Writer',?,'new','work standard writer') RETURNING id",
            (enabled_sid,),
        ).fetchone()[0]
        sourceless_cid = con.execute(
            "INSERT INTO candidates(title,author,description,cover_url,source_id,status,normalized_key) "
            "VALUES('Other Work Collector','Writer','Synopsis','https://example.com/c2.jpg',NULL,'new','other work collector writer') RETURNING id"
        ).fetchone()[0]
        disabled_other_cid = con.execute(
            "INSERT INTO candidates(title,author,source_id,status,normalized_key) "
            "VALUES('Other Work Paperback','Writer',?,'new','other work paperback writer') RETURNING id",
            (disabled_sid,),
        ).fetchone()[0]

        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.99,"
            "provider='openlibrary',work_id='/works/OLDEDUPE' WHERE candidate_id=?",
            (disabled_cid,),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.70,"
            "provider='openlibrary',work_id='/works/OLDEDUPE' WHERE candidate_id=?",
            (enabled_cid,),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.99,"
            "provider='openlibrary',work_id='/works/OLOTHER' WHERE candidate_id=?",
            (sourceless_cid,),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.60,"
            "provider='openlibrary',work_id='/works/OLOTHER' WHERE candidate_id=?",
            (disabled_other_cid,),
        )

        changed = _dedupe_and_hide(con)
        assert changed == 1

    assert row("SELECT status FROM candidates WHERE id=?", (enabled_cid,))["status"] == "new"
    assert (
        row("SELECT quality_status FROM candidate_quality WHERE candidate_id=?", (enabled_cid,))[
            "quality_status"
        ]
        == "accepted"
    )
    assert row("SELECT status FROM candidates WHERE id=?", (disabled_cid,))["status"] == "hidden"
    assert (
        row("SELECT quality_status FROM candidate_quality WHERE candidate_id=?", (disabled_cid,))[
            "quality_status"
        ]
        == "accepted"
    )
    # Sourceless row (source_id IS NULL) is not counted as an accepted winner over sourced rows.
    assert row("SELECT status FROM candidates WHERE id=?", (disabled_other_cid,))["status"] == "new"


def test_chart_pruning_preserves_shared_and_fk_protected_rows_and_maintains_null_invariant(
    database, monkeypatch
):
    items_by_url: dict[str, list[dict]] = {
        "https://example.com/chart-a": [
            {"title": "Shared One-Time Book", "author": "Author One"},
            {"title": "Shared Assoc Book", "author": "Author Two"},
            {"title": "Chart Only Unread", "author": "Author Three"},
            {"title": "Chart Only Saved", "author": "Author Four"},
            {"title": "Chart Feedback Protected", "author": "Author Six"},
            {"title": "Chart Import Protected", "author": "Author Seven"},
            {"title": "Chart Only Rejected", "author": "Author Eight"},
        ],
        "https://example.com/one-time-import": [
            {"title": "Shared One-Time Book", "author": "Author One"},
        ],
    }

    async def fake_fetch(url):
        return "application/json", list(items_by_url[url])

    async def no_enrichment(items):
        return items

    monkeypatch.setattr("afterword_engine.ingestion._fetch_and_parse_source", fake_fetch)
    monkeypatch.setattr("afterword_engine.ingestion.enrich_book_metadata", no_enrichment)

    with transaction() as con:
        con.execute(
            "INSERT INTO reads(id,title,author,rating,source) VALUES(1,'Seed','Author',5,'manual')"
        )
        chart_id = con.execute(
            "INSERT INTO sources(name,url,enabled,weight,lifecycle) VALUES(?,?,1,1.8,'permanent') RETURNING id",
            ("Weekly Chart", "https://example.com/chart-a"),
        ).fetchone()[0]
        one_time_id = con.execute(
            "INSERT INTO sources(name,url,enabled,weight,lifecycle) VALUES(?,?,1,1.0,'one_time') RETURNING id",
            ("One-Time Shelf", "https://example.com/one-time-import"),
        ).fetchone()[0]

    assert asyncio.run(scan_source(row("SELECT * FROM sources WHERE id=?", (one_time_id,)))) == 1
    assert asyncio.run(scan_source(row("SELECT * FROM sources WHERE id=?", (chart_id,)))) == 7
    persist_associations(
        [
            Association(
                provider="openlibrary_lists",
                seed_read_id=1,
                external_id="/works/OLASSOC2",
                title="Shared Assoc Book",
                author="Author Two",
                source_url="https://openlibrary.org/works/OLASSOC2",
            )
        ]
    )
    assoc_id = row("SELECT id FROM sources WHERE url='association://openlibrary_lists'")["id"]

    shared_one_time = row("SELECT id,source_id FROM candidates WHERE title='Shared One-Time Book'")
    shared_assoc = row("SELECT id,source_id FROM candidates WHERE title='Shared Assoc Book'")
    chart_unread = row("SELECT id FROM candidates WHERE title='Chart Only Unread'")
    chart_saved = row("SELECT id FROM candidates WHERE title='Chart Only Saved'")
    feedback_protected = row("SELECT id FROM candidates WHERE title='Chart Feedback Protected'")
    import_protected = row("SELECT id FROM candidates WHERE title='Chart Import Protected'")
    chart_rejected = row("SELECT id FROM candidates WHERE title='Chart Only Rejected'")
    assert shared_one_time["source_id"] == chart_id
    assert shared_assoc["source_id"] == chart_id

    with transaction() as con:
        for cid, work_id in (
            (shared_one_time["id"], "/works/OLOT1"),
            (shared_assoc["id"], "/works/OLASSOC2"),
            (chart_unread["id"], "/works/OLUNREAD3"),
            (import_protected["id"], "/works/OLIMP7"),
        ):
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.91,"
                "provider='openlibrary',work_id=? WHERE candidate_id=?",
                (work_id, cid),
            )
            con.execute(
                "UPDATE candidates SET status='recommended',score=88.0 WHERE id=?",
                (cid,),
            )
        con.execute(
            "UPDATE candidates SET status='recommended',score=77.0 WHERE id=?",
            (feedback_protected["id"],),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='pending',audit_version=? WHERE candidate_id=?",
            (QUALITY_VERSION, feedback_protected["id"]),
        )
        con.execute(
            "INSERT INTO feedback(candidate_id,action,previous_status,undone_at) "
            "VALUES(?,'reject','recommended','2026-04-01 00:00:00')",
            (feedback_protected["id"],),
        )
        con.execute(
            "INSERT INTO librarr_imports(candidate_id,idempotency_key,status) VALUES(?,?,?)",
            (import_protected["id"], "idem-protected-7", "failed"),
        )
        con.execute("UPDATE candidates SET status='saved' WHERE id=?", (chart_saved["id"],))
        con.execute(
            "UPDATE candidate_quality SET quality_status='pending',audit_version=? WHERE candidate_id=?",
            (QUALITY_VERSION, chart_saved["id"]),
        )
        con.execute("UPDATE candidates SET status='rejected' WHERE id=?", (chart_rejected["id"],))

    # Rotate Chart A to a completely new item.
    items_by_url["https://example.com/chart-a"] = [
        {"title": "Fresh Chart Arrival", "author": "Author Five"}
    ]
    assert asyncio.run(scan_source(row("SELECT * FROM sources WHERE id=?", (chart_id,)))) == 1
    fresh_arrival = row("SELECT id FROM candidates WHERE title='Fresh Chart Arrival'")

    # Shared book backed by enabled one_time source stays recommended and transfers source_id.
    assert row(
        "SELECT source_id,status,score FROM candidates WHERE id=?", (shared_one_time["id"],)
    ) == {
        "source_id": one_time_id,
        "status": "recommended",
        "score": 88.0,
    }
    assert row(
        "SELECT quality_status,work_id FROM candidate_quality WHERE candidate_id=?",
        (shared_one_time["id"],),
    ) == {
        "quality_status": "accepted",
        "work_id": "/works/OLOT1",
    }

    # Shared book backed only by disabled association source keeps candidate + candidate_quality,
    # falls back to assoc_id, and demotes status from recommended to new.
    assert row(
        "SELECT source_id,status,score FROM candidates WHERE id=?", (shared_assoc["id"],)
    ) == {
        "source_id": assoc_id,
        "status": "new",
        "score": 0.0,
    }
    assert row(
        "SELECT quality_status,work_id FROM candidate_quality WHERE candidate_id=?",
        (shared_assoc["id"],),
    ) == {
        "quality_status": "accepted",
        "work_id": "/works/OLASSOC2",
    }

    # Unread book with zero remaining memberships and no FK dependents is deleted.
    assert row("SELECT id FROM candidates WHERE id=?", (chart_unread["id"],)) is None

    # Feedback-protected and librarr_imports-protected unread rows are retained with
    # source_id=None, status='new', score=0.0, and zero memberships.
    for protected_id in (feedback_protected["id"], import_protected["id"]):
        assert rows("SELECT * FROM candidate_sources WHERE candidate_id=?", (protected_id,)) == []
        assert row("SELECT source_id,status,score FROM candidates WHERE id=?", (protected_id,)) == {
            "source_id": None,
            "status": "new",
            "score": 0.0,
        }

    # Saved and rejected rows that lost their last membership clear source_id to None
    # rather than keeping a dangling source_id with no membership.
    assert rows("SELECT * FROM candidate_sources WHERE candidate_id=?", (chart_saved["id"],)) == []
    assert row("SELECT source_id,status FROM candidates WHERE id=?", (chart_saved["id"],)) == {
        "source_id": None,
        "status": "saved",
    }
    assert rows("SELECT * FROM candidate_sources WHERE candidate_id=?", (chart_rejected["id"],)) == []
    assert row("SELECT source_id,status FROM candidates WHERE id=?", (chart_rejected["id"],)) == {
        "source_id": None,
        "status": "rejected",
    }

    # Audit eligibility skips sourceless 'new' rows (feedback_protected) while still
    # auditing sourceless 'saved' rows (chart_saved) and active sourced rows (fresh_arrival).
    audit_ids = {int(item["id"]) for item in candidate_quality_audit_candidates(limit=50)}
    assert feedback_protected["id"] not in audit_ids
    assert chart_saved["id"] in audit_ids
    assert fresh_arrival["id"] in audit_ids

    # Untagged include-filtered items remain retained for catalog verification, while a
    # known non-matching genre scan records filtered:0 without pruning existing memberships.
    with transaction() as con:
        con.execute(
            "UPDATE sources SET filters=? WHERE id=?",
            (json.dumps({"include_genres": ["Nonexistent Genre"]}), chart_id),
        )
    assert asyncio.run(scan_source(row("SELECT * FROM sources WHERE id=?", (chart_id,)))) == 1
    items_by_url["https://example.com/chart-a"] = [
        {"title": "Fresh Chart Arrival", "author": "Author Five", "genres": ["Romance"]}
    ]
    assert asyncio.run(scan_source(row("SELECT * FROM sources WHERE id=?", (chart_id,)))) == 0
    assert row("SELECT last_status FROM sources WHERE id=?", (chart_id,))["last_status"] == "filtered:0"
    assert [
        int(item["source_id"])
        for item in rows("SELECT source_id FROM candidate_sources WHERE candidate_id=?", (fresh_arrival["id"],))
    ] == [chart_id]
    assert row("SELECT source_id FROM candidates WHERE id=?", (fresh_arrival["id"],))["source_id"] == chart_id


def test_toggle_source_transfers_shared_candidates_before_demoting_orphans(
    database, monkeypatch
):
    monkeypatch.setattr("afterword_engine.main.enqueue_job", lambda *_args, **_kwargs: "job-stub")
    with transaction() as con:
        primary_id = con.execute(
            "INSERT INTO sources(name,url,enabled,weight,lifecycle) VALUES(?,?,1,1.7,'permanent') RETURNING id",
            ("Primary Feed", "https://example.com/primary"),
        ).fetchone()[0]
        backup_one_time_id = con.execute(
            "INSERT INTO sources(name,url,enabled,weight,lifecycle,last_scanned_at) "
            "VALUES(?,?,1,1.0,'one_time','2026-04-01 00:00:00') RETURNING id",
            ("One-Time Backup", "https://example.com/backup-one-time"),
        ).fetchone()[0]

        shared_cid = con.execute(
            "INSERT INTO candidates(title,author,source_id,status,score,normalized_key) "
            "VALUES('Shared Recommended','Writer One',?,'recommended',91.5,'shared recommended writer one') RETURNING id",
            (primary_id,),
        ).fetchone()[0]
        con.execute(
            "INSERT INTO candidate_sources(candidate_id,source_id,source_url) VALUES(?,?,?)",
            (shared_cid, backup_one_time_id, "https://example.com/backup-one-time/1"),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.9 WHERE candidate_id=?",
            (shared_cid,),
        )

        exclusive_cid = con.execute(
            "INSERT INTO candidates(title,author,source_id,status,score,normalized_key) "
            "VALUES('Exclusive Recommended','Writer Two',?,'recommended',84.0,'exclusive recommended writer two') RETURNING id",
            (primary_id,),
        ).fetchone()[0]
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.9 WHERE candidate_id=?",
            (exclusive_cid,),
        )

    toggle_source(primary_id)

    shared_after = row("SELECT source_id,status,score FROM candidates WHERE id=?", (shared_cid,))
    assert shared_after == {
        "source_id": backup_one_time_id,
        "status": "recommended",
        "score": 91.5,
    }
    exclusive_after = row("SELECT source_id,status,score FROM candidates WHERE id=?", (exclusive_cid,))
    assert exclusive_after == {
        "source_id": primary_id,
        "status": "new",
        "score": 0.0,
    }

    # Disabling the remaining one_time owner now demotes the shared candidate.
    toggle_source(backup_one_time_id)
    assert row("SELECT status,score FROM candidates WHERE id=?", (shared_cid,)) == {
        "status": "new",
        "score": 0.0,
    }

    # Re-enabling Primary Feed promotes primary_id back as candidates.source_id.
    toggle_source(primary_id)
    assert row("SELECT source_id FROM candidates WHERE id=?", (shared_cid,))["source_id"] == primary_id


@respx.mock
def test_scoring_work_lookup_serving_and_digest_include_shared_active_candidate(
    database, monkeypatch
):
    async def fake_fetch(url):
        return "application/json", [
            {
                "title": "The Shared Horizon",
                "author": "Elena Vance",
                "description": "An interstellar mystery across generational ships.",
                "genres": ["Science fiction"],
                "source_url": f"{url}/shared-horizon",
            }
        ]

    async def no_enrichment(items):
        return items

    monkeypatch.setattr("afterword_engine.ingestion._fetch_and_parse_source", fake_fetch)
    monkeypatch.setattr("afterword_engine.ingestion.enrich_book_metadata", no_enrichment)

    with transaction() as con:
        con.execute(
            "INSERT INTO reads(id,title,author,rating,isbn,source) "
            "VALUES(1,'Earlier Voyage','Elena Vance',5,'9780306406157','goodreads')"
        )
        enabled_feed_id = con.execute(
            "INSERT INTO sources(name,url,enabled,weight) VALUES(?,?,1,1.5) RETURNING id",
            ("Curated Sci-Fi", "https://example.com/curated-scifi"),
        ).fetchone()[0]
        second_enabled_id = con.execute(
            "INSERT INTO sources(name,url,enabled,weight) VALUES(?,?,1,1.1) RETURNING id",
            ("Secondary Sci-Fi", "https://example.com/secondary-scifi"),
        ).fetchone()[0]
        sourceless_rec_id = con.execute(
            "INSERT INTO candidates(title,author,source_id,status,score,normalized_key) "
            "VALUES('Orphan Recommended','Other Author',NULL,'recommended',95.0,'orphan recommended other author') RETURNING id"
        ).fetchone()[0]
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.95 WHERE candidate_id=?",
            (sourceless_rec_id,),
        )

    # Discover first via background association (enabled=0), then via two enabled feeds.
    persist_associations(
        [
            Association(
                provider="openlibrary_lists",
                seed_read_id=1,
                external_id="/works/OL99999W",
                title="The Shared Horizon",
                author="Elena Vance",
                source_url="https://openlibrary.org/works/OL99999W",
            )
        ]
    )
    assert asyncio.run(scan_source(row("SELECT * FROM sources WHERE id=?", (second_enabled_id,)))) == 1
    assert asyncio.run(scan_source(row("SELECT * FROM sources WHERE id=?", (enabled_feed_id,)))) == 1

    candidate = row("SELECT id,source_id FROM candidates WHERE title='The Shared Horizon'")
    assert candidate["source_id"] == enabled_feed_id

    with transaction() as con:
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.93,"
            "provider='openlibrary',provider_id='/works/OL99999W',work_id='/works/OL99999W' "
            "WHERE candidate_id=?",
            (candidate["id"],),
        )

    # 1. Scoring includes the shared candidate using Curated Sci-Fi's weight & name,
    # and demotes any sourceless recommended row.
    scored_count = asyncio.run(score_all(embedder=FakeEmbedder()))
    assert scored_count == 1
    scored_row = row("SELECT status,score,explanation FROM candidates WHERE id=?", (candidate["id"],))
    assert scored_row["status"] == "recommended"
    assert scored_row["score"] > 0
    assert "From Curated Sci-Fi" in json.loads(scored_row["explanation"])
    assert row("SELECT status,score FROM candidates WHERE id=?", (sourceless_rec_id,)) == {
        "status": "new",
        "score": 0.0,
    }

    # 2. Read work identity lookup includes the shared active Open Library candidate.
    async def fake_edition_lookup(_client, isbn13):
        assert isbn13 == "9780306406157"
        return httpx.Response(
            200,
            json={
                "title": "Earlier Voyage",
                "authors": [{"name": "Elena Vance"}],
                "isbn_13": ["9780306406157"],
                "works": [{"key": "/works/OL11111W"}],
            },
            request=httpx.Request("GET", f"https://openlibrary.org/isbn/{isbn13}.json"),
        )

    monkeypatch.setattr("afterword_engine.ingestion._request_openlibrary_edition", fake_edition_lookup)
    monkeypatch.setattr("afterword_engine.covers.OPEN_LIBRARY_MIN_REQUEST_INTERVAL_SECONDS", 0)
    lookup_stats = asyncio.run(refresh_read_work_identities())
    assert lookup_stats["checked"] == 1
    assert lookup_stats["matched"] == 1
    assert row("SELECT openlibrary_work_id FROM reads WHERE id=1")["openlibrary_work_id"] == "/works/OL11111W"

    # 3. Serving endpoint returns the shared candidate once (no join fan-out) with primary source_name.
    client = TestClient(app, headers=authenticated_headers())
    served = client.get("/api/recommendations").json()
    matching_served = [item for item in served if item["id"] == candidate["id"]]
    assert len(matching_served) == 1
    assert matching_served[0]["source_name"] == "Curated Sci-Fi"

    # 4. Digest selection includes the shared candidate once with primary source_name.
    cfg = digest_config({"digest_minimum_score": "0", "digest_maximum_books": "10", "digest_only_new": "1"})
    digest_candidates = _candidate_rows(cfg)
    matching_digest = [item for item in digest_candidates if item["id"] == candidate["id"]]
    assert len(matching_digest) == 1
    assert matching_digest[0]["source_name"] == "Curated Sci-Fi"


def test_open_library_ingestion_strips_series_tags_from_genres_and_surfaces_series_label(database):
    from afterword_engine.ingestion import (
        _parse_open_library,
        _persist_scanned_candidate_chunk,
    )
    from afterword_engine.main import recommendation_list

    parsed = _parse_open_library(
        {
            "works": [
                {
                    "key": "/works/OLSERIES5W",
                    "title": "The Obelisk Gate",
                    "authors": [{"name": "N. K. Jemisin"}],
                    "subject": [
                        "Science Fiction",
                        "series:The_Broken_Earth",
                        "nyt:trade-fiction-paperback=2016-09-04",
                        "Fantasy",
                    ],
                    "first_publish_year": 2016,
                }
            ]
        },
        "https://openlibrary.org/subjects/fantasy.json",
    )
    assert len(parsed) == 1
    assert parsed[0]["genres"] == ["Science Fiction", "Fantasy"]
    assert parsed[0]["_series_tags"] == ["series:The Broken Earth"]

    with transaction() as con:
        sid = con.execute(
            "INSERT INTO sources(name,url,enabled,weight) VALUES(?,?,1,1.0) RETURNING id",
            ("Open Library Fantasy", "https://openlibrary.org/subjects/fantasy.json"),
        ).fetchone()[0]
    source_row = row("SELECT * FROM sources WHERE id=?", (sid,))
    _persist_scanned_candidate_chunk(source_row, parsed, checked_at="2026-11-01 00:00:00")

    stored = row("SELECT id,genres FROM candidates WHERE title='The Obelisk Gate'")
    assert json.loads(stored["genres"]) == ["Science Fiction", "Fantasy"]

    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected' WHERE id!=?", (stored["id"],))
        con.execute(
            "UPDATE candidates SET status='recommended',score=91.5 WHERE id=?",
            (stored["id"],),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted' WHERE candidate_id=?",
            (stored["id"],),
        )

    served = recommendation_list(status="recommended", limit=None)
    assert len(served) == 1
    assert served[0]["genres"] == ["Science Fiction", "Fantasy"]
    assert served[0]["series_label"] == "The Broken Earth"


def test_secondary_scan_preserves_primary_link_openlibrary_work_id_and_prh_identifiers(
    database, monkeypatch
):
    from afterword_engine.identity import book_openlibrary_work_id
    from afterword_engine.ingestion import (
        _penguin_random_house_book_url,
        enrich_penguin_random_house_items,
        resolve_penguin_random_house_product_description,
    )
    from afterword_engine.quality import _audit_one

    ol_work_url = "https://openlibrary.org/works/OL777777W"
    pw_isbn_url = "https://www.publishersweekly.com/0306406152"
    prh_url = "https://www.penguinrandomhouse.com/books/765432/the-tidal-archive-by-mira-solis/"
    roundup_ol_url = "https://roundup.example/posts/spring-books"
    roundup_pw_url = "https://roundup.example/posts/pw-pick"
    roundup_prh_url = "https://roundup.example/posts/tidal-archive"
    heavy_url = "https://heavy.example/featured/tidal-archive"

    items_by_url = {
        "https://openlibrary.org/subjects/literary.json": [
            {
                "title": "The Glass Meridian",
                "author": "Nadia Okafor",
                "source_url": ol_work_url,
                "genres": ["Literary Fiction"],
            }
        ],
        "https://www.publishersweekly.com/pw/feeds/recent/index.xml": [
            {
                "title": "The Amber Ledger",
                "author": "Tomas Reyes",
                "source_url": pw_isbn_url,
                "genres": ["Literary Fiction"],
            }
        ],
        "https://www.penguinrandomhouse.com/the-read-down/upcoming/": [
            {
                "title": "The Tidal Archive",
                "author": "Mira Solis",
                "source_url": prh_url,
                "genres": ["Literary Fiction"],
            }
        ],
        "https://roundup.example/feed.xml": [
            {
                "title": "The Glass Meridian",
                "author": "Nadia Okafor",
                "source_url": roundup_ol_url,
            },
            {
                "title": "The Amber Ledger",
                "author": "Tomas Reyes",
                "source_url": roundup_pw_url,
            },
            {
                "title": "The Tidal Archive",
                "author": "Mira Solis",
                "source_url": roundup_prh_url,
            },
        ],
        "https://heavy.example/feed.xml": [
            {
                "title": "The Amber Ledger",
                "author": "Tomas Reyes",
                "source_url": "https://heavy.example/featured/amber-ledger",
            },
            {
                "title": "The Tidal Archive",
                "author": "Mira Solis",
                "source_url": heavy_url,
            },
        ],
    }

    async def fake_fetch(url):
        return "application/json", [dict(entry) for entry in items_by_url[url]]

    async def no_enrichment(items, **_kwargs):
        return items

    monkeypatch.setattr("afterword_engine.ingestion._fetch_and_parse_source", fake_fetch)
    monkeypatch.setattr("afterword_engine.ingestion.enrich_book_metadata", no_enrichment)
    monkeypatch.setattr(
        "afterword_engine.ingestion.enrich_penguin_random_house_items",
        no_enrichment,
    )

    with transaction() as con:
        ol_sid = con.execute(
            "INSERT INTO sources(name,url,enabled,weight) VALUES(?,?,1,1.6) RETURNING id",
            ("Open Library Literary", "https://openlibrary.org/subjects/literary.json"),
        ).fetchone()[0]
        pw_sid = con.execute(
            "INSERT INTO sources(name,url,enabled,weight) VALUES(?,?,1,1.6) RETURNING id",
            ("PW Reviews", "https://www.publishersweekly.com/pw/feeds/recent/index.xml"),
        ).fetchone()[0]
        prh_sid = con.execute(
            "INSERT INTO sources(name,url,enabled,weight) VALUES(?,?,1,1.6) RETURNING id",
            ("PRH Upcoming", "https://www.penguinrandomhouse.com/the-read-down/upcoming/"),
        ).fetchone()[0]
        roundup_sid = con.execute(
            "INSERT INTO sources(name,url,enabled,weight) VALUES(?,?,1,1.0) RETURNING id",
            ("Indie Roundup", "https://roundup.example/feed.xml"),
        ).fetchone()[0]
        heavy_sid = con.execute(
            "INSERT INTO sources(name,url,enabled,weight) VALUES(?,?,1,2.2) RETURNING id",
            ("Curated Heavy", "https://heavy.example/feed.xml"),
        ).fetchone()[0]

    assert asyncio.run(scan_source(row("SELECT * FROM sources WHERE id=?", (ol_sid,)))) == 1
    assert asyncio.run(scan_source(row("SELECT * FROM sources WHERE id=?", (pw_sid,)))) == 1
    assert asyncio.run(scan_source(row("SELECT * FROM sources WHERE id=?", (prh_sid,)))) == 1
    assert asyncio.run(scan_source(row("SELECT * FROM sources WHERE id=?", (roundup_sid,)))) == 3

    ol_candidate = row(
        "SELECT c.id,c.source_id,c.source_url,q.openlibrary_work_id "
        "FROM candidates c JOIN candidate_quality q ON q.candidate_id=c.id "
        "WHERE c.title='The Glass Meridian'"
    )
    assert ol_candidate["source_id"] == ol_sid
    assert ol_candidate["source_url"] == ol_work_url
    assert ol_candidate["openlibrary_work_id"] == "/works/OL777777W"
    assert book_openlibrary_work_id(ol_candidate) == "/works/OL777777W"

    pw_candidate = row(
        "SELECT c.id,c.source_id,c.source_url,c.isbn13,c.isbn10,q.isbn13 AS q_isbn13,q.isbn10 AS q_isbn10 "
        "FROM candidates c JOIN candidate_quality q ON q.candidate_id=c.id "
        "WHERE c.title='The Amber Ledger'"
    )
    assert pw_candidate["source_id"] == pw_sid
    assert pw_candidate["source_url"] == pw_isbn_url
    assert pw_candidate["isbn13"] == "9780306406157"
    assert pw_candidate["isbn10"] == "0306406152"
    assert pw_candidate["q_isbn13"] == "9780306406157"
    assert pw_candidate["q_isbn10"] == "0306406152"

    prh_candidate = row(
        "SELECT c.id,c.source_id,c.source_url FROM candidates c WHERE c.title='The Tidal Archive'"
    )
    assert prh_candidate["source_id"] == prh_sid
    assert prh_candidate["source_url"] == prh_url

    # Even after a higher-weight feed promotes candidates.source_url to its own URL,
    # PRH product enrichment and _audit_one still preserve enabled publisher links & ISBNs.
    assert asyncio.run(scan_source(row("SELECT * FROM sources WHERE id=?", (heavy_sid,)))) == 2
    promoted_prh = row(
        "SELECT c.id,c.title,c.author,c.source_id,c.source_url "
        "FROM candidates c WHERE c.id=?",
        (prh_candidate["id"],),
    )
    assert promoted_prh["source_id"] == heavy_sid
    assert promoted_prh["source_url"] == heavy_url
    assert _penguin_random_house_book_url(
        {
            "source_url": promoted_prh["source_url"],
            "_enabled_source_urls": [prh_url],
        }
    )

    async def fake_prh_detail(url, client=None):
        assert url == prh_url
        return [
            {
                "title": "The Tidal Archive",
                "author": "Mira Solis",
                "description": "A coastal archivist uncovers a century of lost letters.",
                "isbn13": "9780306406157",
                "isbn10": "0306406152",
                "cover_url": "https://images1.penguinrandomhouse.com/cover/9780306406157",
            }
        ]

    monkeypatch.setattr(
        "afterword_engine.ingestion._load_penguin_random_house_product_items",
        fake_prh_detail,
    )
    resolved_desc = asyncio.run(
        resolve_penguin_random_house_product_description(
            {
                "id": promoted_prh["id"],
                "title": "The Tidal Archive",
                "author": "Mira Solis",
                "source_url": heavy_url,
            }
        )
    )
    assert resolved_desc["provider"] == "penguinrandomhouse"
    assert "coastal archivist" in resolved_desc["description"]

    enriched_items = asyncio.run(
        enrich_penguin_random_house_items(
            [
                {
                    "title": "The Tidal Archive",
                    "author": "Mira Solis",
                    "source_url": heavy_url,
                }
            ]
        )
    )
    assert "coastal archivist" in enriched_items[0]["description"]

    # Clear candidates.isbn13/isbn10 on an in-memory audit payload to verify _audit_one
    # reads enabled candidate_sources.source_url rows directly.
    async def fake_catalog_match(*_args, **kwargs):
        assert kwargs["isbn13"] == "9780306406157"
        assert kwargs["isbn10"] == "0306406152"
        return {
            "provider": "openlibrary",
            "provider_id": "/works/OL888888W",
            "work_id": "/works/OL888888W",
            "openlibrary_work_id": "/works/OL888888W",
            "quality_score": 0.96,
            "title_match": 1.0,
            "author_match": 1.0,
            "isbn_verified": True,
        }

    monkeypatch.setattr(
        "afterword_engine.quality.resolve_catalog_match",
        fake_catalog_match,
    )
    async def _run_audit():
        async with httpx.AsyncClient() as client:
            return await _audit_one(
                {
                    "id": pw_candidate["id"],
                    "title": "The Amber Ledger",
                    "author": "Tomas Reyes",
                    "source_url": "https://heavy.example/featured/amber-ledger",
                    "source_enabled": 1,
                    "isbn13": "",
                    "isbn10": "",
                },
                client,
                {},
            )

    audit_res = asyncio.run(_run_audit())
    assert audit_res["quality_status"] == "accepted"
    assert audit_res["isbn13"] == "9780306406157"
    assert audit_res["isbn10"] == "0306406152"


def test_toggle_source_and_eligible_attribution_never_serve_disabled_links(
    database, monkeypatch
):
    from afterword_engine.main import recommendation_list

    monkeypatch.setattr("afterword_engine.main.enqueue_job", lambda *_args, **_kwargs: "job-stub")

    with transaction() as con:
        con.execute(
            "INSERT INTO reads(id,title,author,rating,source) "
            "VALUES(1,'Seed Literary','Seed Author',5,'manual')"
        )
        high_sid = con.execute(
            "INSERT INTO sources(name,url,enabled,weight,filters) VALUES(?,?,1,2.0,?) RETURNING id",
            (
                "High Weight Feed",
                "https://high.example/feed",
                json.dumps({"include_genres": ["Mystery"]}),
            ),
        ).fetchone()[0]
        low_sid = con.execute(
            "INSERT INTO sources(name,url,enabled,weight) VALUES(?,?,1,1.2) RETURNING id",
            ("Enabled Backup Feed", "https://backup.example/feed"),
        ).fetchone()[0]
        fallback_sid = con.execute(
            "INSERT INTO sources(name,url,enabled,weight) VALUES(?,?,1,0.9) RETURNING id",
            ("Feed Root Only", "https://root-only.example/feed"),
        ).fetchone()[0]

        cid_with_cs_url = con.execute(
            "INSERT INTO candidates(title,author,description,source_url,source_id,genres,status,score,explanation,normalized_key) "
            "VALUES(?,?,?,?,?,?, 'recommended', 90.0, ?, ?) RETURNING id",
            (
                "Shared Literary Novel",
                "claire brennan",
                "A sweeping family novel.",
                "https://high.example/books/shared-literary",
                high_sid,
                json.dumps(["Literary Fiction"]),
                json.dumps(["From High Weight Feed"]),
                normalize_key("Shared Literary Novel", "claire brennan"),
            ),
        ).fetchone()[0]
        con.execute(
            "INSERT INTO candidate_sources(candidate_id,source_id,source_url) VALUES(?,?,?)",
            (cid_with_cs_url, low_sid, "https://backup.example/books/shared-literary"),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.95,"
            "provider='openlibrary',work_id='/works/OLSLN1W' WHERE candidate_id=?",
            (cid_with_cs_url,),
        )

        # Second candidate: owned by a disabled feed while the enabled backup row has empty cs.source_url,
        # verifying apply_eligible_source_attribution falls back to eligible_source['url'].
        disabled_owner_sid = con.execute(
            "INSERT INTO sources(name,url,enabled,weight) VALUES(?,?,1,2.5) RETURNING id",
            ("Soon Disabled Owner", "https://disabled-owner.example/feed"),
        ).fetchone()[0]
        cid_empty_cs_url = con.execute(
            "INSERT INTO candidates(title,author,description,source_url,source_id,genres,status,score,explanation,normalized_key) "
            "VALUES(?,?,?,?,?,?, 'recommended', 87.0, ?, ?) RETURNING id",
            (
                "Fallback Root Novel",
                "devon hart",
                "An intimate character study.",
                "https://disabled-owner.example/books/fallback-root",
                disabled_owner_sid,
                json.dumps(["Literary Fiction"]),
                json.dumps(["From Soon Disabled Owner"]),
                normalize_key("Fallback Root Novel", "devon hart"),
            ),
        ).fetchone()[0]
        con.execute(
            "INSERT INTO candidate_sources(candidate_id,source_id,source_url) VALUES(?,?,?)",
            (cid_empty_cs_url, fallback_sid, ""),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.94,"
            "provider='openlibrary',work_id='/works/OLFRN2W' WHERE candidate_id=?",
            (cid_empty_cs_url,),
        )
        # Simulate legacy/unrecomputed disabled owner state before toggle_source tests.
        con.execute("PRAGMA ignore_check_constraints=ON")
        con.execute("DROP TRIGGER IF EXISTS candidates_sync_source_after_source_update")
        con.execute("UPDATE sources SET enabled=0 WHERE id=?", (disabled_owner_sid,))

    # Recreate schema triggers via initialize so normal runtime triggers are restored,
    # while checking runtime attribution before recompute.
    served_before_toggle = {
        item["id"]: item for item in recommendation_list(status="recommended", limit=20)
    }
    # High Weight Feed excludes Literary Fiction, so Enabled Backup Feed owns attribution and link!
    assert served_before_toggle[cid_with_cs_url]["source_name"] == "Enabled Backup Feed"
    assert (
        served_before_toggle[cid_with_cs_url]["source_url"]
        == "https://backup.example/books/shared-literary"
    )
    # Disabled owner with empty backup cs.source_url falls back to eligible_source["url"]!
    assert served_before_toggle[cid_empty_cs_url]["source_name"] == "Feed Root Only"
    assert (
        served_before_toggle[cid_empty_cs_url]["source_url"]
        == "https://root-only.example/feed"
    )

    # Digest and scoring align on the same eligible source attribution and URL.
    cfg = digest_config({"digest_minimum_score": "0", "digest_maximum_books": "10", "digest_only_new": "1"})
    digest_by_id = {item["id"]: item for item in _candidate_rows(cfg)}
    assert (
        digest_by_id[cid_with_cs_url]["source_url"]
        == "https://backup.example/books/shared-literary"
    )
    assert (
        digest_by_id[cid_empty_cs_url]["source_url"]
        == "https://root-only.example/feed"
    )

    assert asyncio.run(score_all(embedder=FakeEmbedder())) >= 2

    # Disabling High Weight Feed via toggle_source immediately syncs candidates.source_url in SQLite
    # while retaining disabled rows in sources and candidate_sources for provenance.
    initialize(seed_demo=False)
    toggle_source(high_sid)
    synced_row = row(
        "SELECT source_id,source_url FROM candidates WHERE id=?",
        (cid_with_cs_url,),
    )
    assert synced_row == {
        "source_id": low_sid,
        "source_url": "https://backup.example/books/shared-literary",
    }
    assert (
        row("SELECT enabled FROM sources WHERE id=?", (high_sid,))["enabled"] == 0
    )
    assert (
        row(
            "SELECT source_url FROM candidate_sources WHERE candidate_id=? AND source_id=?",
            (cid_with_cs_url, high_sid),
        )["source_url"]
        == "https://high.example/books/shared-literary"
    )

    served_after_toggle = {
        item["id"]: item for item in recommendation_list(status="recommended", limit=20)
    }
    assert (
        served_after_toggle[cid_with_cs_url]["source_url"]
        == "https://backup.example/books/shared-literary"
    )
    assert all(
        "high.example" not in item["source_url"]
        and "disabled-owner.example" not in item["source_url"]
        for item in served_after_toggle.values()
    )


def test_rss_enclosure_and_audit_provenance_guards_preserve_catalog_and_priority_covers(
    database, monkeypatch
):
    from afterword_engine.database import persist_metadata_field_provenance
    from afterword_engine.ingestion import _persist_scanned_candidate_items
    from afterword_engine.quality import _plan_store_result, _store_result

    catalog_cover = "https://covers.openlibrary.org/b/id/901234-L.jpg"
    enclosure_cover = "https://blog.example/uploads/roundup-banner.jpg"

    with transaction() as con:
        primary_sid = con.execute(
            "INSERT INTO sources(name,url,enabled,weight) VALUES(?,?,1,1.8) RETURNING id",
            ("Primary Literary", "https://primary.example/feed.xml"),
        ).fetchone()[0]
        enclosure_sid = con.execute(
            "INSERT INTO sources(name,url,enabled,weight) VALUES(?,?,1,1.0) RETURNING id",
            ("Roundup Blog", "https://blog.example/rss.xml"),
        ).fetchone()[0]

        cid = con.execute(
            "INSERT INTO candidates(title,author,description,cover_url,source_url,source_id,genres,status,normalized_key) "
            "VALUES(?,?,?,?,?,?,?, 'recommended', ?) RETURNING id",
            (
                "Catalog Guarded Book",
                "Helena Park",
                "A richly detailed historical novel.",
                "https://covers.openlibrary.org/b/isbn/9780143127741-L.jpg",
                "https://primary.example/books/catalog-guarded",
                primary_sid,
                json.dumps(["Historical Fiction"]),
                normalize_key("Catalog Guarded Book", "Helena Park"),
            ),
        ).fetchone()[0]
        # Seed a stale source cover provenance row before _store_result writes the catalog cover.
        persist_metadata_field_provenance(
            con,
            "candidate",
            cid,
            "cover_url",
            {},
            default_provider="source",
            default_provider_id=str(primary_sid),
        )
        candidate_row = dict(con.execute("SELECT * FROM candidates WHERE id=?", (cid,)).fetchone())
        _store_result(
            con,
            candidate_row,
            {
                "candidate_id": cid,
                "quality_status": "accepted",
                "quality_score": 0.96,
                "flags": [],
                "provider": "openlibrary",
                "provider_id": "/works/OL901234W",
                "work_id": "/works/OL901234W",
                "openlibrary_work_id": "/works/OL901234W",
                "title_match": 1.0,
                "author_match": 1.0,
                "cover_url": catalog_cover,
                "cover_provider": "openlibrary",
                "cover_provider_id": "/works/OL901234W",
                "genres": ["Historical Fiction"],
                "genres_provider": "openlibrary",
                "genres_provider_id": "/works/OL901234W",
            },
        )
        # Force due-for-enrichment state (missing release_date and old metadata_checked_at)
        con.execute(
            "UPDATE candidate_quality SET metadata_checked_at='2025-01-01T00:00:00+00:00' WHERE candidate_id=?",
            (cid,),
        )
        refreshed_candidate = dict(con.execute("SELECT * FROM candidates WHERE id=?", (cid,)).fetchone())
        plan_before = _plan_store_result(
            con,
            refreshed_candidate,
            {
                "candidate_id": cid,
                "quality_status": "accepted",
                "quality_score": 0.96,
                "flags": [],
                "provider": "openlibrary",
                "provider_id": "/works/OL901234W",
                "cover_url": catalog_cover,
                "cover_provider": "openlibrary",
                "cover_provider_id": "/works/OL901234W",
            },
        )
        assert plan_before["is_catalog_cover"] is True

    observed_enrichment_covers: list[str] = []

    async def fake_fetch(_url):
        return "application/rss+xml", [
            {
                "title": "Catalog Guarded Book",
                "author": "Helena Park",
                "source_url": "https://blog.example/posts/2026-roundup",
                "cover_url": enclosure_cover,
            }
        ]

    async def inspect_enrichment(items, **_kwargs):
        for item in items:
            observed_enrichment_covers.append(str(item.get("cover_url") or ""))
        return items

    monkeypatch.setattr("afterword_engine.ingestion._fetch_and_parse_source", fake_fetch)
    monkeypatch.setattr("afterword_engine.ingestion.enrich_book_metadata", inspect_enrichment)

    assert asyncio.run(scan_source(row("SELECT * FROM sources WHERE id=?", (enclosure_sid,)))) == 1
    assert observed_enrichment_covers == [catalog_cover]

    with transaction() as con:
        # Direct _persist_scanned_candidate_items call with an enclosure image is also blocked by allow_cover_update.
        _persist_scanned_candidate_items(
            con,
            dict(con.execute("SELECT * FROM sources WHERE id=?", (enclosure_sid,)).fetchone()),
            [
                {
                    "title": "Catalog Guarded Book",
                    "author": "Helena Park",
                    "source_url": "https://blog.example/posts/2026-roundup",
                    "cover_url": enclosure_cover,
                    "_source_provided_fields": ["cover_url"],
                }
            ],
        )
        after_candidate = dict(con.execute("SELECT * FROM candidates WHERE id=?", (cid,)).fetchone())
        assert after_candidate["cover_url"] == catalog_cover
        cover_prov = [
            dict(r)
            for r in con.execute(
                "SELECT provider,provider_id FROM metadata_field_provenance "
                "WHERE entity_type='candidate' AND entity_id=? AND field='cover_url'",
                (cid,),
            ).fetchall()
        ]
        assert cover_prov == [{"provider": "openlibrary", "provider_id": "/works/OL901234W"}]
        plan_after = _plan_store_result(
            con,
            after_candidate,
            {
                "candidate_id": cid,
                "quality_status": "accepted",
                "quality_score": 0.96,
                "flags": [],
                "provider": "openlibrary",
                "provider_id": "/works/OL901234W",
                "cover_url": catalog_cover,
                "cover_provider": "openlibrary",
                "cover_provider_id": "/works/OL901234W",
            },
        )
        assert plan_after["is_catalog_cover"] is True

        # Also verify source-only cover priority guard & stale source provenance cleanup on valid upgrade.
        src_book_key = normalize_key("Source Owned Cover", "Julian Mercer")
        _persist_scanned_candidate_items(
            con,
            dict(con.execute("SELECT * FROM sources WHERE id=?", (enclosure_sid,)).fetchone()),
            [
                {
                    "title": "Source Owned Cover",
                    "author": "Julian Mercer",
                    "source_url": "https://blog.example/posts/julian",
                    "cover_url": "https://blog.example/covers/low.jpg",
                    "_source_provided_fields": ["cover_url"],
                }
            ],
        )
        # Higher-weight primary_sid upgrades the source cover and deletes stale blog.example provenance.
        _persist_scanned_candidate_items(
            con,
            dict(con.execute("SELECT * FROM sources WHERE id=?", (primary_sid,)).fetchone()),
            [
                {
                    "title": "Source Owned Cover",
                    "author": "Julian Mercer",
                    "source_url": "https://primary.example/books/julian",
                    "cover_url": "https://primary.example/covers/high.jpg",
                    "_source_provided_fields": ["cover_url"],
                }
            ],
        )
        # Subsequent lower-weight scan cannot overwrite the higher-priority source cover.
        _persist_scanned_candidate_items(
            con,
            dict(con.execute("SELECT * FROM sources WHERE id=?", (enclosure_sid,)).fetchone()),
            [
                {
                    "title": "Source Owned Cover",
                    "author": "Julian Mercer",
                    "source_url": "https://blog.example/posts/julian",
                    "cover_url": "https://blog.example/covers/low-2.jpg",
                    "_source_provided_fields": ["cover_url"],
                }
            ],
        )
        src_cand = dict(
            con.execute(
                "SELECT id,cover_url FROM candidates WHERE normalized_key=?",
                (src_book_key,),
            ).fetchone()
        )
        assert src_cand["cover_url"] == "https://primary.example/covers/high.jpg"
        src_prov = [
            dict(r)
            for r in con.execute(
                "SELECT provider,provider_id FROM metadata_field_provenance "
                "WHERE entity_type='candidate' AND entity_id=? AND field='cover_url'",
                (src_cand["id"],),
            ).fetchall()
        ]
        assert src_prov == [{"provider": "source", "provider_id": str(primary_sid)}]


def test_coverless_higher_weight_scan_preserves_enabled_publisher_cover_and_batches_large_sets(
    database, monkeypatch
):
    from afterword_engine.covers import fallback_cover_url, safe_cover_url
    from afterword_engine.main import recommendation_list
    from afterword_engine.quality import (
        _attach_catalog_provenance_flags,
        _candidate_fields_complete,
    )

    # Includes migrations 43 through 46 (and later migrations).
    assert MIGRATIONS[-1][0] >= 44
    monkeypatch.setattr("afterword_engine.main.enqueue_job", lambda *_args, **_kwargs: "job-stub")

    publisher_cover = "https://publisher.example/assets/covers/winter-harbor.jpg"
    items_by_url = {
        "https://publisher.example/new-releases": [
            {
                "title": "Winter Harbor",
                "author": "Sora Lind",
                "description": "A quiet maritime drama.",
                "release_date": "2026-05-12",
                "genres": ["Literary Fiction"],
                "source_url": "https://publisher.example/books/winter-harbor",
                "cover_url": publisher_cover,
            }
        ],
        "https://heavy-digest.example/feed": [
            {
                "title": "Winter Harbor",
                "author": "Sora Lind",
                "source_url": "https://heavy-digest.example/picks/winter-harbor",
                "cover_url": "",
            }
        ],
    }

    async def fake_fetch(url):
        return "application/json", [dict(entry) for entry in items_by_url[url]]

    async def no_enrichment(items, **_kwargs):
        return items

    monkeypatch.setattr("afterword_engine.ingestion._fetch_and_parse_source", fake_fetch)
    monkeypatch.setattr("afterword_engine.ingestion.enrich_book_metadata", no_enrichment)

    with transaction() as con:
        pub_sid = con.execute(
            "INSERT INTO sources(name,url,enabled,weight) VALUES(?,?,1,1.1) RETURNING id",
            ("Indie Publisher", "https://publisher.example/new-releases"),
        ).fetchone()[0]
        heavy_sid = con.execute(
            "INSERT INTO sources(name,url,enabled,weight) VALUES(?,?,1,2.4) RETURNING id",
            ("Coverless Heavy Picks", "https://heavy-digest.example/feed"),
        ).fetchone()[0]

    assert asyncio.run(scan_source(row("SELECT * FROM sources WHERE id=?", (pub_sid,)))) == 1
    assert asyncio.run(scan_source(row("SELECT * FROM sources WHERE id=?", (heavy_sid,)))) == 1

    cand = row("SELECT * FROM candidates WHERE title='Winter Harbor'")
    assert cand["source_id"] == heavy_sid
    assert cand["source_url"] == "https://heavy-digest.example/picks/winter-harbor"
    assert cand["cover_url"] == publisher_cover

    with transaction() as con:
        con.execute(
            "UPDATE candidates SET status='recommended',score=92.0 WHERE id=?",
            (cand["id"],),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.95,"
            "audit_version=?,provider='openlibrary',work_id='/works/OLWH1W' WHERE candidate_id=?",
            (QUALITY_VERSION, cand["id"]),
        )
        hydrated = _attach_catalog_provenance_flags([dict(cand)], con=con)[0]
        assert _candidate_fields_complete(hydrated) is True

    served = recommendation_list(status="recommended", limit=10)
    winter = next(item for item in served if item["id"] == cand["id"])
    assert winter["source_url"] == "https://heavy-digest.example/picks/winter-harbor"
    assert winter["cover_url"] == publisher_cover
    assert not winter["cover_url"].startswith("https://placehold.co/")
    assert "_enabled_cover_urls" not in winter

    # Credentialed or non-HTTPS source/cover URLs are rejected by _safe_parsed_cover_url.
    assert (
        safe_cover_url(
            "https://publisher.example/assets/covers/winter-harbor.jpg",
            "http://publisher.example/books/winter-harbor",
            "https://user:pass@publisher.example/new-releases",
        )
        == ""
    )

    # Disabling Indie Publisher removes publisher.example from enabled candidate_sources,
    # causing host-scoped cover validation to fall back to placehold.co cleanly.
    toggle_source(pub_sid)
    served_after_disable = recommendation_list(status="recommended", limit=10)
    winter_after_disable = next(
        item for item in served_after_disable if item["id"] == cand["id"]
    )
    assert winter_after_disable["cover_url"].startswith("https://placehold.co/")
    assert (
        fallback_cover_url(
            "Winter Harbor",
            "Sora Lind",
            publisher_cover,
            ["https://heavy-digest.example/picks/winter-harbor"],
            ["https://publisher.example/new-releases"],
        )
        == publisher_cover
    )

    # Re-enable Indie Publisher and verify >400 candidate batching across recompute and serving.
    toggle_source(pub_sid)
    bulk_ids: list[int] = []
    with transaction() as con:
        for idx in range(420):
            title = f"Batch Novel {idx}"
            author = f"Author {idx}"
            cid = con.execute(
                "INSERT INTO candidates(title,author,description,cover_url,source_url,source_id,"
                "release_date,genres,status,score,normalized_key) "
                "VALUES(?,?,?,?,?,?, '2026-06-01', ?, 'recommended', ?, ?) RETURNING id",
                (
                    title,
                    author,
                    "Batch description.",
                    publisher_cover,
                    f"https://publisher.example/books/batch-{idx}",
                    pub_sid,
                    json.dumps(["Literary Fiction"]),
                    80.0 - (idx * 0.01),
                    normalize_key(title, author),
                ),
            ).fetchone()[0]
            con.execute(
                "INSERT INTO candidate_sources(candidate_id,source_id,source_url) VALUES(?,?,?)",
                (cid, heavy_sid, f"https://heavy-digest.example/picks/batch-{idx}"),
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.9,"
                "provider='openlibrary',work_id=? WHERE candidate_id=?",
                (f"/works/OLBATCH{idx}W", cid),
            )
            bulk_ids.append(cid)
        recomputed = recompute_candidate_sources(con, bulk_ids)
        assert recomputed == 420

    served_bulk = recommendation_list(status="recommended", limit=450)
    assert len(served_bulk) >= 421
    sample_bulk = next(item for item in served_bulk if item["id"] == bulk_ids[-1])
    assert sample_bulk["source_url"] == "https://heavy-digest.example/picks/batch-419"
    assert sample_bulk["cover_url"] == publisher_cover


def test_recommendations_api_source_id_filter_and_pagination(database):
    from fastapi.testclient import TestClient

    from auth_helpers import authenticated_headers
    from afterword_engine import profiles
    from afterword_engine.main import app

    headers = authenticated_headers()
    api_token = profiles.create_profile_api_token("legacy", "source-filter-test")["token"]

    with transaction() as con:
        source_a = con.execute(
            "INSERT INTO sources(name,url,enabled,weight) VALUES('Source Alpha','https://alpha.example/feed',1,2.0) RETURNING id"
        ).fetchone()[0]
        source_b = con.execute(
            "INSERT INTO sources(name,url,enabled,weight) VALUES('Source Beta','https://beta.example/feed',1,1.0) RETURNING id"
        ).fetchone()[0]
        source_disabled = con.execute(
            "INSERT INTO sources(name,url,enabled,weight) VALUES('Source Paused','https://paused.example/feed',0,1.0) RETURNING id"
        ).fetchone()[0]

        # Book 1: primary source_a only (remove auto-created candidate_sources row to verify candidates.source_id fallback)
        book_a_only = con.execute(
            "INSERT INTO candidates(title,author,description,source_url,source_id,genres,status,score,normalized_key) "
            "VALUES('Alpha Only','Author A','Desc A','https://alpha.example/a',?,'[\"Fantasy\"]','recommended',95.0,'alpha only author a') RETURNING id",
            (source_a,),
        ).fetchone()[0]
        con.execute(
            "DELETE FROM candidate_sources WHERE candidate_id=?",
            (book_a_only,),
        )
        # Book 2: shared across source_a (higher weight, primary) and source_b (via candidate_sources)
        book_shared = con.execute(
            "INSERT INTO candidates(title,author,description,source_url,source_id,genres,status,score,normalized_key) "
            "VALUES('Shared Novel','Author S','Desc S','https://alpha.example/shared',?,'[\"Fantasy\"]','recommended',90.0,'shared novel author s') RETURNING id",
            (source_a,),
        ).fetchone()[0]
        con.execute(
            "INSERT OR REPLACE INTO candidate_sources(candidate_id,source_id,source_url) VALUES(?,?,?)",
            (book_shared, source_a, "https://alpha.example/shared"),
        )
        con.execute(
            "INSERT OR REPLACE INTO candidate_sources(candidate_id,source_id,source_url) VALUES(?,?,?)",
            (book_shared, source_b, "https://beta.example/shared"),
        )
        # Book 3: source_b only
        book_b_only = con.execute(
            "INSERT INTO candidates(title,author,description,source_url,source_id,genres,status,score,normalized_key) "
            "VALUES('Beta Only','Author B','Desc B','https://beta.example/b',?,'[\"Science Fiction\"]','recommended',85.0,'beta only author b') RETURNING id",
            (source_b,),
        ).fetchone()[0]
        con.execute(
            "INSERT OR REPLACE INTO candidate_sources(candidate_id,source_id,source_url) VALUES(?,?,?)",
            (book_b_only, source_b, "https://beta.example/b"),
        )
        # Book 4: disabled source only
        book_disabled = con.execute(
            "INSERT INTO candidates(title,author,description,source_url,source_id,genres,status,score,normalized_key) "
            "VALUES('Paused Only','Author P','Desc P','https://paused.example/p',?,'[\"Fantasy\"]','recommended',80.0,'paused only author p') RETURNING id",
            (source_disabled,),
        ).fetchone()[0]
        con.execute(
            "INSERT OR REPLACE INTO candidate_sources(candidate_id,source_id,source_url) VALUES(?,?,?)",
            (book_disabled, source_disabled, "https://paused.example/p"),
        )

        for idx, cid in enumerate((book_a_only, book_shared, book_b_only, book_disabled), start=1):
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.95,"
                "provider='openlibrary',work_id=? WHERE candidate_id=?",
                (f"/works/OLSRC{idx}W", cid),
            )

    client = TestClient(app, headers=headers)

    # Filtering by source_b returns both book_shared (via candidate_sources) and book_b_only,
    # attributed to Source Beta with accurate pagination headers.
    page1 = client.get(
        f"/api/recommendations?status=recommended&source_id={source_b}&limit=1&offset=0"
    )
    assert page1.status_code == 200
    assert page1.headers.get("X-Bookward-Has-More") == "true"
    run_id = page1.headers.get("X-Bookward-Recommendation-Run")
    assert run_id
    items1 = page1.json()
    assert len(items1) == 1
    assert items1[0]["id"] == book_shared
    assert items1[0]["source_id"] == source_b
    assert items1[0]["source_name"] == "Source Beta"
    assert items1[0]["source_url"] == "https://beta.example/shared"

    page2 = client.get(
        f"/api/recommendations?status=recommended&source_id={source_b}&limit=1&offset=1&seed_run_id={run_id}"
    )
    assert page2.status_code == 200
    assert page2.headers.get("X-Bookward-Has-More") == "false"
    items2 = page2.json()
    assert len(items2) == 1
    assert items2[0]["id"] == book_b_only
    assert items2[0]["source_id"] == source_b

    # Filtering by source_a returns book_a_only (via candidates.source_id fallback) and book_shared.
    alpha_resp = client.get(
        f"/api/recommendations?status=recommended&source_id={source_a}&limit=10"
    )
    assert alpha_resp.status_code == 200
    assert [item["id"] for item in alpha_resp.json()] == [book_a_only, book_shared]

    # Filtering by a disabled source returns an empty slate.
    paused_resp = client.get(
        f"/api/recommendations?status=recommended&source_id={source_disabled}&limit=10"
    )
    assert paused_resp.status_code == 200
    assert paused_resp.json() == []
    assert paused_resp.headers.get("X-Bookward-Has-More") == "false"

    # Public v1 endpoint also supports source_id and rejects non-positive source_id.
    v1_client = TestClient(app, headers={"Authorization": f"Bearer {api_token}"})
    v1_resp = v1_client.get(
        f"/api/v1/recommendations?status=recommended&source_id={source_b}&limit=10"
    )
    assert v1_resp.status_code == 200
    assert [item["id"] for item in v1_resp.json()] == [book_shared, book_b_only]

    bad_resp = client.get("/api/recommendations?status=recommended&source_id=0")
    assert bad_resp.status_code == 422


def test_candidate_user_link_retention_covers_all_candidate_foreign_keys(database):
    disposable_or_caller_guarded_refs = {
        ("association_evidence", "candidate_id"),
        ("candidate_quality", "candidate_id"),
        ("candidate_sources", "candidate_id"),
        ("digest_items", "candidate_id"),
        ("predicted_ratings", "candidate_id"),
        ("predicted_ratings_archive", "candidate_id"),
        ("recommendation_events", "candidate_id"),
        ("recommendation_impressions", "candidate_id"),
    }
    guarded_refs = set(CANDIDATE_USER_LINK_RETENTION_REFS)
    assert guarded_refs.isdisjoint(disposable_or_caller_guarded_refs)

    with connect() as con:
        table_names = [
            str(item["name"])
            for item in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
            ).fetchall()
        ]
        actual_refs = {
            (table_name, str(fk["from"]))
            for table_name in table_names
            for fk in con.execute(f'PRAGMA foreign_key_list("{table_name}")').fetchall()
            if fk["table"] == "candidates" and fk["to"] == "id"
        }

    known_refs = guarded_refs | disposable_or_caller_guarded_refs
    unguarded = actual_refs - known_refs
    stale = known_refs - actual_refs
    assert not unguarded, (
        "Foreign keys referencing candidates(id) must be guarded in "
        "CANDIDATE_USER_LINK_RETENTION_REFS or explicitly listed as disposable "
        f"cache/telemetry: {sorted(unguarded)}"
    )
    assert not stale, (
        "Stale candidate foreign-key entries found in retention/disposable lists: "
        f"{sorted(stale)}"
    )


def test_candidate_without_user_links_sql_handles_partial_schema_and_uses_indexes(database):
    partial_con = sqlite3.connect(":memory:")
    try:
        partial_con.execute("CREATE TABLE candidates (id INTEGER PRIMARY KEY)")
        assert candidate_without_user_links_sql(partial_con) == "1=1"
        partial_con.execute("CREATE TABLE feedback (id INTEGER PRIMARY KEY, candidate_id INTEGER)")
        partial_con.execute("INSERT INTO candidates(id) VALUES (1), (2)")
        partial_con.execute("INSERT INTO feedback(candidate_id) VALUES (1)")
        predicate = candidate_without_user_links_sql(partial_con)
        assert "feedback.candidate_id" in predicate
        assert "book_awards" not in predicate
        unlinked = [
            item[0]
            for item in partial_con.execute(
                f"SELECT id FROM candidates WHERE {predicate}"
            ).fetchall()
        ]
        assert unlinked == [2]
    finally:
        partial_con.close()

    with connect() as con:
        predicate = candidate_without_user_links_sql(con)
        plan_details = [
            str(item["detail"])
            for item in con.execute(
                f"EXPLAIN QUERY PLAN SELECT id FROM candidates WHERE {predicate}"
            ).fetchall()
        ]
    plan_text = "\n".join(plan_details)
    assert "idx_book_relationships_source_candidate" in plan_text
    assert "idx_book_relationships_target_candidate" in plan_text

