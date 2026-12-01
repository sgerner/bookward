from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from afterword_engine.config import settings
from afterword_engine.database import initialize
from afterword_engine.identity import read_metadata_identity_hash
from scripts.evaluate_organic_reads import evaluate_organic_reads


def _init_db(tmp_path: Path, monkeypatch, name: str = "organic.db") -> Path:
    db_path = tmp_path / name
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)
    return db_path


def _accept_candidate(
    con: sqlite3.Connection,
    candidate_id: int,
    *,
    provider: str = "openlibrary",
    work_id: str = "",
    isbn13: str = "",
    isbn10: str = "",
) -> None:
    con.execute(
        "UPDATE candidate_quality "
        "SET quality_status = 'accepted', provider = ?, work_id = ?, isbn13 = ?, isbn10 = ? "
        "WHERE candidate_id = ?",
        (provider, work_id, isbn13, isbn10, candidate_id),
    )


def test_evaluate_organic_reads_computes_pool_and_pre_read_ranks(
    tmp_path: Path, monkeypatch
) -> None:
    db_path = _init_db(tmp_path, monkeypatch)

    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    try:
        con.execute(
            "INSERT OR IGNORE INTO sources(id, name, url, kind, enabled) "
            "VALUES(999, 'List', 'https://example.com', 'rss', 1)"
        )
        con.execute(
            "INSERT INTO candidates(id, source_id, title, author, isbn13, normalized_key, created_at) "
            "VALUES(10, 999, 'Dune', 'Frank Herbert', '9780441172719', 'dune|frankherbert', '2026-09-22T00:00:00Z')"
        )
        _accept_candidate(con, 10, isbn13="9780441172719")
        con.execute(
            "INSERT INTO candidates(id, source_id, title, author, normalized_key, created_at) "
            "VALUES(11, 999, 'Foundation', 'Isaac Asimov', 'foundation|isaacasimov', '2026-09-22T00:00:00Z')"
        )
        _accept_candidate(con, 11)

        con.execute(
            "INSERT INTO recommendation_runs(id, policy, policy_version, candidate_count, created_at) "
            "VALUES('run-1', 'default', '1', 2, '2026-09-25T00:00:00Z')"
        )
        con.execute(
            "INSERT INTO recommendation_runs(id, policy, policy_version, candidate_count, created_at) "
            "VALUES('run-2', 'default', '1', 2, '2026-10-05T00:00:00Z')"
        )
        # Pre-read impression for Dune at rank 5
        con.execute(
            "INSERT INTO recommendation_impressions(run_id, candidate_id, rank, score, propensity, presented_at) "
            "VALUES('run-1', 10, 5, 81.2, 1.0, '2026-09-25T00:00:00Z')"
        )
        # Post-read impression for Foundation (read_at 2026-10-02, synced later via default created_at)
        con.execute(
            "INSERT INTO recommendation_impressions(run_id, candidate_id, rank, score, propensity, presented_at) "
            "VALUES('run-2', 11, 2, 88.0, 1.0, '2026-10-05T00:00:00Z')"
        )

        # Excluded: pre-cutoff read_at, manual_history, goodreads_csv, and demo
        # All use default SQLite space-separated CURRENT_TIMESTAMP for created_at.
        con.execute(
            "INSERT INTO reads(id, title, author, rating, read_at, source) "
            "VALUES(1, 'Old Book', 'Author A', 5, '2026-09-01', 'goodreads_rss')"
        )
        con.execute(
            "INSERT INTO reads(id, title, author, rating, read_at, source) "
            "VALUES(2, 'Manual Book', 'Author B', 5, '2026-10-01', 'manual_history')"
        )
        con.execute(
            "INSERT INTO reads(id, title, author, rating, read_at, source) "
            "VALUES(6, 'CSV Export Book', 'Author D', 5, '2026-10-01', 'goodreads_csv')"
        )
        con.execute(
            "INSERT INTO reads(id, title, author, rating, source) "
            "VALUES(7, 'Seed Demo Book', 'Author E', 5, 'demo')"
        )

        # Included organic reads with default SQLite reads.created_at timestamps
        con.execute(
            "INSERT INTO reads(id, title, author, rating, read_at, isbn, source) "
            "VALUES(3, 'Dune (Deluxe Edition)', 'Frank Herbert', 5, '2026-10-01', '9780441172719', 'goodreads_rss')"
        )
        con.execute(
            "INSERT INTO reads(id, title, author, rating, read_at, source) "
            "VALUES(4, 'Foundation', 'Isaac Asimov', 3, '2026-10-02', 'goodreads_rss')"
        )
        con.execute(
            "INSERT INTO reads(id, title, author, rating, source) "
            "VALUES(5, 'Unseen Gem', 'Author C', 4, 'goodreads_rss')"
        )
        con.commit()
    finally:
        con.close()

    report = evaluate_organic_reads(db_path, since="2026-09-21")
    assert "all_ranked" not in report
    assert "low_or_mid_ranked" not in report
    assert report["total_organic_reads"] == 3
    assert report["in_pool_count"] == 2
    assert report["in_pool_rate"] == 0.6667
    assert report["pre_read_ranked_count"] == 1
    assert report["all_completed"]["count"] == 1
    assert report["all_completed"]["median_rank"] == 5
    assert report["all_completed"]["hit_at_8"] == 1
    assert report["all_completed"]["mrr"] == 0.2
    assert report["high_rated_ranked"]["count"] == 1
    assert report["neutral_rated_ranked"]["count"] == 0
    assert report["disliked_ranked"]["count"] == 0
    assert report["unrated_ranked"]["count"] == 0


