import json
import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import evaluate_historical_ratings
import evaluate_organic_reads as organic_eval
import evaluate_ranking
from afterword_engine import evaluation, ingestion, learning
from afterword_engine.config import settings
from afterword_engine.database import (
    connect,
    earliest_completion_read_at_map,
    fetch_earliest_read_at_map,
    initialize,
    resolve_earliest_read_at,
)
from afterword_engine.embeddings import content_hash
from afterword_engine.main import _mark_candidate_read_in_connection, app
from afterword_engine.scoring import document
from auth_helpers import authenticated_headers


def _seed_discover_candidate_and_impression(
    con: sqlite3.Connection,
    *,
    title: str,
    author: str,
    isbn13: str = "",
    presented_at: str = "2025-11-01T12:00:00+00:00",
    run_id: str = "run-discover-1",
) -> int:
    con.execute(
        "INSERT OR IGNORE INTO sources(id, name, url, kind, enabled) "
        "VALUES(900, 'Discover List', 'https://example.com/list', 'rss', 1)"
    )
    cur = con.execute(
        "INSERT INTO candidates(source_id, title, author, isbn13, normalized_key, status, score, created_at) "
        "VALUES(900, ?, ?, ?, ?, 'recommended', 84.0, ?)",
        (
            title,
            author,
            isbn13,
            f"{title.lower().replace(' ', '')}|{author.lower().replace(' ', '')}",
            presented_at,
        ),
    )
    cand_id = int(cur.lastrowid or 0)
    con.execute(
        "INSERT OR REPLACE INTO candidate_quality(candidate_id, quality_status, quality_score, provider, isbn13) "
        "VALUES(?, 'accepted', 0.9, 'openlibrary', ?)",
        (cand_id, isbn13),
    )
    con.execute(
        "INSERT OR IGNORE INTO recommendation_runs(id, policy, policy_version, candidate_count, metadata, created_at) "
        "VALUES(?, 'default', '1', 1, ?, ?)",
        (run_id, json.dumps({"status": "recommended"}), presented_at),
    )
    con.execute(
        "INSERT INTO recommendation_impressions(run_id, candidate_id, rank, score, propensity, presented_at, visible_at) "
        "VALUES(?, ?, 1, 84.0, 1.0, ?, ?)",
        (run_id, cand_id, presented_at, presented_at),
    )
    return cand_id


def test_earliest_completion_helpers_fallback_and_missing_table():
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    try:
        # Missing read_completions table returns empty map safely.
        assert fetch_earliest_read_at_map(con) == {}
        assert fetch_earliest_read_at_map(con, [1, 2]) == {}

        # Minimal read_completions table without optional columns still works.
        con.execute("CREATE TABLE read_completions (read_id INTEGER, read_at TEXT)")
        con.executemany(
            "INSERT INTO read_completions (read_id, read_at) VALUES (?, ?)",
            [
                (1, "2026-03-14"),
                (1, "2020/05/01"),
                (1, None),
                (2, None),
                (2, ""),
                (3, "2026-03-14T18:00:00+00:00"),
                (3, "2026-03-14T09:00:00+00:00"),
                (4, "2026-03-14"),
                (4, "2020/05/01"),
                (5, "   "),
                (5, "2024-06-01"),
            ],
        )
        earliest_map = fetch_earliest_read_at_map(con)
        assert earliest_map == {
            1: None,
            2: None,
            3: "2026-03-14T09:00:00+00:00",
            4: "2020/05/01",
            5: None,
        }
        # Any undated completion row preserves unknown earliest timing (None)
        assert resolve_earliest_read_at({"id": 1, "read_at": "2026-03-14"}, earliest_map) is None
        assert resolve_earliest_read_at({"id": 2, "read_at": "2021-07-04"}, earliest_map) is None
        assert resolve_earliest_read_at({"id": 5, "read_at": "2024-06-01"}, earliest_map) is None
        # All-dated completions resolve to the earliest date
        assert resolve_earliest_read_at({"id": 4, "read_at": "2026-03-14"}, earliest_map) == "2020/05/01"
        # Missing read_id or None map falls back to reads.read_at
        assert resolve_earliest_read_at({"id": 99, "read_at": "2019-01-01"}, earliest_map) == "2019-01-01"
        assert resolve_earliest_read_at({"id": 1, "read_at": "2026-03-14"}, None) == "2026-03-14"
        assert earliest_completion_read_at_map([]) == {}
    finally:
        con.close()


