from fastapi.testclient import TestClient

from afterword_engine.config import settings
from afterword_engine.database import (
    _repair_legacy_pasted_source_urls,
    initialize,
    recompute_candidate_sources,
    row,
    rows,
    transaction,
    upsert_candidate_source,
)
from afterword_engine.ingestion import (
    _persist_scanned_candidate_items,
    parse_pasted_book_list,
)
from afterword_engine.main import _reconcile_post_audit_sources, app
from auth_helpers import authenticated_headers


def test_parse_pasted_book_list_formats():
    sample = """
    1. THE MINISTRY OF TIME, by Kaliane Bradley. (Avid Reader, $29.) A time-travel romance.
    - James — Percival Everett
    • Martyr! - Kaveh Akbar
    Intermezzo
    By Sally Rooney
    """
    items = parse_pasted_book_list(sample, source_url="pasted://test")
    assert [(i["title"], i["author"]) for i in items] == [
        ("The Ministry Of Time", "Kaliane Bradley"),
        ("James", "Percival Everett"),
        ("Martyr!", "Kaveh Akbar"),
        ("Intermezzo", "Sally Rooney"),
    ]
    assert "time-travel romance" in items[0]["description"]


def test_parse_pasted_book_list_preserves_initials_and_abbreviations():
    sample = """
    1. The Fifth Season, by N. K. Jemisin. (Orbit, $28.) A broken earth trilogy.
    2. The Fellowship of the Ring by J. R. R. Tolkien. An epic quest across Middle-earth.
    3. Babel by R. F. Kuang (Harper Voyager)
    4. The Left Hand of Darkness, by Ursula K. Le Guin. A classic of science fiction.
    5. Do Androids Dream of Electric Sheep? by Philip K. Dick
    6. Sea of Tranquility by Emily St. John Mandel. Time travel and plague.
    7. The Cat in the Hat by Dr. Seuss. A children's classic.
    8. Slaughterhouse-Five by Kurt Vonnegut Jr. (Dial Press)
    9. The Hobbit by J.R.R. Tolkien
    """
    items = parse_pasted_book_list(sample, source_url="")
    assert [(i["title"], i["author"]) for i in items] == [
        ("The Fifth Season", "N. K. Jemisin"),
        ("The Fellowship of the Ring", "J. R. R. Tolkien"),
        ("Babel", "R. F. Kuang"),
        ("The Left Hand of Darkness", "Ursula K. Le Guin"),
        ("Do Androids Dream of Electric Sheep?", "Philip K. Dick"),
        ("Sea of Tranquility", "Emily St. John Mandel"),
        ("The Cat in the Hat", "Dr. Seuss"),
        ("Slaughterhouse-Five", "Kurt Vonnegut Jr"),
        ("The Hobbit", "J.R.R. Tolkien"),
    ]
    assert "broken earth trilogy" in items[0]["description"]
    assert items[1]["description"] == "An epic quest across Middle-earth."
    assert items[2]["description"] == "(Harper Voyager)"
    assert items[3]["description"] == "A classic of science fiction."
    assert items[4]["description"] == ""
    assert items[5]["description"] == "Time travel and plague."
    assert items[6]["description"] == "A children's classic."
    assert items[7]["description"] == "(Dial Press)"
    assert items[8]["description"] == ""
    assert all(i["source_url"] == "" for i in items)