def test_same_day_iso_runs_and_delayed_sync_start_of_day_cutoff(
    tmp_path: Path, monkeypatch
) -> None:
    db_path = _init_db(tmp_path, monkeypatch, "cutoffs.db")

    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    try:
        con.execute(
            "INSERT INTO sources(id, name, url, kind, enabled) "
            "VALUES(999, 'Feed', 'https://example.com/feed', 'rss', 1)"
        )
        for cid, title in (
            (10, "Same Day Empty ReadAt"),
            (11, "Same Day Date ReadAt"),
            (12, "Delayed Sync Date ReadAt"),
            (13, "Default Timestamp Read"),
        ):
            con.execute(
                "INSERT INTO candidates(id, source_id, title, author, normalized_key, created_at) "
                "VALUES(?, 999, ?, 'Author', ?, '2026-09-22 08:00:00')",
                (cid, title, f"{title.lower()}|author"),
            )
            _accept_candidate(con, cid)

        # Candidate 10: empty read_at, SQLite space-separated created_at on 2026-10-10 18:00:00.
        # Morning ISO 'T' run must match despite 'T' > ' ' in raw ASCII order; evening run must not.
        con.execute(
            "INSERT INTO recommendation_runs(id, policy, policy_version, candidate_count, created_at) "
            "VALUES('run-morning', 'default', '1', 4, '2026-10-10T09:00:00+00:00')"
        )
        con.execute(
            "INSERT INTO recommendation_runs(id, policy, policy_version, candidate_count, created_at) "
            "VALUES('run-evening', 'default', '1', 4, '2026-10-10T21:00:00+00:00')"
        )
        con.execute(
            "INSERT INTO recommendation_impressions(run_id, candidate_id, rank, score, propensity, presented_at) "
            "VALUES('run-morning', 10, 4, 84.0, 1.0, '2026-10-10T09:00:00+00:00')"
        )
        con.execute(
            "INSERT INTO recommendation_impressions(run_id, candidate_id, rank, score, propensity, presented_at) "
            "VALUES('run-evening', 10, 1, 95.0, 1.0, '2026-10-10T21:00:00+00:00')"
        )
        con.execute(
            "INSERT INTO reads(id, title, author, rating, read_at, source, created_at) "
            "VALUES(1, 'Same Day Empty ReadAt', 'Author', 5, NULL, 'goodreads_rss', '2026-10-10 18:00:00')"
        )

        # Candidate 11: date-only read_at on the same UTC day as reads.created_at uses reads.created_at.
        con.execute(
            "INSERT INTO recommendation_impressions(run_id, candidate_id, rank, score, propensity, presented_at) "
            "VALUES('run-morning', 11, 6, 79.0, 1.0, '2026-10-10T09:00:00+00:00')"
        )
        con.execute(
            "INSERT INTO recommendation_impressions(run_id, candidate_id, rank, score, propensity, presented_at) "
            "VALUES('run-evening', 11, 2, 91.0, 1.0, '2026-10-10T21:00:00+00:00')"
        )
        con.execute(
            "INSERT INTO reads(id, title, author, rating, read_at, source, created_at) "
            "VALUES(2, 'Same Day Date ReadAt', 'Author', 4, '2026-10-10', 'goodreads_rss', '2026-10-10 18:00:00')"
        )

        # Candidate 12: delayed sync (read_at 2026-10-10, synced 2026-10-14) uses start-of-day UTC,
        # so both same-day (2026-10-10T09:00:00+00:00) and post-read pre-sync runs are excluded,
        # while a strictly prior-day run (2026-10-09T23:30:00+00:00) is kept.
        con.execute(
            "INSERT INTO recommendation_runs(id, policy, policy_version, candidate_count, created_at) "
            "VALUES('run-prior-day', 'default', '1', 4, '2026-10-09T23:30:00+00:00')"
        )
        con.execute(
            "INSERT INTO recommendation_runs(id, policy, policy_version, candidate_count, created_at) "
            "VALUES('run-between-read-and-sync', 'default', '1', 4, '2026-10-12T12:00:00+00:00')"
        )
        con.execute(
            "INSERT INTO recommendation_impressions(run_id, candidate_id, rank, score, propensity, presented_at) "
            "VALUES('run-prior-day', 12, 12, 72.0, 1.0, '2026-10-09T23:30:00+00:00')"
        )
        con.execute(
            "INSERT INTO recommendation_impressions(run_id, candidate_id, rank, score, propensity, presented_at) "
            "VALUES('run-morning', 12, 3, 88.0, 1.0, '2026-10-10T09:00:00+00:00')"
        )
        con.execute(
            "INSERT INTO recommendation_impressions(run_id, candidate_id, rank, score, propensity, presented_at) "
            "VALUES('run-between-read-and-sync', 12, 1, 94.0, 1.0, '2026-10-12T12:00:00+00:00')"
        )
        con.execute(
            "INSERT INTO reads(id, title, author, rating, read_at, source, created_at) "
            "VALUES(3, 'Delayed Sync Date ReadAt', 'Author', 5, '2026-10-10', 'goodreads_rss', '2026-10-14 08:00:00')"
        )

        # Candidate 13: default SQLite CURRENT_TIMESTAMP read with an ISO 'T' run 1 microsecond earlier.
        con.execute(
            "INSERT INTO reads(id, title, author, rating, source) "
            "VALUES(4, 'Default Timestamp Read', 'Author', 5, 'manual')"
        )
        default_created = con.execute(
            "SELECT created_at FROM reads WHERE id = 4"
        ).fetchone()["created_at"]
        created_utc = datetime.fromisoformat(default_created).replace(tzinfo=timezone.utc)
        prior_iso = (created_utc - timedelta(microseconds=1)).isoformat()
        con.execute(
            "INSERT INTO recommendation_runs(id, policy, policy_version, candidate_count, created_at) "
            "VALUES('run-default-ts', 'default', '1', 4, ?)",
            (prior_iso,),
        )
        con.execute(
            "INSERT INTO recommendation_impressions(run_id, candidate_id, rank, score, propensity, presented_at) "
            "VALUES('run-default-ts', 13, 7, 80.5, 1.0, ?)",
            (prior_iso,),
        )

        # Non-empty malformed read_at must NOT fall back to created_at.
        con.execute(
            "INSERT INTO reads(id, title, author, rating, read_at, source) "
            "VALUES(5, 'Malformed Read Date', 'Author', 5, 'not-a-date', 'goodreads_rss')"
        )
        con.commit()
    finally:
        con.close()

    report = evaluate_organic_reads(db_path, since="2026-09-21")
    by_title = {item["title"]: item for item in report["reads"]}
    assert "Malformed Read Date" not in by_title
    assert by_title["Same Day Empty ReadAt"]["pre_read_rank"] == 4
    assert by_title["Same Day Date ReadAt"]["pre_read_rank"] == 6
    assert by_title["Delayed Sync Date ReadAt"]["pre_read_rank"] == 12
    assert by_title["Default Timestamp Read"]["pre_read_rank"] == 7