def test_post_reread_on_historical_read_preserves_historical_and_creates_no_outcome(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "api_reread_historical.db"))
    with TestClient(app) as client:
        client.headers.update(authenticated_headers())
        with connect() as con:
            cand_id = _seed_discover_candidate_and_impression(
                con,
                title="The Left Hand of Darkness",
                author="Ursula K. Le Guin",
                isbn13="9780441478125",
                presented_at="2025-11-01T12:00:00+00:00",
            )
            cur = con.execute(
                "INSERT INTO reads(title, author, isbn, rating, read_at, source, review) "
                "VALUES(?, ?, ?, ?, ?, ?, ?)",
                (
                    "The Left Hand of Darkness",
                    "Ursula K. Le Guin",
                    "9780441478125",
                    4.0,
                    "2020-04-15",
                    "manual_history",
                    "First read.",
                ),
            )
            read_id = int(cur.lastrowid or 0)
            comp_cur = con.execute(
                "INSERT INTO read_completions(read_id, read_at, rating, review, source) "
                "VALUES(?, ?, ?, ?, ?)",
                (read_id, "2020-04-15", 4.0, "First read.", "manual_history"),
            )
            earliest_comp_id = int(comp_cur.lastrowid or 0)
            con.execute(
                "INSERT INTO recommendation_events("
                "event_key, candidate_id, event_type, run_id, value, source, metadata, occurred_at"
                ") VALUES(?, ?, 'read', NULL, 4.0, 'manual_read', ?, ?)",
                (
                    f"manual-read:{cand_id}:{read_id:08d}",
                    cand_id,
                    json.dumps(
                        {
                            "read_source": "manual_history",
                            "time_precision": "day",
                            "historical": True,
                        }
                    ),
                    "2020-04-15",
                ),
            )
            con.commit()

        # 1. Posting a 2026 reread with an updated rating keeps reads.read_at at 2026,
        # preserves metadata.historical, and creates zero recommendation_outcomes.
        reread_resp = client.post(
            f"/api/reading-history/{read_id}/completions",
            json={
                "read_at": "2026-03-14",
                "rating": 5.0,
                "review": "Even better the second time.",
                "timezone": "UTC",
            },
        )
        assert reread_resp.status_code == 201
        reread_body = reread_resp.json()
        reread_comp_id = int(reread_body["completion"]["id"])
        assert reread_body["item"]["read_at"] == "2026-03-14"
        assert reread_body["item"]["rating"] == 5

        with connect() as con:
            outcomes = con.execute(
                "SELECT * FROM recommendation_outcomes WHERE read_id=?",
                (read_id,),
            ).fetchall()
            assert outcomes == []
            ev = con.execute(
                "SELECT run_id, metadata, occurred_at FROM recommendation_events WHERE event_key=?",
                (f"manual-read:{cand_id}:{read_id:08d}",),
            ).fetchone()
            assert ev is not None
            assert ev["run_id"] is None
            assert json.loads(ev["metadata"]).get("historical") is True
            assert ev["occurred_at"] == "2020-04-15"

        # 2. Editing the LATER reread date still preserves metadata.historical and zero outcomes.
        edit_reread_resp = client.put(
            f"/api/reading-history/{read_id}/completions/{reread_comp_id}",
            json={"read_at": "2026-04-01", "timezone": "UTC"},
        )
        assert edit_reread_resp.status_code == 200
        assert edit_reread_resp.json()["item"]["read_at"] == "2026-04-01"
        with connect() as con:
            outcomes = con.execute(
                "SELECT * FROM recommendation_outcomes WHERE read_id=?",
                (read_id,),
            ).fetchall()
            assert outcomes == []
            ev = con.execute(
                "SELECT metadata FROM recommendation_events WHERE event_key=?",
                (f"manual-read:{cand_id}:{read_id:08d}",),
            ).fetchone()
            assert json.loads(ev["metadata"]).get("historical") is True

        # 3. Editing the EARLIEST completion date to after the Discover impression
        # still triggers normal outcome reconciliation against the updated earliest date.
        edit_earliest_resp = client.put(
            f"/api/reading-history/{read_id}/completions/{earliest_comp_id}",
            json={"read_at": "2026-01-10", "timezone": "UTC"},
        )
        assert edit_earliest_resp.status_code == 200
        with connect() as con:
            outcomes = con.execute(
                "SELECT o.label_kind, i.candidate_id "
                "FROM recommendation_outcomes o "
                "JOIN recommendation_impressions i ON i.id = o.impression_id "
                "WHERE o.read_id=?",
                (read_id,),
            ).fetchall()
            assert len(outcomes) == 1
            assert outcomes[0]["label_kind"] == "rating_positive"
            assert int(outcomes[0]["candidate_id"]) == cand_id
            ev = con.execute(
                "SELECT metadata, occurred_at FROM recommendation_events WHERE event_key=?",
                (f"manual-read:{cand_id}:{read_id:08d}",),
            ).fetchone()
            assert json.loads(ev["metadata"]).get("historical") is not True
            assert ev["occurred_at"] == "2026-01-10"

        # 4. Backdating the earliest completion again clears the attributed outcome.
        backdate_resp = client.put(
            f"/api/reading-history/{read_id}/completions/{earliest_comp_id}",
            json={"read_at": "2020-04-15", "timezone": "UTC"},
        )
        assert backdate_resp.status_code == 200
        with connect() as con:
            outcomes = con.execute(
                "SELECT * FROM recommendation_outcomes WHERE read_id=?",
                (read_id,),
            ).fetchall()
            assert outcomes == []

        # 5. Deleting the earliest completion promotes the 2026-04-01 completion as
        # the new earliest date and reconciles outcomes accordingly.
        delete_earliest_resp = client.delete(
            f"/api/reading-history/{read_id}/completions/{earliest_comp_id}"
        )
        assert delete_earliest_resp.status_code == 200
        with connect() as con:
            outcomes = con.execute(
                "SELECT label_kind FROM recommendation_outcomes WHERE read_id=?",
                (read_id,),
            ).fetchall()
            assert len(outcomes) == 1
            assert outcomes[0]["label_kind"] == "rating_positive"


def test_multidate_storygraph_csv_import_creates_zero_fabricated_discover_outcomes(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "storygraph_reread_attr.db"))
    initialize(seed_demo=False)
    with connect() as con:
        _seed_discover_candidate_and_impression(
            con,
            title="Piranesi",
            author="Susanna Clarke",
            isbn13="9781635575637",
            presented_at="2025-10-01T12:00:00+00:00",
        )
        con.commit()

    storygraph_csv = (
        "Title,Authors,Contributors,ISBN/UID,Read Status,Dates Read,Last Date Read,Star Rating,Review,Tags\n"
        '"Piranesi","Susanna Clarke","","9781635575637","read","2020/09/20, 2026/02/15","2026/02/15","5","Still magical.",""\n'
    ).encode("utf-8")
    ingestion.import_csv(storygraph_csv)

    with connect() as con:
        read_row = con.execute(
            "SELECT id, read_at FROM reads WHERE title='Piranesi'"
        ).fetchone()
        assert read_row is not None
        # UI display keeps latest completion date in reads.read_at
        assert read_row["read_at"] == "2026/02/15"

        result = learning._attribute_read_outcomes_in_connection(con)
        assert result["outcomes_created"] == 0
        assert result["reads_attributed"] == 0
        outcomes = con.execute("SELECT * FROM recommendation_outcomes").fetchall()
        assert outcomes == []


