from pathlib import Path

from fastapi.testclient import TestClient

from afterword_engine import database as db_module
from afterword_engine import main as main_module
from afterword_engine.book_format import (
    normalize_book_format,
    parse_csv_book_format,
    parse_csv_owned_flag,
)
from afterword_engine.config import settings
from afterword_engine.database import (
    FEEDBACK_PREVIOUS_SHORTLIST_POSITION_MIGRATION_VERSION,
    MIGRATIONS,
    OWNED_FORMAT_MIGRATION_VERSION,
    connect,
    initialize,
)
from afterword_engine.ingestion import _parse_csv_import, import_csv
from afterword_engine.main import app
from afterword_engine.recommendation_filters import _matches_recommendation_filter
from tests.auth_helpers import authenticated_headers


def _seed_candidate(
    con,
    *,
    title: str,
    author: str,
    score: float = 0.85,
    status: str = "saved",
    owned: int = 0,
    book_format: str | None = None,
) -> int:
    source_id = int(con.execute("SELECT id FROM sources LIMIT 1").fetchone()["id"])
    key = f"{title.lower()}::{author.lower()}"
    cursor = con.execute(
        "INSERT INTO candidates("
        "title,author,description,source_url,source_id,score,status,owned,book_format,normalized_key"
        ") VALUES(?,?,?,?,?,?,?,?,?,?)",
        (
            title,
            author,
            f"Synopsis for {title}",
            f"https://example.test/{title.lower().replace(' ', '-')}",
            source_id,
            score,
            status,
            owned,
            book_format,
            key,
        ),
    )
    cid = int(cursor.lastrowid)
    con.execute(
        "INSERT OR REPLACE INTO candidate_quality(candidate_id, quality_status, metadata_confidence) "
        "VALUES(?, 'accepted', 0.9)",
        (cid,),
    )
    if status in {"saved", "imported"}:
        con.execute(
            "INSERT INTO feedback(candidate_id, action, previous_status, created_at) "
            "VALUES(?, 'save', 'recommended', '2026-01-15 10:00:00')",
            (cid,),
        )
    con.commit()
    return cid