def test_pool_filters_ineligible_or_post_read_candidates_and_matches_audited_keys(
    tmp_path: Path, monkeypatch
) -> None:
    db_path = _init_db(tmp_path, monkeypatch, "pool.db")

    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    try:
        con.execute(
            "INSERT INTO sources(id, name, url, kind, enabled) "
            "VALUES(999, 'Enabled Feed', 'https://example.com/enabled', 'rss', 1)"
        )
        con.execute(
            "INSERT INTO sources(id, name, url, kind, enabled) "
            "VALUES(998, 'Disabled Feed', 'https://example.com/disabled', 'rss', 0)"
        )

        # 1. Rejected quality_status candidate -> excluded
        con.execute(
            "INSERT INTO candidates(id, source_id, title, author, normalized_key, created_at) "
            "VALUES(20, 999, 'Rejected Book', 'Author R', 'rejectedbook|authorr', '2026-09-22 00:00:00')"
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status = 'rejected' WHERE candidate_id = 20"
        )

        # 2. Pending quality_status candidate (default trigger status) -> excluded
        con.execute(
            "INSERT INTO candidates(id, source_id, title, author, normalized_key, created_at) "
            "VALUES(21, 999, 'Pending Book', 'Author P', 'pendingbook|authorp', '2026-09-22 00:00:00')"
        )

        # 3. Disabled source candidate (even if accepted) -> excluded
        con.execute(
            "INSERT INTO candidates(id, source_id, title, author, normalized_key, created_at) "
            "VALUES(22, 998, 'Disabled Source Book', 'Author D', 'disabledsourcebook|authord', '2026-09-22 00:00:00')"
        )
        _accept_candidate(con, 22)

        # 4. Post-read candidate (created after delayed-sync read_at start-of-day) -> excluded from in_pool
        con.execute(
            "INSERT INTO candidates(id, source_id, title, author, normalized_key, created_at) "
            "VALUES(23, 999, 'Post Read Discovery', 'Author L', 'postreaddiscovery|authorl', '2026-10-02T10:00:00Z')"
        )
        _accept_candidate(con, 23)

        # 5. Candidate matched via audited quality_isbn13 when c.isbn13 is empty
        con.execute(
            "INSERT INTO candidates(id, source_id, title, author, normalized_key, created_at) "
            "VALUES(24, 999, 'Completely Different Feed Title', 'Wrong Byline', 'diff|wrong', '2026-09-22 00:00:00')"
        )
        _accept_candidate(con, 24, isbn13="9780143127741")

        # 6. Candidate matched via audited quality_work_id + read_metadata projection
        con.execute(
            "INSERT INTO candidates(id, source_id, title, author, normalized_key, created_at) "
            "VALUES(25, 999, 'Translated Feed Edition', 'Another Form', 'trans|form', '2026-09-22 00:00:00')"
        )
        _accept_candidate(con, 25, provider="openlibrary", work_id="/works/OL424242W")

        # 7. Candidate matched via Open Library work URL in c.source_url
        con.execute(
            "INSERT INTO candidates(id, source_id, title, author, source_url, normalized_key, created_at) "
            "VALUES(26, 999, 'Alt Catalog Entry', 'Alt Author', 'https://openlibrary.org/works/OL999999W', 'alt|alt', '2026-09-22 00:00:00')"
        )
        _accept_candidate(con, 26, provider="", work_id="")

        # 8. Candidate with work_id matched against stale read_metadata (bad identity_hash) -> must NOT match
        con.execute(
            "INSERT INTO candidates(id, source_id, title, author, normalized_key, created_at) "
            "VALUES(27, 999, 'Unrelated Candidate', 'Unrelated Author', 'unrel|unrel', '2026-09-22 00:00:00')"
        )
        _accept_candidate(con, 27, provider="openlibrary", work_id="/works/OL777777W")

        # Reads (using default SQLite reads.created_at)
        con.execute(
            "INSERT INTO reads(id, title, author, rating, read_at, source) "
            "VALUES(1, 'Rejected Book', 'Author R', 5, '2026-10-05', 'goodreads_rss')"
        )
        con.execute(
            "INSERT INTO reads(id, title, author, rating, read_at, source) "
            "VALUES(2, 'Pending Book', 'Author P', 5, '2026-10-05', 'goodreads_rss')"
        )
        con.execute(
            "INSERT INTO reads(id, title, author, rating, read_at, source) "
            "VALUES(3, 'Disabled Source Book', 'Author D', 5, '2026-10-05', 'goodreads_rss')"
        )
        con.execute(
            "INSERT INTO reads(id, title, author, rating, read_at, source) "
            "VALUES(4, 'Post Read Discovery', 'Author L', 5, '2026-10-02', 'goodreads_rss')"
        )
        con.execute(
            "INSERT INTO reads(id, title, author, rating, read_at, isbn, source) "
            "VALUES(5, 'Audited ISBN Read', 'Real Author', 4, '2026-10-05', '0143127748', 'goodreads_rss')"
        )
        con.execute(
            "INSERT INTO reads(id, title, author, rating, read_at, source) "
            "VALUES(6, 'Metadata Work Read', 'Real Author Two', 5, '2026-10-05', 'goodreads_rss')"
        )
        read_6 = dict(con.execute("SELECT * FROM reads WHERE id = 6").fetchone())
        con.execute(
            "INSERT INTO read_metadata(read_id, verified_work_id, identity_provider, identity_provider_id, identity_hash) "
            "VALUES(6, '/works/OL424242W', 'openlibrary', '/works/OL424242W', ?)",
            (read_metadata_identity_hash(read_6),),
        )
        con.execute(
            "INSERT INTO reads(id, title, author, rating, read_at, source, openlibrary_work_id) "
            "VALUES(7, 'Source URL Work Read', 'Real Author Three', 4, '2026-10-05', 'goodreads_rss', '/works/OL999999W')"
        )
        con.execute(
            "INSERT INTO reads(id, title, author, rating, read_at, source) "
            "VALUES(8, 'Stale Metadata Read', 'Real Author Four', 4, '2026-10-05', 'goodreads_rss')"
        )
        con.execute(
            "INSERT INTO read_metadata(read_id, verified_work_id, identity_provider, identity_provider_id, identity_hash) "
            "VALUES(8, '/works/OL777777W', 'openlibrary', '/works/OL777777W', 'stale-hash')"
        )
        con.commit()
    finally:
        con.close()

    report = evaluate_organic_reads(db_path, since="2026-09-21")
    by_title = {item["title"]: item["in_pool"] for item in report["reads"]}
    assert by_title == {
        "Rejected Book": False,
        "Pending Book": False,
        "Disabled Source Book": False,
        "Post Read Discovery": False,
        "Audited ISBN Read": True,
        "Metadata Work Read": True,
        "Source URL Work Read": True,
        "Stale Metadata Read": False,
    }
    assert report["total_organic_reads"] == 8
    assert report["in_pool_count"] == 3