def test_online_evaluation_uses_earliest_completion_date_and_handles_missing_table(
    tmp_path, monkeypatch
):
    # Direct _effective_read_timing unit test
    read_row = {
        "id": 7,
        "read_at": "2026-03-14",
        "source": "storygraph_csv",
        "created_at": "2026-03-15T00:00:00+00:00",
    }
    read_time, day_precision, completion_raw, _ = evaluation._effective_read_timing(
        read_row=read_row,
        event=None,
        earliest_read_at="2020-05-01",
    )
    assert read_time == datetime(2020, 5, 1, tzinfo=UTC)
    assert day_precision is True
    assert completion_raw == "2020-05-01"

    # Full SQLite snapshot with read_completions prevents attributing 2020 book reread in 2026
    db_path = tmp_path / "eval_reread.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)
    with connect() as con:
        _seed_discover_candidate_and_impression(
            con,
            title="Dune",
            author="Frank Herbert",
            isbn13="9780441172719",
            presented_at="2025-11-01T12:00:00+00:00",
        )
        cur = con.execute(
            "INSERT INTO reads(title, author, isbn, rating, read_at, source, created_at) "
            "VALUES('Dune', 'Frank Herbert', '9780441172719', 5.0, '2026-02-01', 'storygraph_csv', '2026-02-02T00:00:00+00:00')"
        )
        read_id = int(cur.lastrowid or 0)
        con.executemany(
            "INSERT INTO read_completions(read_id, read_at, rating, review, source) VALUES(?, ?, ?, '', 'storygraph_csv')",
            [(read_id, "2020-06-01", 5.0), (read_id, "2026-02-01", 5.0)],
        )
        con.commit()

    rows = evaluation.load_rows(db_path)
    assert len(rows) == 1
    assert rows[0]["label"] is None

    # Minimal SQLite fixture without read_completions still loads cleanly
    minimal_db = tmp_path / "minimal_eval.db"
    mcon = sqlite3.connect(minimal_db)
    try:
        mcon.executescript(
            """
            CREATE TABLE recommendation_runs (id TEXT PRIMARY KEY, status TEXT, metadata TEXT, created_at TEXT);
            CREATE TABLE recommendation_impressions (
                id INTEGER PRIMARY KEY, run_id TEXT, candidate_id INTEGER, rank INTEGER,
                score REAL, propensity REAL, presented_at TEXT, visible_at TEXT, candidate_snapshot_json TEXT
            );
            CREATE TABLE recommendation_outcomes (
                id INTEGER PRIMARY KEY, impression_id INTEGER, event_id INTEGER, read_id INTEGER,
                label REAL, label_kind TEXT, confidence REAL, attributed_at TEXT
            );
            CREATE TABLE candidates (
                id INTEGER PRIMARY KEY, title TEXT, author TEXT, source_url TEXT,
                status TEXT, score REAL, isbn13 TEXT, isbn10 TEXT
            );
            CREATE TABLE reads (
                id INTEGER PRIMARY KEY, title TEXT, author TEXT, rating REAL,
                read_at TEXT, source TEXT, created_at TEXT, isbn TEXT
            );
            """
        )
        mcon.execute(
            "INSERT INTO recommendation_runs VALUES('r1', 'recommended', '{\"status\":\"recommended\"}', '2025-11-01T12:00:00+00:00')"
        )
        mcon.execute(
            "INSERT INTO candidates VALUES(1, 'Dune', 'Frank Herbert', '', 'recommended', 85.0, '9780441172719', '')"
        )
        mcon.execute(
            "INSERT INTO recommendation_impressions VALUES(1, 'r1', 1, 1, 85.0, 1.0, '2025-11-01T12:00:00+00:00', '2025-11-01T12:00:00+00:00', NULL)"
        )
        mcon.execute(
            "INSERT INTO reads VALUES(1, 'Dune', 'Frank Herbert', 5.0, '2026-02-01', 'manual', '2026-02-01T12:00:00+00:00', '9780441172719')"
        )
        mcon.commit()
    finally:
        mcon.close()

    minimal_rows = evaluation.load_rows(minimal_db)
    assert len(minimal_rows) == 1
    assert minimal_rows[0]["label"] == 1.0