def test_paste_source_endpoint_creates_pasted_source_and_enqueues_quality_audit(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    initialize(seed_demo=False)
    with TestClient(app, headers=authenticated_headers()) as client:
        resp = client.post(
            "/api/sources/paste",
            json={
                "name": "NYT Notable Books 2026",
                "text": "1. James — Percival Everett\n2. The Fifth Season by N. K. Jemisin\n",
            },
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["imported"] == 2
        assert data["source"]["kind"] == "pasted"
        assert data["source"]["lifecycle"] == "one_time"
        assert data["source"]["name"] == "NYT Notable Books 2026"
        assert data["source"]["url"].startswith("pasted://")
        assert data["source"]["last_status"] == "ok:2"
        assert data["source"]["is_custom"] is False

        queued_job = row("SELECT id, kind, status FROM jobs WHERE id=?", (data["job_id"],))
        assert queued_job is not None
        assert queued_job["kind"] == "candidate_quality"

        candidates = rows(
            "SELECT id, title, author, source_url FROM candidates WHERE source_id=? ORDER BY title",
            (data["id"],),
        )
        assert [(c["title"], c["author"], c["source_url"]) for c in candidates] == [
            ("James", "Percival Everett", ""),
            ("The Fifth Season", "N. K. Jemisin", ""),
        ]
        cs_urls = rows(
            "SELECT source_url FROM candidate_sources WHERE source_id=?",
            (data["id"],),
        )
        assert [r["source_url"] for r in cs_urls] == ["", ""]

        # Refresh endpoint must reject pasted sources with HTTP 400.
        refresh_resp = client.post(f"/api/sources/{data['id']}/refresh")
        assert refresh_resp.status_code == 400
        assert "web sources" in refresh_resp.json()["detail"].lower()

        empty_resp = client.post(
            "/api/sources/paste",
            json={"name": "Empty", "text": "just some random words without a book"},
        )
        assert empty_resp.status_code == 400


def test_pasted_source_reconcile_post_audit_updates_status(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    initialize(seed_demo=False)
    with TestClient(app, headers=authenticated_headers()) as client:
        resp = client.post(
            "/api/sources/paste",
            json={
                "name": "Unverified List",
                "text": "1. Phantom Book by Nobody Real\n",
            },
        )
        assert resp.status_code == 200, resp.text
        source_id = resp.json()["id"]

    cand = row("SELECT id FROM candidates WHERE source_id=?", (source_id,))
    assert cand is not None

    with transaction() as con:
        con.execute(
            "UPDATE candidate_quality SET quality_status='quarantine', flags_json='[\"unverified\"]' WHERE candidate_id=?",
            (cand["id"],),
        )

    changed = _reconcile_post_audit_sources()
    assert any(s["id"] == source_id and s["last_status"] == "unverified:0" for s in changed)
    assert row("SELECT last_status FROM sources WHERE id=?", (source_id,))["last_status"] == "unverified:0"

    # Outage quarantine transitions to deferred:1.
    with transaction() as con:
        con.execute(
            "UPDATE candidate_quality SET quality_status='quarantine', flags_json='[\"catalog_provider_unavailable\"]' WHERE candidate_id=?",
            (cand["id"],),
        )
    changed_deferred = _reconcile_post_audit_sources()
    assert any(s["id"] == source_id and s["last_status"] == "deferred:1" for s in changed_deferred)
    assert row("SELECT last_status FROM sources WHERE id=?", (source_id,))["last_status"] == "deferred:1"


def test_web_source_overrides_pasted_url_and_priority(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    initialize(seed_demo=False)

    with transaction() as con:
        pasted_id = con.execute(
            "INSERT INTO sources(name,url,kind,enabled,weight,lifecycle) VALUES(?,?,?,?,?,?)",
            ("Pasted List", "pasted://abc123", "pasted", 1, 1.0, "one_time"),
        ).lastrowid
        web_id = con.execute(
            "INSERT INTO sources(name,url,kind,enabled,weight,lifecycle) VALUES(?,?,?,?,?,?)",
            ("Web List", "https://books.example/list", "web", 1, 1.0, "permanent"),
        ).lastrowid
        assoc_id = con.execute(
            "INSERT INTO sources(name,url,kind,enabled,weight,lifecycle) VALUES(?,?,?,?,?,?)",
            ("Assoc", "association://recs", "association", 1, 1.0, "permanent"),
        ).lastrowid
        pasted_source = dict(con.execute("SELECT * FROM sources WHERE id=?", (pasted_id,)).fetchone())
        web_source = dict(con.execute("SELECT * FROM sources WHERE id=?", (web_id,)).fetchone())

        # Persist pasted candidate first with a legacy pasted:// URL to verify override.
        _persist_scanned_candidate_items(
            con,
            pasted_source,
            [{"title": "The Fifth Season", "author": "N. K. Jemisin", "source_url": "pasted://abc123"}],
        )
        cand = con.execute(
            "SELECT id, source_id, source_url FROM candidates WHERE title='The Fifth Season'"
        ).fetchone()
        assert cand["source_id"] == pasted_id
        assert cand["source_url"] == "pasted://abc123"

        # Now scan a web source containing the same book: web source must win both source_id and source_url.
        _persist_scanned_candidate_items(
            con,
            web_source,
            [
                {
                    "title": "The Fifth Season",
                    "author": "N. K. Jemisin",
                    "source_url": "https://books.example/fifth-season",
                }
            ],
        )
        updated = con.execute(
            "SELECT id, source_id, source_url FROM candidates WHERE id=?",
            (cand["id"],),
        ).fetchone()
        assert updated["source_id"] == web_id
        assert updated["source_url"] == "https://books.example/fifth-season"

        # Verify pasted still outranks association when only pasted + association exist.
        _persist_scanned_candidate_items(
            con,
            pasted_source,
            [{"title": "Association Overlap", "author": "Ursula K. Le Guin", "source_url": ""}],
        )
        cand2 = con.execute(
            "SELECT id FROM candidates WHERE title='Association Overlap'"
        ).fetchone()
        upsert_candidate_source(con, int(cand2["id"]), int(assoc_id), "https://assoc.example/book")
        recompute_candidate_sources(con, (int(cand2["id"]),))
        winner = con.execute(
            "SELECT source_id FROM candidates WHERE id=?",
            (cand2["id"],),
        ).fetchone()
        assert winner["source_id"] == pasted_id


def test_repair_legacy_pasted_source_urls_clears_pasted_and_recomputes(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    initialize(seed_demo=False)

    with transaction() as con:
        pasted_id = con.execute(
            "INSERT INTO sources(name,url,kind,enabled,weight,lifecycle) VALUES(?,?,?,?,?,?)",
            ("Legacy Paste", "pasted://legacy1", "pasted", 1, 1.0, "one_time"),
        ).lastrowid
        web_id = con.execute(
            "INSERT INTO sources(name,url,kind,enabled,weight,lifecycle) VALUES(?,?,?,?,?,?)",
            ("Web Feed", "https://feed.example/books", "web", 1, 1.0, "permanent"),
        ).lastrowid
        c_only_pasted = con.execute(
            "INSERT INTO candidates(title,author,source_url,source_id,normalized_key) VALUES(?,?,?,?,?)",
            ("Only Pasted", "Philip K. Dick", "pasted://legacy1", pasted_id, "only pasted|philip k dick"),
        ).lastrowid
        c_shared = con.execute(
            "INSERT INTO candidates(title,author,source_url,source_id,normalized_key) VALUES(?,?,?,?,?)",
            ("Shared Book", "R. F. Kuang", "pasted://legacy1", pasted_id, "shared book|r f kuang"),
        ).lastrowid
        con.execute(
            "INSERT INTO candidate_sources(candidate_id,source_id,source_url) VALUES(?,?,?)",
            (c_shared, web_id, "https://feed.example/shared-book"),
        )

        repaired = _repair_legacy_pasted_source_urls(con)
        assert repaired == 2

        only_row = con.execute(
            "SELECT source_id, source_url FROM candidates WHERE id=?", (c_only_pasted,)
        ).fetchone()
        assert only_row["source_id"] == pasted_id
        assert only_row["source_url"] == ""
        only_cs = con.execute(
            "SELECT source_url FROM candidate_sources WHERE candidate_id=? AND source_id=?",
            (c_only_pasted, pasted_id),
        ).fetchone()
        assert only_cs["source_url"] == ""

        shared_row = con.execute(
            "SELECT source_id, source_url FROM candidates WHERE id=?", (c_shared,)
        ).fetchone()
        assert shared_row["source_id"] == web_id
        assert shared_row["source_url"] == "https://feed.example/shared-book"

        # Source table still keeps pasted://<uuid> for uniqueness.
        assert (
            con.execute("SELECT url FROM sources WHERE id=?", (pasted_id,)).fetchone()["url"]
            == "pasted://legacy1"
        )
        # Running repair a second time is a no-op.
        assert _repair_legacy_pasted_source_urls(con) == 0


def test_pasted_source_quality_audit_chains_score_for_discover(tmp_path, monkeypatch):
    import asyncio
    from afterword_engine import main as main_module

    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    initialize(seed_demo=False)
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,rating,source) VALUES(?,?,?,?)",
            ("The Obelisk Gate", "N. K. Jemisin", 5.0, "manual"),
        )

    with TestClient(app, headers=authenticated_headers()) as client:
        resp = client.post(
            "/api/sources/paste",
            json={
                "name": "Sci-Fi Picks",
                "text": "The Fifth Season by N. K. Jemisin\n",
            },
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()

    cand = row("SELECT id, status FROM candidates WHERE source_id=?", (data["id"],))
    assert cand is not None
    assert cand["status"] == "new"
    assert (
        row(
            "SELECT quality_status FROM candidate_quality WHERE candidate_id=?",
            (cand["id"],),
        )["quality_status"]
        == "pending"
    )

    async def fake_audit_candidates(**_kwargs):
        with transaction() as con:
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted', audit_version='candidate-quality-v2', audited_at=CURRENT_TIMESTAMP WHERE candidate_id=?",
                (cand["id"],),
            )
        return {
            "audited": 1,
            "accepted": 1,
            "quarantined": 0,
            "deduped": 0,
            "enriched": 0,
            "status_changed": 1,
        }

    monkeypatch.setattr(main_module, "audit_candidates", fake_audit_candidates)
    quality_result = asyncio.run(main_module.handle_job("candidate_quality"))
    assert quality_result["score_job_id"] is not None
    score_job = row("SELECT kind FROM jobs WHERE id=?", (quality_result["score_job_id"],))
    assert score_job is not None and score_job["kind"] == "score"

    score_result = asyncio.run(main_module.handle_job("score"))
    assert score_result["scored"] >= 1
    scored_cand = row("SELECT status, score FROM candidates WHERE id=?", (cand["id"],))
    assert scored_cand["status"] == "recommended"
    assert float(scored_cand["score"]) > 0