def test_separates_completion_and_rating_enjoyment_cohorts(
    tmp_path: Path, monkeypatch
) -> None:
    db_path = _init_db(tmp_path, monkeypatch, "cohorts.db")

    con = sqlite3.connect(db_path)
    try:
        con.execute(
            "INSERT INTO sources(id, name, url, kind, enabled) "
            "VALUES(999, 'Feed', 'https://example.com/feed', 'rss', 1)"
        )
        con.execute(
            "INSERT INTO recommendation_runs(id, policy, policy_version, candidate_count, created_at) "
            "VALUES('run-1', 'default', '1', 6, '2026-09-25T00:00:00Z')"
        )

        # (id, title, rating, pre_read_rank)
        fixtures = [
            (1, "Loved Five Star", 5.0, 2),
            (2, "Liked Four Star", 4.0, 8),
            (3, "Neutral Three Star", 3.0, 15),
            (4, "Disliked Two Star", 2.0, 20),
            (5, "Hated One Star", 1.0, 4),
            (6, "Unrated Completion", None, 6),
        ]
        for idx, title, rating, rank in fixtures:
            cand_id = 100 + idx
            con.execute(
                "INSERT INTO candidates(id, source_id, title, author, normalized_key, created_at) "
                "VALUES(?, 999, ?, 'Author', ?, '2026-09-22 00:00:00')",
                (cand_id, title, f"{title.lower()}|author"),
            )
            _accept_candidate(con, cand_id)
            con.execute(
                "INSERT INTO recommendation_impressions(run_id, candidate_id, rank, score, propensity, presented_at) "
                "VALUES('run-1', ?, ?, 80.0, 1.0, '2026-09-25T00:00:00Z')",
                (cand_id, rank),
            )
            con.execute(
                "INSERT INTO reads(id, title, author, rating, read_at, source) "
                "VALUES(?, ?, 'Author', ?, '2026-10-05', 'goodreads_rss')",
                (idx, title, rating),
            )
        con.commit()
    finally:
        con.close()

    report = evaluate_organic_reads(db_path, since="2026-09-21")
    assert report["total_organic_reads"] == 6
    assert report["in_pool_count"] == 6
    assert report["pre_read_ranked_count"] == 6

    # Completion cohorts
    assert report["all_completed"]["count"] == 6
    assert report["all_completed"]["hit_at_8"] == 4  # ranks 2, 8, 4, 6
    assert report["unrated_ranked"] == {
        "count": 1,
        "median_rank": 6,
        "hit_at_8": 1,
        "hit_at_24": 1,
        "mrr": round(1.0 / 6.0, 4),
    }

    # Enjoyment cohorts: 1-star rank 4 hit must ONLY appear in disliked_ranked, never high_rated_ranked
    assert report["high_rated_ranked"] == {
        "count": 2,
        "median_rank": 5.0,
        "hit_at_8": 2,
        "hit_at_24": 2,
        "mrr": round((1.0 / 2.0 + 1.0 / 8.0) / 2.0, 4),
    }
    assert report["neutral_rated_ranked"] == {
        "count": 1,
        "median_rank": 15,
        "hit_at_8": 0,
        "hit_at_24": 1,
        "mrr": round(1.0 / 15.0, 4),
    }
    assert report["disliked_ranked"] == {
        "count": 2,
        "median_rank": 12.0,
        "hit_at_8": 1,
        "hit_at_24": 2,
        "mrr": round((1.0 / 20.0 + 1.0 / 4.0) / 2.0, 4),
    }