def test_offline_ranking_and_historical_ratings_anchor_rereads_to_earliest_date(tmp_path):
    db_path = tmp_path / "ranking_reread.db"
    con = sqlite3.connect(db_path)
    try:
        con.executescript(
            """
            CREATE TABLE reads (
                id INTEGER PRIMARY KEY, title TEXT, author TEXT, rating REAL,
                read_at TEXT, genres TEXT, description TEXT, isbn TEXT
            );
            CREATE TABLE read_completions (
                id INTEGER PRIMARY KEY, read_id INTEGER, read_at TEXT, created_at TEXT
            );
            CREATE TABLE embeddings (
                entity_type TEXT, entity_id INTEGER, backend TEXT, model TEXT,
                content_hash TEXT, vector BLOB, dimensions INTEGER
            );
            """
        )
        vec = np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32)
        books = [
            # Book 1 was first read in 2020-01-10, reread in 2026-03-15 -> reads.read_at is 2026-03-15
            (1, "Historical Reread", "Author 1", 5.0, "2026-03-15"),
            (2, "Book 2021", "Author 2", 4.0, "2021-01-10"),
            (3, "Book 2022", "Author 3", 3.0, "2022-01-10"),
            (4, "Book 2023", "Author 4", 5.0, "2023-01-10"),
            (5, "Book 2024", "Author 5", 2.0, "2024-01-10"),
            (6, "Book 2025", "Author 6", 4.0, "2025-01-10"),
        ]
        for rid, title, author, rating, read_at in books:
            con.execute(
                "INSERT INTO reads VALUES(?, ?, ?, ?, ?, '[]', '', '')",
                (rid, title, author, rating, read_at),
            )
            item = {"title": title, "author": author, "rating": rating, "genres": "[]", "description": ""}
            con.execute(
                "INSERT INTO embeddings VALUES('read', ?, 'local', 'hashing-768', ?, ?, 4)",
                (rid, content_hash(document(item)), vec.tobytes()),
            )
        con.execute(
            "INSERT INTO read_completions VALUES(1, 1, '2020-01-10', '2020-01-10T00:00:00Z')"
        )
        con.execute(
            "INSERT INTO read_completions VALUES(2, 1, '2026-03-15', '2026-03-15T00:00:00Z')"
        )
        con.commit()
    finally:
        con.close()

    corpus = evaluate_ranking.load_corpus(db_path)
    records, _, excluded = evaluate_ranking.prepare(corpus, "local", "hashing-768", min_history=1)
    assert excluded["undated"] == 0
    # Book 1 must be sorted FIRST (2020-01-10), NOT leaked into the 2026 tail!
    assert records[0][1]["id"] == 1
    assert records[0][0].date().isoformat() == "2020-01-10"
    assert records[0][1]["read_at"] == "2020-01-10"

    dates, cuts = evaluate_historical_ratings.whole_day_cuts(records, min_history=1)
    assert dates[0].isoformat() == "2020-01-10"
    assert cuts[0] > 0

    # Minimal SQLite fixture without read_completions still works cleanly
    minimal_db = tmp_path / "ranking_minimal.db"
    mcon = sqlite3.connect(minimal_db)
    try:
        mcon.executescript(
            """
            CREATE TABLE reads (
                id INTEGER PRIMARY KEY, title TEXT, author TEXT, rating REAL,
                read_at TEXT, genres TEXT, description TEXT, isbn TEXT
            );
            CREATE TABLE embeddings (
                entity_type TEXT, entity_id INTEGER, backend TEXT, model TEXT,
                content_hash TEXT, vector BLOB, dimensions INTEGER
            );
            """
        )
        vec = np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32)
        mcon.execute("INSERT INTO reads VALUES(1, 'Solo Book', 'Author S', 5.0, '2022-05-01', '[]', '', '')")
        item = {"title": "Solo Book", "author": "Author S", "rating": 5.0, "genres": "[]", "description": ""}
        mcon.execute(
            "INSERT INTO embeddings VALUES('read', 1, 'local', 'hashing-768', ?, ?, 4)",
            (content_hash(document(item)), vec.tobytes()),
        )
        mcon.commit()
    finally:
        mcon.close()

    minimal_corpus = evaluate_ranking.load_corpus(minimal_db)
    minimal_records, _, _ = evaluate_ranking.prepare(
        minimal_corpus, "local", "hashing-768", min_history=1
    )
    assert len(minimal_records) == 1
    assert minimal_records[0][0].date().isoformat() == "2022-05-01"


def test_evaluate_organic_reads_uses_earliest_completion_and_handles_missing_table(
    tmp_path, monkeypatch
):
    db_path = tmp_path / "organic_reread.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)
    with connect() as con:
        _seed_discover_candidate_and_impression(
            con,
            title="Dune",
            author="Frank Herbert",
            isbn13="9780441172719",
            presented_at="2026-09-25T00:00:00Z",
        )
        _seed_discover_candidate_and_impression(
            con,
            title="Piranesi",
            author="Susanna Clarke",
            isbn13="9781635575637",
            presented_at="2026-09-25T00:00:00Z",
            run_id="run-discover-2",
        )
        # Book 1: first read in 2020, reread in 2026-10-05 -> excluded by since=2026-09-21!
        cur1 = con.execute(
            "INSERT INTO reads(title, author, isbn, rating, read_at, source, created_at) "
            "VALUES('Dune', 'Frank Herbert', '9780441172719', 5.0, '2026-10-05', 'goodreads_rss', '2026-10-06T02:00:00Z')"
        )
        rid1 = int(cur1.lastrowid or 0)
        con.executemany(
            "INSERT INTO read_completions(read_id, read_at, rating, review, source) VALUES(?, ?, 5.0, '', 'goodreads_rss')",
            [(rid1, "2020-01-15"), (rid1, "2026-10-05")],
        )
        # Book 2: first read in 2026-09-28 (after since=2026-09-21), reread in 2026-10-10 -> included with earliest read_at!
        cur2 = con.execute(
            "INSERT INTO reads(title, author, isbn, rating, read_at, source, created_at) "
            "VALUES('Piranesi', 'Susanna Clarke', '9781635575637', 5.0, '2026-10-10', 'goodreads_rss', '2026-10-11T02:00:00Z')"
        )
        rid2 = int(cur2.lastrowid or 0)
        con.executemany(
            "INSERT INTO read_completions(read_id, read_at, rating, review, source) VALUES(?, ?, 5.0, '', 'goodreads_rss')",
            [(rid2, "2026-09-28"), (rid2, "2026-10-10")],
        )
        con.commit()

    report = organic_eval.evaluate_organic_reads(db_path, since="2026-09-21")
    assert report["total_organic_reads"] == 1
    assert len(report["reads"]) == 1
    assert report["reads"][0]["title"] == "Piranesi"
    assert report["reads"][0]["read_at"] == "2026-09-28"

    # Minimal SQLite fixture without read_completions still works cleanly
    with connect() as con:
        con.execute("DROP TABLE read_completions")
        con.commit()
    report_no_table = organic_eval.evaluate_organic_reads(db_path, since="2026-09-21")
    assert report_no_table["total_organic_reads"] == 2