def test_migration_57_upgrades_rank_enabled_v56_schema_preserving_reads_candidates_and_feedback(
    tmp_path: Path, monkeypatch
):
    assert FEEDBACK_PREVIOUS_SHORTLIST_POSITION_MIGRATION_VERSION == 56
    assert OWNED_FORMAT_MIGRATION_VERSION == 57
    assert any(version == OWNED_FORMAT_MIGRATION_VERSION for version, _ in MIGRATIONS)

    monkeypatch.setattr(settings, "db", str(tmp_path / "upgrade56_to_57.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    full_migrations = list(MIGRATIONS)
    monkeypatch.setattr(
        db_module,
        "MIGRATIONS",
        [
            entry
            for entry in full_migrations
            if entry[0] <= FEEDBACK_PREVIOUS_SHORTLIST_POSITION_MIGRATION_VERSION
        ],
    )
    initialize(seed_demo=False)

    with connect() as con:
        cand_cols_before = {
            str(col[1]) for col in con.execute("PRAGMA table_info(candidates)").fetchall()
        }
        read_cols_before = {
            str(col[1]) for col in con.execute("PRAGMA table_info(reads)").fetchall()
        }
        feedback_cols_before = {
            str(col[1]) for col in con.execute("PRAGMA table_info(feedback)").fetchall()
        }
        assert "shortlist_position" in cand_cols_before
        assert "previous_shortlist_position" in feedback_cols_before
        assert "owned" not in cand_cols_before
        assert "book_format" not in cand_cols_before
        assert "owned" not in read_cols_before
        assert "book_format" not in read_cols_before

        con.execute(
            "INSERT INTO reads(title,author,rating,review,read_at,source) "
            "VALUES('The Left Hand of Darkness','Ursula K. Le Guin',5,'A classic','2025-11-10','manual')"
        )
        ranked_cid = int(
            con.execute(
                "INSERT INTO candidates(title,author,description,source_url,status,shortlist_position,normalized_key) "
                "VALUES('Piranesi','Susanna Clarke','Labyrinth house','https://example.test/piranesi','saved',1,'piranesi::susanna clarke') "
                "RETURNING id"
            ).fetchone()[0]
        )
        removed_cid = int(
            con.execute(
                "INSERT INTO candidates(title,author,description,source_url,status,shortlist_position,normalized_key) "
                "VALUES('A Wizard of Earthsea','Ursula K. Le Guin','Archipelago magic','https://example.test/earthsea','rejected',NULL,'a wizard of earthsea::ursula k. le guin') "
                "RETURNING id"
            ).fetchone()[0]
        )
        con.execute(
            "INSERT INTO feedback(candidate_id,action,previous_status,previous_shortlist_position) "
            "VALUES(?, 'save', 'recommended', NULL)",
            (ranked_cid,),
        )
        con.execute(
            "INSERT INTO feedback(candidate_id,action,previous_status,previous_shortlist_position) "
            "VALUES(?, 'reject', 'saved', 2)",
            (removed_cid,),
        )
        con.commit()

    monkeypatch.setattr(db_module, "MIGRATIONS", full_migrations)
    initialize(seed_demo=False)
    initialize(seed_demo=False)

    with connect() as con:
        applied_versions = {
            int(row["version"])
            for row in con.execute("SELECT version FROM schema_migrations").fetchall()
        }
        cand_cols_after = {
            str(col[1]) for col in con.execute("PRAGMA table_info(candidates)").fetchall()
        }
        read_cols_after = {
            str(col[1]) for col in con.execute("PRAGMA table_info(reads)").fetchall()
        }
        feedback_cols_after = {
            str(col[1]) for col in con.execute("PRAGMA table_info(feedback)").fetchall()
        }
        read_row = con.execute(
            "SELECT title, author, rating, review, read_at, owned, book_format "
            "FROM reads WHERE title='The Left Hand of Darkness'"
        ).fetchone()
        ranked_cand_row = con.execute(
            "SELECT status, shortlist_position, owned, book_format "
            "FROM candidates WHERE id=?",
            (ranked_cid,),
        ).fetchone()
        removed_cand_row = con.execute(
            "SELECT status, shortlist_position, owned, book_format "
            "FROM candidates WHERE id=?",
            (removed_cid,),
        ).fetchone()
        feedback_rows = con.execute(
            "SELECT candidate_id, action, previous_status, previous_shortlist_position "
            "FROM feedback ORDER BY id"
        ).fetchall()

    assert {
        FEEDBACK_PREVIOUS_SHORTLIST_POSITION_MIGRATION_VERSION,
        OWNED_FORMAT_MIGRATION_VERSION,
    } <= applied_versions
    assert {"shortlist_position", "owned", "book_format"} <= cand_cols_after
    assert {"owned", "book_format"} <= read_cols_after
    assert "previous_shortlist_position" in feedback_cols_after

    assert read_row is not None
    assert read_row["author"] == "Ursula K. Le Guin"
    assert int(read_row["rating"]) == 5
    assert read_row["review"] == "A classic"
    assert read_row["read_at"] == "2025-11-10"
    assert int(read_row["owned"]) == 0
    assert read_row["book_format"] is None

    assert ranked_cand_row is not None
    assert ranked_cand_row["status"] == "saved"
    assert int(ranked_cand_row["shortlist_position"]) == 1
    assert int(ranked_cand_row["owned"]) == 0
    assert ranked_cand_row["book_format"] is None

    assert removed_cand_row is not None
    assert removed_cand_row["status"] == "rejected"
    assert removed_cand_row["shortlist_position"] is None
    assert int(removed_cand_row["owned"]) == 0
    assert removed_cand_row["book_format"] is None

    assert len(feedback_rows) == 2
    assert int(feedback_rows[0]["candidate_id"]) == ranked_cid
    assert feedback_rows[0]["action"] == "save"
    assert feedback_rows[0]["previous_status"] == "recommended"
    assert feedback_rows[0]["previous_shortlist_position"] is None
    assert int(feedback_rows[1]["candidate_id"]) == removed_cid
    assert feedback_rows[1]["action"] == "reject"
    assert feedback_rows[1]["previous_status"] == "saved"
    assert int(feedback_rows[1]["previous_shortlist_position"]) == 2


def test_book_format_and_owned_normalization_helpers():
    assert normalize_book_format("Hardcover") == "print"
    assert normalize_book_format("Mass Market Paperback") == "print"
    assert normalize_book_format("Kindle Edition") == "ebook"
    assert normalize_book_format("EPUB, MOBI") == "ebook"
    assert normalize_book_format("Audible Audio") == "audiobook"
    assert normalize_book_format("mp3") == "audiobook"
    assert normalize_book_format("Clay Tablet") is None
    assert normalize_book_format("") is None
    assert normalize_book_format(None) is None

    assert parse_csv_owned_flag({"Owned Copies": "2"}) == 1
    assert parse_csv_owned_flag({"Owned Copies": "0"}) == 0
    assert parse_csv_owned_flag({"Owned": "Yes"}) == 1
    assert parse_csv_owned_flag({"Owned": "false"}) == 0
    assert parse_csv_owned_flag({"Is Owned": "true"}) == 1
    assert parse_csv_owned_flag({}) == 0

    assert parse_csv_book_format({"Binding": "Kindle Edition"}) == "ebook"
    assert parse_csv_book_format({"Format": "digital"}) == "ebook"
    assert parse_csv_book_format({"Reading Format": "Audio"}) == "audiobook"
    assert parse_csv_book_format({"book_format": "print"}) == "print"
    assert parse_csv_book_format({"formats": "epub, pdf"}) == "ebook"
    assert parse_csv_book_format({"Binding": "Unknown Binding"}) is None


def test_csv_import_parses_owned_and_book_format_across_formats(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "csv-owned-format.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    initialize(seed_demo=False)

    # Goodreads CSV with Owned Copies and Binding (including unknown format text -> None)
    goodreads_csv = (
        "Title,Author,My Rating,Exclusive Shelf,Date Read,Binding,Owned Copies\n"
        "Dune,Frank Herbert,5,read,2026/01/05,Hardcover,1\n"
        "Neuromancer,William Gibson,4,read,2026/01/06,Kindle Edition,0\n"
        "Hyperion,Dan Simmons,5,read,2026/01/07,Audible Audio,2\n"
        "Ancillary Justice,Ann Leckie,4,read,2026/01/08,Leather Scroll,0\n"
        "Piranesi,Susanna Clarke,0,to-read,,Paperback,1\n"
    ).encode("utf-8")

    parsed = _parse_csv_import(goodreads_csv)
    by_title = {item["title"]: item for item in parsed["parsed_reads"].values()}
    assert by_title["Dune"]["owned"] == 1
    assert by_title["Dune"]["book_format"] == "print"
    assert by_title["Neuromancer"]["owned"] == 0
    assert by_title["Neuromancer"]["book_format"] == "ebook"
    assert by_title["Hyperion"]["owned"] == 1
    assert by_title["Hyperion"]["book_format"] == "audiobook"
    assert by_title["Ancillary Justice"]["owned"] == 0
    assert by_title["Ancillary Justice"]["book_format"] is None
    assert len(parsed["shelf_rows"]) == 1
    assert parsed["shelf_rows"][0][1] == "Piranesi"
    assert parsed["shelf_rows"][0][7] == 1
    assert parsed["shelf_rows"][0][8] == "print"

    # Seed a matching candidate so to-read shelf propagates owned/book_format
    with connect() as con:
        cid = _seed_candidate(
            con,
            title="Piranesi",
            author="Susanna Clarke",
            status="saved",
            owned=0,
            book_format=None,
        )

    import_csv(goodreads_csv)

    with connect() as con:
        read_rows = {
            row["title"]: (int(row["owned"]), row["book_format"])
            for row in con.execute("SELECT title, owned, book_format FROM reads").fetchall()
        }
        cand_row = con.execute(
            "SELECT owned, book_format FROM candidates WHERE id=?", (cid,)
        ).fetchone()

    assert read_rows["Dune"] == (1, "print")
    assert read_rows["Neuromancer"] == (0, "ebook")
    assert read_rows["Hyperion"] == (1, "audiobook")
    assert read_rows["Ancillary Justice"] == (0, None)
    assert cand_row is not None
    assert int(cand_row["owned"]) == 1
    assert cand_row["book_format"] == "print"

    # StoryGraph CSV
    storygraph_csv = (
        "Title,Authors,Star Rating,Read Status,Format,Owned?\n"
        "The Fifth Season,N. K. Jemisin,5,read,digital,Yes\n"
        "A Memory Called Empire,Arkady Martine,4.5,read,audio,No\n"
    ).encode("utf-8")
    sg_parsed = _parse_csv_import(storygraph_csv)
    sg_by_title = {item["title"]: item for item in sg_parsed["parsed_reads"].values()}
    assert sg_by_title["The Fifth Season"]["owned"] == 1
    assert sg_by_title["The Fifth Season"]["book_format"] == "ebook"
    assert sg_by_title["A Memory Called Empire"]["owned"] == 0
    assert sg_by_title["A Memory Called Empire"]["book_format"] == "audiobook"

    # Hardcover CSV
    hardcover_csv = (
        "Title,Author,Rating,Status,Reading Format,Owned\n"
        "Station Eleven,Emily St. John Mandel,5,read,Physical,true\n"
    ).encode("utf-8")
    hc_parsed = _parse_csv_import(hardcover_csv)
    hc_read = next(iter(hc_parsed["parsed_reads"].values()))
    assert hc_read["owned"] == 1
    assert hc_read["book_format"] == "print"

    # Calibre CSV
    calibre_csv = (
        "title,authors,rating,formats,owned\n"
        "Solaris,Stanislaw Lem,4,\"epub, mobi\",yes\n"
    ).encode("utf-8")
    cal_parsed = _parse_csv_import(calibre_csv)
    cal_read = next(iter(cal_parsed["parsed_reads"].values()))
    assert cal_read["owned"] == 1
    assert cal_read["book_format"] == "ebook"


def test_recommendation_filter_helper_for_owned_and_book_format():
    item_owned_print = {
        "title": "Dune",
        "author": "Frank Herbert",
        "owned": True,
        "book_format": "print",
    }
    item_unowned_ebook = {
        "title": "Neuromancer",
        "author": "William Gibson",
        "owned": False,
        "book_format": "ebook",
    }
    item_owned_none = {
        "title": "Piranesi",
        "author": "Susanna Clarke",
        "owned": True,
        "book_format": None,
    }

    assert _matches_recommendation_filter(item_owned_print, owned_only=True)
    assert not _matches_recommendation_filter(item_unowned_ebook, owned_only=True)
    assert _matches_recommendation_filter(item_owned_print, book_format="print")
    assert not _matches_recommendation_filter(item_owned_print, book_format="ebook")
    assert not _matches_recommendation_filter(item_owned_none, book_format="print")
    assert _matches_recommendation_filter(item_owned_print, owned_only=True, book_format="print")
    assert not _matches_recommendation_filter(
        item_unowned_ebook, owned_only=True, book_format="ebook"
    )


def test_candidate_metadata_and_reading_history_updates_skip_rescore_and_persist(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "metadata-updates.db"))
    monkeypatch.setattr(settings, "backup_dir", "")

    enqueued_jobs: list[str] = []
    monkeypatch.setattr(
        main_module,
        "enqueue_job",
        lambda kind, *args, **kwargs: enqueued_jobs.append(kind) or 999,
    )

    initialize(seed_demo=False)
    with connect() as con:
        cid1 = _seed_candidate(
            con,
            title="Dune",
            author="Frank Herbert",
            score=0.92,
            status="saved",
            owned=0,
            book_format=None,
        )
        cid2 = _seed_candidate(
            con,
            title="Neuromancer",
            author="William Gibson",
            score=0.81,
            status="saved",
            owned=1,
            book_format="ebook",
        )
        cursor = con.execute(
            "INSERT INTO reads(title,author,rating,source,owned,book_format) "
            "VALUES('Hyperion','Dan Simmons',5,'manual',0,NULL)"
        )
        read_id = int(cursor.lastrowid)
        con.commit()

    client = TestClient(app)
    headers = authenticated_headers()

    # Update candidate metadata via PUT /api/recommendations/{candidate_id}/metadata
    resp = client.put(
        f"/api/recommendations/{cid1}/metadata",
        json={"owned": True, "book_format": "print"},
        headers=headers,
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["id"] == cid1
    assert body["owned"] is True
    assert body["book_format"] == "print"
    assert body["job_id"] is None
    assert enqueued_jobs == []

    # Invalid book_format rejected with 400 or 422
    bad_resp = client.put(
        f"/api/recommendations/{cid1}/metadata",
        json={"book_format": "scroll"},
        headers=headers,
    )
    assert bad_resp.status_code in {400, 422}

    # Verify score was untouched
    with connect() as con:
        cand_row = con.execute(
            "SELECT score, owned, book_format FROM candidates WHERE id=?", (cid1,)
        ).fetchone()
    assert cand_row is not None
    assert abs(float(cand_row["score"]) - 0.92) < 1e-6
    assert int(cand_row["owned"]) == 1
    assert cand_row["book_format"] == "print"

    # Filter shortlist via GET /api/recommendations?view=saved&owned_only=true&book_format=print
    list_resp = client.get(
        "/api/recommendations",
        params={"view": "saved", "owned_only": "true", "book_format": "print"},
        headers=headers,
    )
    assert list_resp.status_code == 200
    items = list_resp.json()
    assert [item["id"] for item in items] == [cid1]
    assert items[0]["owned"] is True
    assert items[0]["book_format"] == "print"

    # Filter shortlist by ebook returns cid2
    ebook_resp = client.get(
        "/api/recommendations",
        params={"view": "saved", "book_format": "ebook"},
        headers=headers,
    )
    assert ebook_resp.status_code == 200
    assert [item["id"] for item in ebook_resp.json()] == [cid2]

    # Invalid book_format query returns 400
    invalid_query = client.get(
        "/api/recommendations",
        params={"view": "saved", "book_format": "vinyl"},
        headers=headers,
    )
    assert invalid_query.status_code == 400

    # Update reading history owned + book_format without enqueuing rescore
    rh_resp = client.put(
        f"/api/reading-history/{read_id}",
        json={"owned": True, "book_format": "audiobook"},
        headers=headers,
    )
    assert rh_resp.status_code == 200
    rh_body = rh_resp.json()
    assert rh_body["owned"] is True
    assert rh_body["book_format"] == "audiobook"
    assert rh_body["job_id"] is None
    assert enqueued_jobs == []

    # Verify GET /api/reading-history returns owned and book_format
    history_resp = client.get("/api/reading-history", headers=headers)
    assert history_resp.status_code == 200
    history_items = history_resp.json()
    matching = [item for item in history_items if item["id"] == read_id]
    assert len(matching) == 1
    assert matching[0]["owned"] is True
    assert matching[0]["book_format"] == "audiobook"

    # Clear book_format back to null
    clear_resp = client.put(
        f"/api/reading-history/{read_id}",
        json={"book_format": None},
        headers=headers,
    )
    assert clear_resp.status_code == 200
    assert clear_resp.json()["owned"] is True
    assert clear_resp.json()["book_format"] is None
    assert enqueued_jobs == []


def test_candidate_to_read_transition_preserves_and_overrides_owned_and_book_format(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "transition.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    monkeypatch.setattr(main_module, "enqueue_job", lambda *args, **kwargs: 101)
    initialize(seed_demo=False)

    with connect() as con:
        cid_preserve = _seed_candidate(
            con,
            title="Piranesi",
            author="Susanna Clarke",
            status="saved",
            owned=1,
            book_format="print",
        )
        cid_override = _seed_candidate(
            con,
            title="The Dispossessed",
            author="Ursula K. Le Guin",
            status="saved",
            owned=1,
            book_format="print",
        )

    client = TestClient(app)
    headers = authenticated_headers()

    # Transition without explicit owned/book_format -> preserves candidate values
    r1 = client.post(
        f"/api/recommendations/{cid_preserve}/read",
        json={"rating": 5},
        headers=headers,
    )
    assert r1.status_code == 200
    with connect() as con:
        row1 = con.execute(
            "SELECT owned, book_format FROM reads WHERE title='Piranesi'"
        ).fetchone()
    assert row1 is not None
    assert int(row1["owned"]) == 1
    assert row1["book_format"] == "print"

    # Transition with explicit overrides -> honors overrides
    r2 = client.post(
        f"/api/recommendations/{cid_override}/read",
        json={"rating": 5, "owned": False, "book_format": "audiobook"},
        headers=headers,
    )
    assert r2.status_code == 200
    with connect() as con:
        row2 = con.execute(
            "SELECT owned, book_format FROM reads WHERE title='The Dispossessed'"
        ).fetchone()
    assert row2 is not None
    assert int(row2["owned"]) == 0
    assert row2["book_format"] == "audiobook"


def test_recommendations_combines_owned_format_and_release_asc_sort(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "owned_format_release_sort.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    initialize(seed_demo=False)

    with connect() as con:
        later_id = _seed_candidate(
            con,
            title="Later Owned Print",
            author="Author A",
            score=0.95,
            status="saved",
            owned=1,
            book_format="print",
        )
        sooner_id = _seed_candidate(
            con,
            title="Sooner Owned Print",
            author="Author B",
            score=0.70,
            status="saved",
            owned=1,
            book_format="print",
        )
        other_fmt_id = _seed_candidate(
            con,
            title="Owned Ebook",
            author="Author C",
            score=0.99,
            status="saved",
            owned=1,
            book_format="ebook",
        )
        con.execute(
            "UPDATE candidates SET release_date='2027-08-15', date_kind='day' WHERE id=?",
            (later_id,),
        )
        con.execute(
            "UPDATE candidates SET release_date='2027-03-01', date_kind='day' WHERE id=?",
            (sooner_id,),
        )
        con.execute(
            "UPDATE candidates SET release_date='2027-01-10', date_kind='day' WHERE id=?",
            (other_fmt_id,),
        )
        con.commit()

    client = TestClient(app)
    headers = authenticated_headers()
    resp = client.get(
        "/api/recommendations?status=saved&owned_only=true&book_format=print&sort=release_asc",
        headers=headers,
    )
    assert resp.status_code == 200
    titles = [item["title"] for item in resp.json()]
    assert titles == ["Sooner Owned Print", "Later Owned Print"]


def test_migration_65_upgrades_populated_contributor_v64_schema_and_is_idempotent(
    tmp_path: Path, monkeypatch
):
    from afterword_engine.database import (
        NARRATOR_TRANSLATOR_MIGRATION_VERSION,
        SHELF_ACQUISITION_MIGRATION_VERSION,
    )

    assert NARRATOR_TRANSLATOR_MIGRATION_VERSION == 64
    assert SHELF_ACQUISITION_MIGRATION_VERSION == 65

    monkeypatch.setattr(settings, "db", str(tmp_path / "upgrade64_to_65.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    full_migrations = list(MIGRATIONS)
    monkeypatch.setattr(
        db_module,
        "MIGRATIONS",
        [
            entry
            for entry in full_migrations
            if entry[0] <= NARRATOR_TRANSLATOR_MIGRATION_VERSION
        ],
    )
    initialize(seed_demo=False)

    with connect() as con:
        read_cols_before = {
            str(col[1]) for col in con.execute("PRAGMA table_info(reads)").fetchall()
        }
        cand_cols_before = {
            str(col[1])
            for col in con.execute("PRAGMA table_info(candidates)").fetchall()
        }
        assert {"narrator", "translator"} <= read_cols_before
        assert {"narrator", "translator"} <= cand_cols_before
        for col in (
            "shelf_location",
            "acquisition_source",
            "acquired_at",
            "purchase_price",
        ):
            assert col not in read_cols_before
            assert col not in cand_cols_before
        con.execute(
            "INSERT INTO reads(title,author,narrator,translator,rating,read_at,source,owned,book_format) "
            "VALUES('The Three-Body Problem','Cixin Liu','Luke Daniels','Ken Liu',5,'2025-10-01','manual',1,'print')"
        )
        con.execute(
            "INSERT INTO candidates(title,author,narrator,translator,description,source_url,status,owned,book_format,normalized_key) "
            "VALUES('Solaris','Stanisław Lem','Simon Vance','Joanna Kilmartin','Ocean planet','https://example.test/solaris','saved',1,'audiobook','solaris::stanislaw lem')"
        )
        con.commit()

    monkeypatch.setattr(db_module, "MIGRATIONS", full_migrations)
    initialize(seed_demo=False)
    # Replay initialize() to verify idempotency.
    initialize(seed_demo=False)

    with connect() as con:
        applied_versions = {
            int(row["version"])
            for row in con.execute("SELECT version FROM schema_migrations").fetchall()
        }
        assert {
            NARRATOR_TRANSLATOR_MIGRATION_VERSION,
            SHELF_ACQUISITION_MIGRATION_VERSION,
        } <= applied_versions

        read_cols_after = {
            str(col[1]) for col in con.execute("PRAGMA table_info(reads)").fetchall()
        }
        cand_cols_after = {
            str(col[1])
            for col in con.execute("PRAGMA table_info(candidates)").fetchall()
        }
        expected_new_cols = {
            "shelf_location",
            "acquisition_source",
            "acquired_at",
            "purchase_price",
        }
        assert expected_new_cols <= read_cols_after
        assert expected_new_cols <= cand_cols_after

        read_row = con.execute(
            "SELECT narrator, translator, owned, book_format, "
            "shelf_location, acquisition_source, acquired_at, purchase_price "
            "FROM reads WHERE title='The Three-Body Problem'"
        ).fetchone()
        assert read_row["narrator"] == "Luke Daniels"
        assert read_row["translator"] == "Ken Liu"
        assert read_row["owned"] == 1
        assert read_row["book_format"] == "print"
        assert read_row["shelf_location"] is None
        assert read_row["acquisition_source"] is None
        assert read_row["acquired_at"] is None
        assert read_row["purchase_price"] is None

        cand_row = con.execute(
            "SELECT narrator, translator, owned, book_format, "
            "shelf_location, acquisition_source, acquired_at, purchase_price "
            "FROM candidates WHERE title='Solaris'"
        ).fetchone()
        assert cand_row["narrator"] == "Simon Vance"
        assert cand_row["translator"] == "Joanna Kilmartin"
        assert cand_row["owned"] == 1
        assert cand_row["book_format"] == "audiobook"
        assert cand_row["shelf_location"] is None
        assert cand_row["acquisition_source"] is None
        assert cand_row["acquired_at"] is None
        assert cand_row["purchase_price"] is None

        # Verify new shelf/acquisition columns are writable alongside preserved contributor fields.
        con.execute(
            "UPDATE reads SET shelf_location='Study · Shelf 1', acquisition_source='Powell''s', "
            "acquired_at='2025-09-15', purchase_price='$18.00' WHERE title='The Three-Body Problem'"
        )
        updated_read = con.execute(
            "SELECT narrator, translator, shelf_location, acquisition_source, acquired_at, purchase_price "
            "FROM reads WHERE title='The Three-Body Problem'"
        ).fetchone()
        assert updated_read["narrator"] == "Luke Daniels"
        assert updated_read["translator"] == "Ken Liu"
        assert updated_read["shelf_location"] == "Study · Shelf 1"
        assert updated_read["acquisition_source"] == "Powell's"
        assert updated_read["acquired_at"] == "2025-09-15"
        assert updated_read["purchase_price"] == "$18.00"


def test_shelf_and_acquisition_metadata_endpoints_validate_persist_and_preserve(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "shelf-meta.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    initialize(seed_demo=False)

    enqueued_jobs: list[str] = []
    monkeypatch.setattr(
        main_module,
        "enqueue_followup_job",
        lambda kind, *args, **kwargs: enqueued_jobs.append(str(kind)) or "job-should-not-run",
    )

    with connect() as con:
        cid = _seed_candidate(
            con,
            title="The Dispossessed",
            author="Ursula K. Le Guin",
            status="saved",
            owned=1,
            book_format="print",
        )
        read_id = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source,owned,book_format) "
                "VALUES('Hyperion','Dan Simmons',5,'2026-01-12','manual',1,'print') RETURNING id"
            ).fetchone()[0]
        )
        con.commit()

    client = TestClient(app)
    headers = authenticated_headers()

    # Candidate PUT: set all four fields with trimming and multi-currency price
    res = client.put(
        f"/api/recommendations/{cid}/metadata",
        json={
            "shelf_location": "  Living Room · Shelf 2  ",
            "acquisition_source": "  Powell's Books  ",
            "acquired_at": "2026-02-14",
            "purchase_price": "  $18.50  ",
        },
        headers=headers,
    )
    assert res.status_code == 200
    body = res.json()
    assert body["shelf_location"] == "Living Room · Shelf 2"
    assert body["acquisition_source"] == "Powell's Books"
    assert body["acquired_at"] == "2026-02-14"
    assert body["purchase_price"] == "$18.50"
    assert body["owned"] is True
    assert body["book_format"] == "print"
    assert body["job_id"] is None
    assert enqueued_jobs == []

    # Candidate partial update preserves untouched fields and clears blank/null
    partial = client.put(
        f"/api/recommendations/{cid}/metadata",
        json={"acquired_at": "2026-02", "purchase_price": "   "},
        headers=headers,
    )
    assert partial.status_code == 200
    pbody = partial.json()
    assert pbody["shelf_location"] == "Living Room · Shelf 2"
    assert pbody["acquisition_source"] == "Powell's Books"
    assert pbody["acquired_at"] == "2026-02"
    assert pbody["purchase_price"] is None

    # Candidate GET serialization returns stored fields
    recs = client.get("/api/recommendations?status=saved", headers=headers)
    assert recs.status_code == 200
    rec_item = next(item for item in recs.json() if item["id"] == cid)
    assert rec_item["shelf_location"] == "Living Room · Shelf 2"
    assert rec_item["acquisition_source"] == "Powell's Books"
    assert rec_item["acquired_at"] == "2026-02"
    assert rec_item["purchase_price"] is None

    # Candidate validation errors
    for bad_payload in (
        {"acquired_at": "2026-02-30"},
        {"acquired_at": "not-a-date"},
        {"shelf_location": "x" * 121},
        {"acquisition_source": "y" * 121},
        {"purchase_price": "z" * 41},
        {"shelf_location": 123},
    ):
        bad = client.put(
            f"/api/recommendations/{cid}/metadata",
            json=bad_payload,
            headers=headers,
        )
        assert bad.status_code == 400

    # Reading History PUT: set all four fields without triggering taste recalculation
    rh_res = client.put(
        f"/api/reading-history/{read_id}",
        json={
            "shelf_location": "Office.Case 1.Shelf 3",
            "acquisition_source": "Independent Bookshop",
            "acquired_at": "2025",
            "purchase_price": "12 EUR",
        },
        headers=headers,
    )
    assert rh_res.status_code == 200
    rh_body = rh_res.json()
    assert rh_body["shelf_location"] == "Office.Case 1.Shelf 3"
    assert rh_body["acquisition_source"] == "Independent Bookshop"
    assert rh_body["acquired_at"] == "2025"
    assert rh_body["purchase_price"] == "12 EUR"
    assert rh_body["job_id"] is None
    assert enqueued_jobs == []

    # Reading History partial clear via null preserves other fields
    rh_clear = client.put(
        f"/api/reading-history/{read_id}",
        json={"shelf_location": None},
        headers=headers,
    )
    assert rh_clear.status_code == 200
    assert rh_clear.json()["shelf_location"] is None
    assert rh_clear.json()["acquisition_source"] == "Independent Bookshop"
    assert rh_clear.json()["acquired_at"] == "2025"
    assert rh_clear.json()["purchase_price"] == "12 EUR"

    # GET /api/reading-history includes the four fields
    history_res = client.get("/api/reading-history", headers=headers)
    assert history_res.status_code == 200
    read_item = next(item for item in history_res.json() if item["id"] == read_id)
    assert read_item["shelf_location"] is None
    assert read_item["acquisition_source"] == "Independent Bookshop"
    assert read_item["acquired_at"] == "2025"
    assert read_item["purchase_price"] == "12 EUR"


def test_migrations_66_and_67_and_recommended_by_metadata_and_mark_read_carryover(
    tmp_path: Path, monkeypatch
):
    from afterword_engine.database import (
        AUDIO_MINUTES_MIGRATION_VERSION,
        RECOMMENDED_BY_MIGRATION_VERSION,
        SHELF_ACQUISITION_MIGRATION_VERSION,
    )

    assert AUDIO_MINUTES_MIGRATION_VERSION == 66
    assert RECOMMENDED_BY_MIGRATION_VERSION == 67

    monkeypatch.setattr(settings, "db", str(tmp_path / "upgrade65_to_67.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    full_migrations = list(MIGRATIONS)
    monkeypatch.setattr(
        db_module,
        "MIGRATIONS",
        [
            entry
            for entry in full_migrations
            if entry[0] <= SHELF_ACQUISITION_MIGRATION_VERSION
        ],
    )
    initialize(seed_demo=False)

    with connect() as con:
        read_cols_before = {
            str(col[1]) for col in con.execute("PRAGMA table_info(reads)").fetchall()
        }
        cand_cols_before = {
            str(col[1])
            for col in con.execute("PRAGMA table_info(candidates)").fetchall()
        }
        assert "recommended_by" not in read_cols_before
        assert "recommended_by" not in cand_cols_before
        assert "audio_minutes" not in read_cols_before
        assert "audio_minutes" not in cand_cols_before

    monkeypatch.setattr(db_module, "MIGRATIONS", full_migrations)
    initialize(seed_demo=False)
    initialize(seed_demo=False)

    with connect() as con:
        read_cols_after = {
            str(col[1]) for col in con.execute("PRAGMA table_info(reads)").fetchall()
        }
        cand_cols_after = {
            str(col[1])
            for col in con.execute("PRAGMA table_info(candidates)").fetchall()
        }
        assert "recommended_by" in read_cols_after
        assert "recommended_by" in cand_cols_after
        assert "audio_minutes" in read_cols_after
        assert "audio_minutes" in cand_cols_after
        cand_id = _seed_candidate(
            con,
            title="Piranesi",
            author="Susanna Clarke",
            status="saved",
        )
        existing_cand_id = _seed_candidate(
            con,
            title="Dune",
            author="Frank Herbert",
            status="saved",
        )
        con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source,recommended_by) "
            "VALUES('Dune','Frank Herbert',5,'2025-01-01','manual','Original Recommender')"
        )
        read_id = int(
            con.execute(
                "SELECT id FROM reads WHERE title='Dune'"
            ).fetchone()["id"]
        )
        con.commit()

    enqueued_jobs: list[str] = []
    monkeypatch.setattr(
        main_module,
        "enqueue_followup_job",
        lambda kind, *args, **kwargs: enqueued_jobs.append(str(kind)) or "job-1",
    )

    client = TestClient(app)
    headers = authenticated_headers()

    # Set recommended_by on candidate (trims & collapses newlines) without taste recalculation
    cand_res = client.put(
        f"/api/recommendations/{cand_id}/metadata",
        json={"recommended_by": "  Alice\n  Smith  "},
        headers=headers,
    )
    assert cand_res.status_code == 200
    assert cand_res.json()["recommended_by"] == "Alice Smith"
    assert cand_res.json()["job_id"] is None
    assert enqueued_jobs == []

    # Reject > 120 chars and non-string
    assert (
        client.put(
            f"/api/recommendations/{cand_id}/metadata",
            json={"recommended_by": "x" * 121},
            headers=headers,
        ).status_code
        == 400
    )
    assert (
        client.put(
            f"/api/recommendations/{cand_id}/metadata",
            json={"recommended_by": 42},
            headers=headers,
        ).status_code
        == 400
    )

    # Mark Read carries recommended_by over from candidate to new read
    mark_res = client.post(
        f"/api/recommendations/{cand_id}/read",
        json={"rating": 5},
        headers=headers,
    )
    assert mark_res.status_code == 200
    with connect() as con:
        new_read = con.execute(
            "SELECT recommended_by FROM reads WHERE title='Piranesi'"
        ).fetchone()
        assert new_read is not None
        assert new_read["recommended_by"] == "Alice Smith"

    # Mark Read on a candidate whose read already has a non-empty recommender preserves existing
    client.put(
        f"/api/recommendations/{existing_cand_id}/metadata",
        json={"recommended_by": "New Recommender"},
        headers=headers,
    )
    mark_existing = client.post(
        f"/api/recommendations/{existing_cand_id}/read",
        json={"rating": 4.5},
        headers=headers,
    )
    assert mark_existing.status_code == 200
    with connect() as con:
        existing_read = con.execute(
            "SELECT recommended_by FROM reads WHERE id=?",
            (read_id,),
        ).fetchone()
        assert existing_read["recommended_by"] == "Original Recommender"

    # Reading history PUT updates and clears recommended_by
    rh_res = client.put(
        f"/api/reading-history/{read_id}",
        json={"recommended_by": "  Book\tClub  "},
        headers=headers,
    )
    assert rh_res.status_code == 200
    assert rh_res.json()["recommended_by"] == "Book Club"

    rh_clear = client.put(
        f"/api/reading-history/{read_id}",
        json={"recommended_by": "   "},
        headers=headers,
    )
    assert rh_clear.status_code == 200
    assert rh_clear.json()["recommended_by"] is None