def test_asymmetric_matching_excludes_unread_series_sequels_while_keeping_bare_editions(
    tmp_path: Path, monkeypatch
) -> None:
    db_path = _init_db(tmp_path, monkeypatch, "sequels.db")

    con = sqlite3.connect(db_path)
    try:
        con.execute(
            "INSERT INTO sources(id, name, url, kind, enabled) "
            "VALUES(999, 'Feed', 'https://example.com/feed', 'rss', 1)"
        )
        con.execute(
            "INSERT INTO candidates(id, source_id, title, author, normalized_key, created_at) "
            "VALUES(10, 999, 'The Dark Tower: The Drawing of the Three', 'Stephen King', 'dt2|king', '2026-09-22 00:00:00')"
        )
        _accept_candidate(con, 10)
        con.execute(
            "INSERT INTO candidates(id, source_id, title, author, normalized_key, created_at) "
            "VALUES(11, 999, 'The Broken Earth', 'N. K. Jemisin', 'be|jemisin', '2026-09-22 00:00:00')"
        )
        _accept_candidate(con, 11)

        con.execute(
            "INSERT INTO recommendation_runs(id, policy, policy_version, candidate_count, created_at) "
            "VALUES('run-1', 'default', '1', 2, '2026-09-25T00:00:00Z')"
        )
        con.execute(
            "INSERT INTO recommendation_impressions(run_id, candidate_id, rank, score, propensity, presented_at) "
            "VALUES('run-1', 10, 1, 95.0, 1.0, '2026-09-25T00:00:00Z')"
        )
        con.execute(
            "INSERT INTO recommendation_impressions(run_id, candidate_id, rank, score, propensity, presented_at) "
            "VALUES('run-1', 11, 3, 88.0, 1.0, '2026-09-25T00:00:00Z')"
        )

        # Read volume 1 ("The Gunslinger") must NOT falsely match volume 2 ("The Drawing of the Three").
        con.execute(
            "INSERT INTO reads(id, title, author, rating, read_at, source, created_at) "
            "VALUES(1, 'The Dark Tower: The Gunslinger', 'Stephen King', 5, '2026-10-05', 'goodreads_rss', '2026-10-05 20:00:00')"
        )
        # Subtitled read ("The Broken Earth: The Obelisk Gate") still matches bare edition ("The Broken Earth").
        con.execute(
            "INSERT INTO reads(id, title, author, rating, read_at, source, created_at) "
            "VALUES(2, 'The Broken Earth: The Obelisk Gate', 'N. K. Jemisin', 5, '2026-10-05', 'goodreads_rss', '2026-10-05 20:00:00')"
        )
        con.commit()
    finally:
        con.close()

    report = evaluate_organic_reads(db_path, since="2026-09-21")
    by_title = {item["title"]: item for item in report["reads"]}
    assert by_title["The Dark Tower: The Gunslinger"]["in_pool"] is False
    assert by_title["The Dark Tower: The Gunslinger"]["pre_read_rank"] is None
    assert by_title["The Broken Earth: The Obelisk Gate"]["in_pool"] is True
    assert by_title["The Broken Earth: The Obelisk Gate"]["pre_read_rank"] == 3