def test_post_reread_on_undated_historical_read_creates_no_outcome_and_reconciles_when_fixed(
    tmp_path, monkeypatch
):
    db_path = tmp_path / "undated_historical_reread.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    with TestClient(app) as client:
        client.headers.update(authenticated_headers())
        with connect() as con:
            cand_id = _seed_discover_candidate_and_impression(
                con,
                title="Dune",
                author="Frank Herbert",
                isbn13="9780441172719",
                presented_at="2025-11-01T12:00:00+00:00",
            )
            cur = con.execute(
                "INSERT INTO reads(title, author, isbn, rating, read_at, source, review, created_at) "
                "VALUES(?, ?, ?, ?, NULL, ?, ?, ?)",
                (
                    "Dune",
                    "Frank Herbert",
                    "9780441172719",
                    4.0,
                    "goodreads_csv",
                    "Imported without date.",
                    "2025-10-01T00:00:00+00:00",
                ),
            )
            read_id = int(cur.lastrowid or 0)
            comp_cur = con.execute(
                "INSERT INTO read_completions(read_id, read_at, rating, review, source) "
                "VALUES(?, NULL, ?, ?, ?)",
                (read_id, 4.0, "Imported without date.", "goodreads_csv"),
            )
            undated_comp_id = int(comp_cur.lastrowid or 0)
            con.commit()

        # 1. Logging a dated reread updates reads.read_at for UI display,
        # but creates zero recommendation_outcomes and leaves online evaluation unlabeled.
        reread_resp = client.post(
            f"/api/reading-history/{read_id}/completions",
            json={
                "read_at": "2026-05-01",
                "rating": 5.0,
                "review": "Reread in 2026.",
                "timezone": "UTC",
            },
        )
        assert reread_resp.status_code == 201
        reread_body = reread_resp.json()
        assert reread_body["item"]["read_at"] == "2026-05-01"
        assert reread_body["item"]["rating"] == 5

        with connect() as con:
            assert (
                con.execute(
                    "SELECT * FROM recommendation_outcomes WHERE read_id=?",
                    (read_id,),
                ).fetchall()
                == []
            )
            # Batch attribution also creates zero outcomes.
            batch_result = learning._attribute_read_outcomes_in_connection(con)
            assert batch_result["outcomes_created"] == 0
            assert (
                con.execute(
                    "SELECT * FROM recommendation_outcomes WHERE read_id=?",
                    (read_id,),
                ).fetchall()
                == []
            )

        eval_rows = evaluation.load_rows(db_path)
        assert len(eval_rows) == 1
        assert eval_rows[0]["label"] is None

        # 2. Editing the undated completion row to add a post-impression date
        # resolves the earliest dated completion and reconciles outcomes normally.
        date_undated_resp = client.put(
            f"/api/reading-history/{read_id}/completions/{undated_comp_id}",
            json={"read_at": "2026-01-10", "timezone": "UTC"},
        )
        assert date_undated_resp.status_code == 200
        with connect() as con:
            outcomes = con.execute(
                "SELECT o.label_kind, i.candidate_id "
                "FROM recommendation_outcomes o "
                "JOIN recommendation_impressions i ON i.id = o.impression_id "
                "WHERE o.read_id=?",
                (read_id,),
            ).fetchall()
            assert len(outcomes) == 1
            assert outcomes[0]["label_kind"] == "rating_positive"
            assert int(outcomes[0]["candidate_id"]) == cand_id

        eval_rows_dated = evaluation.load_rows(db_path)
        assert len(eval_rows_dated) == 1
        assert eval_rows_dated[0]["label"] == 1.0

        # 3. Clearing the date back to None removes the attributed outcome again.
        clear_date_resp = client.put(
            f"/api/reading-history/{read_id}/completions/{undated_comp_id}",
            json={"read_at": None, "timezone": "UTC"},
        )
        assert clear_date_resp.status_code == 200
        with connect() as con:
            assert (
                con.execute(
                    "SELECT * FROM recommendation_outcomes WHERE read_id=?",
                    (read_id,),
                ).fetchall()
                == []
            )
        eval_rows_cleared = evaluation.load_rows(db_path)
        assert len(eval_rows_cleared) == 1
        assert eval_rows_cleared[0]["label"] is None

        # 4. Deleting the undated completion row promotes the 2026-05-01 completion
        # as the earliest dated completion and reconciles outcomes normally.
        delete_undated_resp = client.delete(
            f"/api/reading-history/{read_id}/completions/{undated_comp_id}"
        )
        assert delete_undated_resp.status_code == 200
        with connect() as con:
            outcomes = con.execute(
                "SELECT o.label_kind, i.candidate_id "
                "FROM recommendation_outcomes o "
                "JOIN recommendation_impressions i ON i.id = o.impression_id "
                "WHERE o.read_id=?",
                (read_id,),
            ).fetchall()
            assert len(outcomes) == 1
            assert outcomes[0]["label_kind"] == "rating_positive"
            assert int(outcomes[0]["candidate_id"]) == cand_id

        eval_rows_after_delete = evaluation.load_rows(db_path)
        assert len(eval_rows_after_delete) == 1
        assert eval_rows_after_delete[0]["label"] == 1.0