def test_recovers_next_day_nightly_rss_sync_hits_and_excludes_post_midnight_or_late_syncs(
    tmp_path: Path, monkeypatch
) -> None:
    db_path = _init_db(tmp_path, monkeypatch, "nightly_rss_cutoff.db")

    con = sqlite3.connect(db_path)
    try:
        con.execute(
            "INSERT INTO sources(id, name, url, kind, enabled) "
            "VALUES(999, 'Feed', 'https://example.com/feed', 'rss', 1)"
        )
        # Candidate 10 discovered on read day (2026-10-10 14:00:00 UTC) and served on 2026-10-10 19:30:00 UTC,
        # then served again post-midnight on 2026-10-11 01:15:00 UTC right before the 02:00 UTC Goodreads RSS sync.
        con.execute(
            "INSERT INTO candidates(id, source_id, title, author, normalized_key, created_at) "
            "VALUES(10, 999, 'Nightly RSS Synced Book', 'Author N', 'nightly|authorn', '2026-10-10 14:00:00')"
        )
        _accept_candidate(con, 10)
        # Candidate 11 discovered earlier, read on 2026-10-10, but synced outside the nightly window (2026-10-11 14:00:00).
        con.execute(
            "INSERT INTO candidates(id, source_id, title, author, normalized_key, created_at) "
            "VALUES(11, 999, 'Afternoon Synced Book', 'Author A', 'afternoon|authora', '2026-10-08 08:00:00')"
        )
        _accept_candidate(con, 11)

        con.execute(
            "INSERT INTO recommendation_runs(id, policy, policy_version, candidate_count, created_at) "
            "VALUES('run-prior-day', 'default', '1', 2, '2026-10-09T20:00:00Z')"
        )
        con.execute(
            "INSERT INTO recommendation_runs(id, policy, policy_version, candidate_count, created_at) "
            "VALUES('run-read-day', 'default', '1', 2, '2026-10-10T19:30:00Z')"
        )
        con.execute(
            "INSERT INTO recommendation_runs(id, policy, policy_version, candidate_count, created_at) "
            "VALUES('run-post-midnight', 'default', '1', 2, '2026-10-11T01:15:00Z')"
        )

        con.execute(
            "INSERT INTO recommendation_impressions(run_id, candidate_id, rank, score, propensity, presented_at) "
            "VALUES('run-read-day', 10, 5, 86.0, 1.0, '2026-10-10T19:30:00Z')"
        )
        con.execute(
            "INSERT INTO recommendation_impressions(run_id, candidate_id, rank, score, propensity, presented_at) "
            "VALUES('run-post-midnight', 10, 1, 96.0, 1.0, '2026-10-11T01:15:00Z')"
        )
        con.execute(
            "INSERT INTO recommendation_impressions(run_id, candidate_id, rank, score, propensity, presented_at) "
            "VALUES('run-prior-day', 11, 9, 77.0, 1.0, '2026-10-09T20:00:00Z')"
        )
        con.execute(
            "INSERT INTO recommendation_impressions(run_id, candidate_id, rank, score, propensity, presented_at) "
            "VALUES('run-read-day', 11, 2, 91.0, 1.0, '2026-10-10T19:30:00Z')"
        )

        con.execute(
            "INSERT INTO reads(id, title, author, rating, read_at, source, created_at) "
            "VALUES(1, 'Nightly RSS Synced Book', 'Author N', 5, 'Sat, 10 Oct 2026 00:00:00 +0000', 'goodreads_rss', '2026-10-11 02:05:00')"
        )
        con.execute(
            "INSERT INTO reads(id, title, author, rating, read_at, source, created_at) "
            "VALUES(2, 'Afternoon Synced Book', 'Author A', 4, '2026-10-10', 'goodreads_rss', '2026-10-11 14:00:00')"
        )
        con.commit()
    finally:
        con.close()

    report = evaluate_organic_reads(db_path, since="2026-09-21")
    by_title = {item["title"]: item for item in report["reads"]}
    assert by_title["Nightly RSS Synced Book"]["in_pool"] is True
    assert by_title["Nightly RSS Synced Book"]["pre_read_rank"] == 5
    assert by_title["Afternoon Synced Book"]["in_pool"] is True
    assert by_title["Afternoon Synced Book"]["pre_read_rank"] == 9