def test_effective_read_timing_distinguishes_explicit_none_from_unset():
    read_row = {
        "id": 5,
        "read_at": "2026-05-01",
        "source": "goodreads_csv",
        "created_at": "2026-05-02T00:00:00+00:00",
    }
    # Omitting earliest_read_at falls back to read_row["read_at"]
    read_time, day_precision, completion_raw, _ = evaluation._effective_read_timing(
        read_row=read_row,
        event=None,
    )
    assert read_time == datetime(2026, 5, 1, tzinfo=UTC)
    assert day_precision is True
    assert completion_raw == "2026-05-01"

    # Explicit None does not fall back to read_row["read_at"]
    read_time_none, day_precision_none, completion_raw_none, _ = (
        evaluation._effective_read_timing(
            read_row=read_row,
            event=None,
            earliest_read_at=None,
        )
    )
    assert read_time_none is None
    assert day_precision_none is False
    assert completion_raw_none is None


def test_offline_ranking_excludes_undated_historical_read_with_dated_reread(tmp_path):
    db_path = tmp_path / "ranking_undated_reread.db"
    con = sqlite3.connect(db_path)
    try:
        con.executescript(
            """
            CREATE TABLE reads (
                id INTEGER PRIMARY KEY, title TEXT, author TEXT, rating REAL,
                read_at TEXT, genres TEXT, description TEXT, isbn TEXT
            );
            CREATE TABLE read_completions (
                id INTEGER PRIMARY KEY, read_id INTEGER, read_at TEXT, created_at TEXT
            );
            CREATE TABLE embeddings (
                entity_type TEXT, entity_id INTEGER, backend TEXT, model TEXT,
                content_hash TEXT, vector BLOB, dimensions INTEGER
            );
            """
        )
        vec = np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32)
        books = [
            # Book 1 was originally undated, reread on 2026-05-01 -> reads.read_at is 2026-05-01
            (1, "Dune", "Frank Herbert", 5.0, "2026-05-01"),
            (2, "Book 2021", "Author 2", 4.0, "2021-01-10"),
            (3, "Book 2022", "Author 3", 3.0, "2022-01-10"),
            (4, "Book 2023", "Author 4", 5.0, "2023-01-10"),
            (5, "Book 2024", "Author 5", 2.0, "2024-01-10"),
            (6, "Book 2025", "Author 6", 4.0, "2025-01-10"),
        ]
        for rid, title, author, rating, read_at in books:
            con.execute(
                "INSERT INTO reads VALUES(?, ?, ?, ?, ?, '[]', '', '')",
                (rid, title, author, rating, read_at),
            )
            item = {"title": title, "author": author, "rating": rating, "genres": "[]", "description": ""}
            con.execute(
                "INSERT INTO embeddings VALUES('read', ?, 'local', 'hashing-768', ?, ?, 4)",
                (rid, content_hash(document(item)), vec.tobytes()),
            )
        con.execute(
            "INSERT INTO read_completions VALUES(1, 1, NULL, '2025-10-01T00:00:00Z')"
        )
        con.execute(
            "INSERT INTO read_completions VALUES(2, 1, '2026-05-01', '2026-05-01T00:00:00Z')"
        )
        con.commit()
    finally:
        con.close()

    corpus = evaluate_ranking.load_corpus(db_path)
    records, _, excluded = evaluate_ranking.prepare(
        corpus, "local", "hashing-768", min_history=1
    )
    assert excluded["undated"] == 1
    assert [record[1]["id"] for record in records] == [2, 3, 4, 5, 6]
    dates, cuts = evaluate_historical_ratings.whole_day_cuts(records, min_history=1)
    assert [d.isoformat() for d in dates] == [
        "2021-01-10",
        "2022-01-10",
        "2023-01-10",
        "2024-01-10",
        "2025-01-10",
    ]
    assert len(cuts) == 2


def test_evaluate_organic_reads_excludes_undated_pre_cutoff_read_with_dated_reread(
    tmp_path, monkeypatch
):
    db_path = tmp_path / "organic_undated_reread.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)
    with connect() as con:
        _seed_discover_candidate_and_impression(
            con,
            title="Dune",
            author="Frank Herbert",
            isbn13="9780441172719",
            presented_at="2026-09-25T00:00:00Z",
        )
        _seed_discover_candidate_and_impression(
            con,
            title="Piranesi",
            author="Susanna Clarke",
            isbn13="9781635575637",
            presented_at="2026-09-25T00:00:00Z",
            run_id="run-discover-2",
        )
        # Book 1: undated manual read created BEFORE since=2026-09-21, reread on 2026-10-05 -> excluded!
        cur1 = con.execute(
            "INSERT INTO reads(title, author, isbn, rating, read_at, source, created_at) "
            "VALUES('Dune', 'Frank Herbert', '9780441172719', 5.0, '2026-10-05', 'manual', '2026-08-01T12:00:00Z')"
        )
        rid1 = int(cur1.lastrowid or 0)
        con.executemany(
            "INSERT INTO read_completions(read_id, read_at, rating, review, source) VALUES(?, ?, 5.0, '', 'manual')",
            [(rid1, None), (rid1, "2026-10-05")],
        )
        # Book 2: undated manual read created AFTER since=2026-09-21, reread on 2026-10-10 ->
        # included via created_at fallback, with read_at=None and pre-read cutoff at created_at.
        cur2 = con.execute(
            "INSERT INTO reads(title, author, isbn, rating, read_at, source, created_at) "
            "VALUES('Piranesi', 'Susanna Clarke', '9781635575637', 5.0, '2026-10-10', 'manual', '2026-09-28T12:00:00Z')"
        )
        rid2 = int(cur2.lastrowid or 0)
        con.executemany(
            "INSERT INTO read_completions(read_id, read_at, rating, review, source) VALUES(?, ?, 5.0, '', 'manual')",
            [(rid2, None), (rid2, "2026-10-10")],
        )
        con.commit()

    report = organic_eval.evaluate_organic_reads(db_path, since="2026-09-21")
    assert report["total_organic_reads"] == 1
    assert len(report["reads"]) == 1
    assert report["reads"][0]["title"] == "Piranesi"
    assert report["reads"][0]["read_at"] is None
    assert report["reads"][0]["in_pool"] is True
    assert report["reads"][0]["pre_read_rank"] == 1