def test_recovers_rotated_sources_one_time_scans_coauthors_and_apple_books_ids(
    tmp_path: Path, monkeypatch
) -> None:
    db_path = _init_db(tmp_path, monkeypatch, "recovered_hits.db")

    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    try:
        con.execute(
            "INSERT INTO sources(id, name, url, kind, enabled, lifecycle) "
            "VALUES(999, 'Active Feed', 'https://example.com/active', 'rss', 1, 'permanent')"
        )
        con.execute(
            "INSERT INTO sources(id, name, url, kind, enabled, lifecycle) "
            "VALUES(998, 'Disabled Association', 'association://seed', 'web', 0, 'permanent')"
        )
        con.execute(
            "INSERT INTO sources(id, name, url, kind, enabled, lifecycle) "
            "VALUES(997, 'Completed One-Time Scan', 'onetime://scan', 'web', 0, 'one_time')"
        )

        # 1. Rotated candidate whose source_id became NULL after feed rotation.
        con.execute(
            "INSERT INTO candidates(id, source_id, title, author, status, normalized_key, created_at) "
            "VALUES(30, NULL, 'Rotated Feed Book', 'Author Rot', 'new', 'rot|authorrot', '2026-09-22 00:00:00')"
        )
        _accept_candidate(con, 30)

        # 2. Candidate demoted onto disabled secondary source (998) after being served in a prior run.
        con.execute(
            "INSERT INTO candidates(id, source_id, title, author, status, normalized_key, created_at) "
            "VALUES(31, 998, 'Served Before Rotation Book', 'Author Dem', 'new', 'dem|authordem', '2026-09-22 00:00:00')"
        )
        _accept_candidate(con, 31)

        # 3. Unserved 'new' candidate from disabled permanent source (998) -> must remain excluded.
        con.execute(
            "INSERT INTO candidates(id, source_id, title, author, status, normalized_key, created_at) "
            "VALUES(32, 998, 'Never Active Disabled Book', 'Author Dis', 'new', 'dis|authordis', '2026-09-22 00:00:00')"
        )
        _accept_candidate(con, 32)

        # 4. Candidate from completed one_time scan (enabled=0, lifecycle='one_time', status='new').
        con.execute(
            "INSERT INTO candidates(id, source_id, title, author, status, normalized_key, created_at) "
            "VALUES(33, 997, 'One Time Scan Discovery', 'Author OneTime', 'new', 'ot|authorot', '2026-09-22 00:00:00')"
        )
        _accept_candidate(con, 33)

        # 5. Single-byline candidate matched against co-authored read via reads.additional_authors.
        con.execute(
            "INSERT INTO candidates(id, source_id, title, author, status, normalized_key, created_at) "
            "VALUES(34, 999, 'This Is How You Lose the Time War', 'Max Gladstone', 'recommended', 'timewar|gladstone', '2026-09-22 00:00:00')"
        )
        _accept_candidate(con, 34)

        # 6. Apple Books candidate with empty work_id and provider_id='1440858654'.
        con.execute(
            "INSERT INTO candidates(id, source_id, title, author, status, normalized_key, created_at) "
            "VALUES(35, 999, 'Catalog Apple Edition', 'Catalog Apple Author', 'recommended', 'apple|cat', '2026-09-22 00:00:00')"
        )
        con.execute(
            "UPDATE candidate_quality "
            "SET quality_status = 'accepted', provider = 'apple_books', work_id = '', provider_id = '1440858654' "
            "WHERE candidate_id = 35"
        )

        # 7. Stale Apple Books metadata hash -> must NOT match.
        con.execute(
            "INSERT INTO candidates(id, source_id, title, author, status, normalized_key, created_at) "
            "VALUES(36, 999, 'Stale Apple Candidate', 'Stale Apple Author', 'recommended', 'apple|stale', '2026-09-22 00:00:00')"
        )
        con.execute(
            "UPDATE candidate_quality "
            "SET quality_status = 'accepted', provider = 'apple_books', work_id = '', provider_id = '9999999999' "
            "WHERE candidate_id = 36"
        )

        con.execute(
            "INSERT INTO recommendation_runs(id, policy, policy_version, candidate_count, created_at) "
            "VALUES('run-pre', 'default', '1', 4, '2026-09-25T00:00:00Z')"
        )
        for cid, rank in ((30, 3), (31, 6), (34, 2), (35, 4)):
            con.execute(
                "INSERT INTO recommendation_impressions(run_id, candidate_id, rank, score, propensity, presented_at) "
                "VALUES('run-pre', ?, ?, 85.0, 1.0, '2026-09-25T00:00:00Z')",
                (cid, rank),
            )

        con.execute(
            "INSERT INTO reads(id, title, author, rating, read_at, source, created_at) "
            "VALUES(1, 'Rotated Feed Book', 'Author Rot', 5, '2026-10-05', 'goodreads_rss', '2026-10-05 18:00:00')"
        )
        con.execute(
            "INSERT INTO reads(id, title, author, rating, read_at, source, created_at) "
            "VALUES(2, 'Served Before Rotation Book', 'Author Dem', 4, '2026-10-05', 'goodreads_rss', '2026-10-05 18:00:00')"
        )
        con.execute(
            "INSERT INTO reads(id, title, author, rating, read_at, source, created_at) "
            "VALUES(3, 'Never Active Disabled Book', 'Author Dis', 5, '2026-10-05', 'goodreads_rss', '2026-10-05 18:00:00')"
        )
        con.execute(
            "INSERT INTO reads(id, title, author, rating, read_at, source, created_at) "
            "VALUES(4, 'One Time Scan Discovery', 'Author OneTime', 4, '2026-10-05', 'goodreads_rss', '2026-10-05 18:00:00')"
        )
        con.execute(
            "INSERT INTO reads(id, title, author, additional_authors, rating, read_at, source, created_at) "
            "VALUES(5, 'This Is How You Lose the Time War', 'Amal El-Mohtar', 'Max Gladstone', 5, '2026-10-05', 'goodreads_rss', '2026-10-05 18:00:00')"
        )
        con.execute(
            "INSERT INTO reads(id, title, author, rating, read_at, isbn, source, created_at) "
            "VALUES(6, 'Apple Verified Read', 'Real Apple Author', 5, '2026-10-05', '9780525559474', 'goodreads_rss', '2026-10-05 18:00:00')"
        )
        apple_read = dict(con.execute("SELECT * FROM reads WHERE id = 6").fetchone())
        con.execute(
            "INSERT INTO read_metadata(read_id, verified_work_id, identity_provider, identity_provider_id, identity_hash) "
            "VALUES(6, '', 'apple_books', '1440858654', ?)",
            (read_metadata_identity_hash(apple_read),),
        )
        con.execute(
            "INSERT INTO reads(id, title, author, rating, read_at, source, created_at) "
            "VALUES(7, 'Stale Apple Metadata Read', 'Other Apple Author', 4, '2026-10-05', 'goodreads_rss', '2026-10-05 18:00:00')"
        )
        con.execute(
            "INSERT INTO read_metadata(read_id, verified_work_id, identity_provider, identity_provider_id, identity_hash) "
            "VALUES(7, '', 'apple_books', '9999999999', 'stale-hash')"
        )
        con.commit()
    finally:
        con.close()

    report = evaluate_organic_reads(db_path, since="2026-09-21")
    by_title = {item["title"]: (item["in_pool"], item["pre_read_rank"]) for item in report["reads"]}
    assert by_title == {
        "Rotated Feed Book": (True, 3),
        "Served Before Rotation Book": (True, 6),
        "Never Active Disabled Book": (False, None),
        "One Time Scan Discovery": (True, None),
        "This Is How You Lose the Time War": (True, 2),
        "Apple Verified Read": (True, 4),
        "Stale Apple Metadata Read": (False, None),
    }