def test_unlinked_goodreads_reread_post_completion_creates_no_outcome(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "unlinked_post_reread.db"))
    with TestClient(app) as client:
        client.headers.update(authenticated_headers())
        with connect() as con:
            _seed_discover_candidate_and_impression(
                con,
                title="The Dispossessed",
                author="Ursula K. Le Guin",
                isbn13="9780061054884",
                presented_at="2025-11-01T12:00:00+00:00",
            )
            cur = con.execute(
                "INSERT INTO reads(title, author, isbn, rating, read_at, source, review) "
                "VALUES(?, ?, ?, ?, ?, ?, ?)",
                (
                    "The Dispossessed",
                    "Ursula K. Le Guin",
                    "9780061054884",
                    4.0,
                    "2020-04-15",
                    "goodreads_csv",
                    "First read.",
                ),
            )
            read_id = int(cur.lastrowid or 0)
            con.execute(
                "INSERT INTO read_completions(read_id, read_at, rating, review, source) "
                "VALUES(?, ?, ?, ?, ?)",
                (read_id, "2020-04-15", 4.0, "First read.", "goodreads_csv"),
            )
            con.commit()

        resp = client.post(
            f"/api/reading-history/{read_id}/completions",
            json={
                "read_at": "2026-05-01",
                "rating": 5.0,
                "review": "Reread five stars.",
                "timezone": "UTC",
            },
        )
        assert resp.status_code == 201
        body = resp.json()
        assert body["item"]["read_at"] == "2026-05-01"
        assert body["item"]["rating"] == 5

        with connect() as con:
            outcomes = con.execute(
                "SELECT * FROM recommendation_outcomes WHERE read_id=?",
                (read_id,),
            ).fetchall()
            assert outcomes == []
            events = con.execute(
                "SELECT run_id, occurred_at FROM recommendation_events WHERE event_key=?",
                (f"read:{read_id:08d}",),
            ).fetchall()
            assert len(events) == 1
            assert events[0]["run_id"] is None
            assert events[0]["occurred_at"] == "2020-04-15"


def test_put_reading_history_rating_and_reread_date_anchors_to_earliest_completion(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "unlinked_put_reread.db"))
    with TestClient(app) as client:
        client.headers.update(authenticated_headers())
        with connect() as con:
            _seed_discover_candidate_and_impression(
                con,
                title="A Wizard of Earthsea",
                author="Ursula K. Le Guin",
                isbn13="9780547773742",
                presented_at="2025-11-01T12:00:00+00:00",
            )
            cur = con.execute(
                "INSERT INTO reads(title, author, isbn, rating, read_at, source, review) "
                "VALUES(?, ?, ?, ?, ?, ?, ?)",
                (
                    "A Wizard of Earthsea",
                    "Ursula K. Le Guin",
                    "9780547773742",
                    4.0,
                    "2026-03-14",
                    "goodreads_csv",
                    "Reread.",
                ),
            )
            read_id = int(cur.lastrowid or 0)
            con.executemany(
                "INSERT INTO read_completions(read_id, read_at, rating, review, source) "
                "VALUES(?, ?, ?, ?, ?)",
                [
                    (read_id, "2020-04-15", 4.0, "First read.", "goodreads_csv"),
                    (read_id, "2026-03-14", 4.0, "Reread.", "manual"),
                ],
            )
            con.commit()

        # 1. Inline rating edit on a reread book must anchor to 2020 and create zero outcomes.
        rate_resp = client.put(
            f"/api/reading-history/{read_id}",
            json={"rating": 5.0},
        )
        assert rate_resp.status_code == 200
        rate_body = rate_resp.json()
        assert rate_body["read_at"] == "2026-03-14"
        assert rate_body["rating"] == 5

        with connect() as con:
            outcomes = con.execute(
                "SELECT * FROM recommendation_outcomes WHERE read_id=?",
                (read_id,),
            ).fetchall()
            assert outcomes == []
            ev = con.execute(
                "SELECT run_id, occurred_at FROM recommendation_events WHERE event_key=?",
                (f"read:{read_id:08d}",),
            ).fetchone()
            assert ev is not None
            assert ev["run_id"] is None
            assert ev["occurred_at"] == "2020-04-15"

        # 2. Inline edit of the latest reread date keeps reads.read_at updated,
        # creates zero outcomes, and keeps occurred_at anchored to 2020.
        date_resp = client.put(
            f"/api/reading-history/{read_id}",
            json={"read_at": "2026-06-10", "timezone": "UTC"},
        )
        assert date_resp.status_code == 200
        assert date_resp.json()["read_at"] == "2026-06-10"

        with connect() as con:
            outcomes = con.execute(
                "SELECT * FROM recommendation_outcomes WHERE read_id=?",
                (read_id,),
            ).fetchall()
            assert outcomes == []
            ev = con.execute(
                "SELECT run_id, occurred_at FROM recommendation_events WHERE event_key=?",
                (f"read:{read_id:08d}",),
            ).fetchone()
            assert ev is not None
            assert ev["run_id"] is None
            assert ev["occurred_at"] == "2020-04-15"


def test_mark_candidate_read_on_existing_historical_read_anchors_to_earliest_completion(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "manual_candidate_reread.db"))
    initialize(seed_demo=False)
    with connect() as con:
        cand_id = _seed_discover_candidate_and_impression(
            con,
            title="The Lathe of Heaven",
            author="Ursula K. Le Guin",
            isbn13="9781416556961",
            presented_at="2025-11-01T12:00:00+00:00",
        )
        cur = con.execute(
            "INSERT INTO reads(title, author, isbn, rating, read_at, source, review) "
            "VALUES(?, ?, ?, ?, ?, ?, ?)",
            (
                "The Lathe of Heaven",
                "Ursula K. Le Guin",
                "9781416556961",
                4.0,
                "2020-04-15",
                "goodreads_csv",
                "First read.",
            ),
        )
        read_id = int(cur.lastrowid or 0)
        con.execute(
            "INSERT INTO read_completions(read_id, read_at, rating, review, source) "
            "VALUES(?, ?, ?, ?, ?)",
            (read_id, "2020-04-15", 4.0, "First read.", "goodreads_csv"),
        )
        candidate = con.execute(
            "SELECT * FROM candidates WHERE id=?",
            (cand_id,),
        ).fetchone()
        assert candidate is not None

        read_row, already_present = _mark_candidate_read_in_connection(
            con,
            candidate,
            rating=5.0,
            read_timezone="UTC",
            read_at="2026-05-01",
            rating_provided=True,
            read_at_provided=True,
        )
        con.commit()

        assert already_present is True
        assert read_row["read_at"] == "2026-05-01"

        outcomes = con.execute(
            "SELECT * FROM recommendation_outcomes WHERE read_id=?",
            (read_id,),
        ).fetchall()
        assert outcomes == []

        ev = con.execute(
            "SELECT run_id, occurred_at FROM recommendation_events WHERE event_key=?",
            (f"manual-read:{cand_id}:{read_id:08d}",),
        ).fetchone()
        assert ev is not None
        assert ev["run_id"] is None
        assert ev["occurred_at"] == "2020-04-15"


def test_direct_sync_read_rating_in_connection_anchors_to_earliest_and_preserves_fallbacks(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "direct_sync_reread.db"))
    initialize(seed_demo=False)
    with connect() as con:
        _seed_discover_candidate_and_impression(
            con,
            title="The Tombs of Atuan",
            author="Ursula K. Le Guin",
            isbn13="9780689845369",
            presented_at="2025-11-01T12:00:00+00:00",
            run_id="run-discover-sync-1",
        )
        cur = con.execute(
            "INSERT INTO reads(title, author, isbn, rating, read_at, source) "
            "VALUES(?, ?, ?, ?, ?, ?)",
            (
                "The Tombs of Atuan",
                "Ursula K. Le Guin",
                "9780689845369",
                5.0,
                "2026-05-01",
                "goodreads_csv",
            ),
        )
        reread_id = int(cur.lastrowid or 0)
        con.executemany(
            "INSERT INTO read_completions(read_id, read_at, rating, review, source) "
            "VALUES(?, ?, ?, '', ?)",
            [
                (reread_id, "2020-04-15", 4.0, "goodreads_csv"),
                (reread_id, "2026-05-01", 5.0, "manual"),
            ],
        )
        reread_row = dict(
            con.execute("SELECT * FROM reads WHERE id=?", (reread_id,)).fetchone()
        )
        sync_result = learning.sync_read_rating_in_connection(con, reread_row)
        assert sync_result["outcomes_created"] == 0
        assert sync_result["outcomes_updated"] == 0
        assert (
            con.execute(
                "SELECT * FROM recommendation_outcomes WHERE read_id=?",
                (reread_id,),
            ).fetchall()
            == []
        )
        ev = con.execute(
            "SELECT run_id, occurred_at FROM recommendation_events WHERE event_key=?",
            (f"read:{reread_id:08d}",),
        ).fetchone()
        assert ev is not None
        assert ev["run_id"] is None
        assert ev["occurred_at"] == "2020-04-15"

        # Fallback when read_completions has no dated rows: non-historical read
        # falls back to reads.read_at and then reads.created_at.
        _seed_discover_candidate_and_impression(
            con,
            title="The Farthest Shore",
            author="Ursula K. Le Guin",
            isbn13="9780689845345",
            presented_at="2025-11-01T12:00:00+00:00",
            run_id="run-discover-sync-2",
        )
        cur2 = con.execute(
            "INSERT INTO reads(title, author, isbn, rating, read_at, source, created_at) "
            "VALUES(?, ?, ?, ?, ?, ?, ?)",
            (
                "The Farthest Shore",
                "Ursula K. Le Guin",
                "9780689845345",
                5.0,
                None,
                "manual",
                "2026-01-10T12:00:00+00:00",
            ),
        )
        undated_id = int(cur2.lastrowid or 0)
        con.execute(
            "INSERT INTO read_completions(read_id, read_at, rating, review, source) "
            "VALUES(?, NULL, 5.0, '', 'manual')",
            (undated_id,),
        )
        undated_row = dict(
            con.execute("SELECT * FROM reads WHERE id=?", (undated_id,)).fetchone()
        )
        fallback_result = learning.sync_read_rating_in_connection(con, undated_row)
        assert fallback_result["outcomes_created"] == 1
        fallback_outcomes = con.execute(
            "SELECT label_kind FROM recommendation_outcomes WHERE read_id=?",
            (undated_id,),
        ).fetchall()
        assert len(fallback_outcomes) == 1
        assert fallback_outcomes[0]["label_kind"] == "rating_positive"
        fallback_ev = con.execute(
            "SELECT run_id, occurred_at FROM recommendation_events WHERE event_key=?",
            (f"read:{undated_id:08d}",),
        ).fetchone()
        assert fallback_ev is not None
        assert fallback_ev["run_id"] == "run-discover-sync-2"
        assert fallback_ev["occurred_at"] == "2026-01-10T12:00:00+00:00"