def test_evaluate_organic_reads_invariant_under_dedupe_and_projects_coauthor_and_apple_keys(
    tmp_path: Path, monkeypatch
) -> None:
    from afterword_engine.database import transaction
    from afterword_engine.identity import book_row_identity_match_keys
    from afterword_engine.quality import _dedupe_and_hide

    db_path = _init_db(tmp_path, monkeypatch, "dedupe_invariant.db")

    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    try:
        con.execute(
            "INSERT INTO sources(id, name, url, kind, enabled) "
            "VALUES(999, 'Enabled Feed', 'https://example.com/enabled', 'rss', 1)"
        )
        # 1. Co-authored book where candidate lists only secondary contributor; read has additional_authors.
        con.execute(
            "INSERT INTO candidates(id, source_id, title, author, status, normalized_key, created_at) "
            "VALUES(301, 999, 'This Is How You Lose the Time War', 'Max Gladstone', 'recommended', "
            "'timewar|maxgladstone', '2026-09-22T00:00:00Z')"
        )
        _accept_candidate(con, 301, provider="openlibrary", work_id="/works/OLTIMEWAR")

        # 2. Apple Books candidate with empty work_id matched via quality_provider_id + duplicate edition.
        con.execute(
            "INSERT INTO candidates(id, source_id, title, author, status, normalized_key, created_at) "
            "VALUES(302, 999, 'Harbor Nocturne (Paperback)', 'Nora Bell', 'recommended', "
            "'harbor|norabell|1', '2026-09-22T00:00:00Z')"
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted', quality_score=0.95, "
            "provider='apple_books', provider_id='777888999', work_id='' WHERE candidate_id=302"
        )
        con.execute(
            "INSERT INTO candidates(id, source_id, title, author, status, normalized_key, created_at) "
            "VALUES(303, 999, 'Harbor Nocturne (Audio Edition)', 'Nora Bell', 'recommended', "
            "'harbor|norabell|2', '2026-09-22T00:00:00Z')"
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted', quality_score=0.80, "
            "provider='apple_books', provider_id='777888999', work_id='' WHERE candidate_id=303"
        )

        # Pre-read impressions (including an impression on the duplicate edition 303 at rank 3).
        con.execute(
            "INSERT INTO recommendation_runs(id, policy, policy_version, candidate_count, created_at) "
            "VALUES('run-pre', 'default', '1', 3, '2026-09-25T00:00:00Z')"
        )
        con.execute(
            "INSERT INTO recommendation_impressions(run_id, candidate_id, rank, score, propensity, presented_at) "
            "VALUES('run-pre', 301, 2, 91.0, 1.0, '2026-09-25T00:00:00Z')"
        )
        con.execute(
            "INSERT INTO recommendation_impressions(run_id, candidate_id, rank, score, propensity, presented_at) "
            "VALUES('run-pre', 303, 3, 89.0, 1.0, '2026-09-25T00:00:00Z')"
        )

        # Organic reads: co-author read + Apple Books duplicate-edition read.
        con.execute(
            "INSERT INTO reads(id, title, author, additional_authors, rating, read_at, source, created_at) "
            "VALUES(1, 'This Is How You Lose the Time War', 'Amal El-Mohtar', 'Max Gladstone', 5, '2026-10-05', 'goodreads_rss', '2026-10-05 18:00:00')"
        )
        con.execute(
            "INSERT INTO reads(id, title, author, rating, read_at, source, created_at) "
            "VALUES(2, 'Harbor Nocturne', 'Nora Bell', 4, '2026-10-06', 'goodreads_rss', '2026-10-06 18:00:00')"
        )
        projected_apple = dict(
            con.execute(
                "SELECT c.id, c.title, c.author, c.source_id, c.source_url, c.created_at, "
                "c.isbn13, c.isbn10, "
                "q.work_id AS quality_work_id, q.provider AS quality_provider, "
                "q.provider_id AS quality_provider_id, "
                "q.isbn13 AS quality_isbn13, q.isbn10 AS quality_isbn10 "
                "FROM candidates c JOIN candidate_quality q ON q.candidate_id = c.id "
                "WHERE c.id = 302"
            ).fetchone()
        )
        assert ("work", "apple_books", "777888999") in book_row_identity_match_keys(projected_apple)
        con.commit()
    finally:
        con.close()

    before = evaluate_organic_reads(db_path, since="2026-09-21")
    assert before["total_organic_reads"] == 2
    assert before["in_pool_count"] == 2
    assert before["in_pool_rate"] == 1.0
    assert before["pre_read_ranked_count"] == 2

    with transaction() as con:
        deduped = _dedupe_and_hide(con)
        statuses = dict(
            con.execute("SELECT id, status FROM candidates WHERE id IN (301, 302, 303)").fetchall()
        )
    assert deduped == 3
    assert statuses == {301: "hidden", 302: "hidden", 303: "hidden"}

    # Make parent directory + file read-only on mode check via URI mode=ro inside evaluate_organic_reads.
    after = evaluate_organic_reads(db_path, since="2026-09-21")
    assert after["in_pool_count"] == before["in_pool_count"]
    assert after["in_pool_rate"] == before["in_pool_rate"]
    assert after["pre_read_ranked_count"] == before["pre_read_ranked_count"]
    assert after["all_completed"] == before["all_completed"]
