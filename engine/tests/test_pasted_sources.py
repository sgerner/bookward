from fastapi.testclient import TestClient

from afterword_engine.config import settings
from afterword_engine.database import initialize, row, rows, transaction
from afterword_engine.ingestion import (
    parse_pasted_book_list,
    parse_pasted_book_list_detailed,
)
from afterword_engine.main import app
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


def test_parse_pasted_book_list_detailed_supports_extended_formats_and_skip_reasons():
    sample = "\n".join(
        [
            "Ursula K. Le Guin: The Left Hand of Darkness",
            "Kindred (Octavia E. Butler)",
            "- [Piranesi](https://example.com/piranesi) — Susanna Clarke",
            "- [Dune (Frank Herbert)](https://example.com/dune)",
            "Just a random header line",
            "Kindred (Octavia E. Butler)",
            "Some Book (2024)",
            "ISBN: 978-0-385-55036-9",
        ]
    )
    parsed = parse_pasted_book_list_detailed(sample, source_url="pasted://test")
    assert [(i["title"], i["author"]) for i in parsed["items"]] == [
        ("The Left Hand of Darkness", "Ursula K. Le Guin"),
        ("Kindred", "Octavia E. Butler"),
        ("Piranesi", "Susanna Clarke"),
        ("Dune", "Frank Herbert"),
    ]
    assert parsed["total_lines"] == 8
    assert parsed["skipped"] == 4
    assert [r["line"] for r in parsed["skip_reasons"]] == [5, 6, 7, 8]
    assert "Duplicate" in parsed["skip_reasons"][1]["reason"]


def test_parse_pasted_book_list_rejects_colon_subtitles_and_paren_series_markers():
    sample = "\n".join(
        [
            "Dune: Messiah",
            "2001: A Space Odyssey",
            "Book One: The Beginning",
            "Dune (Book 1)",
            "Dune (Book One)",
            "Foundation (Vol. 2)",
            "Dune (Dune #1)",
            "Dune: Messiah by Frank Herbert",
            "Frank Herbert: Dune",
            "Kindred (Octavia E. Butler, 1979)",
            "An Immense World (Ed Yong)",
        ]
    )
    parsed = parse_pasted_book_list_detailed(sample)
    assert [(i["title"], i["author"]) for i in parsed["items"]] == [
        ("Dune: Messiah", "Frank Herbert"),
        ("Dune", "Frank Herbert"),
        ("Kindred", "Octavia E. Butler"),
        ("An Immense World", "Ed Yong"),
    ]
    assert parsed["total_lines"] == 11
    assert parsed["skipped"] == 7
    assert [r["line"] for r in parsed["skip_reasons"]] == [1, 2, 3, 4, 5, 6, 7]


def test_parse_pasted_book_list_detailed_respects_max_items_and_skip_cap(monkeypatch):
    monkeypatch.setattr(settings, "source_max_items", 2)
    sample = "\n".join(
        [
            "Book One by Author One",
            "Book Two by Author Two",
            "Book Three by Author Three",
            "Book Four by Author Four",
        ]
    )
    parsed = parse_pasted_book_list_detailed(sample, max_skip_reasons=1)
    assert len(parsed["items"]) == 2
    assert parsed["skipped"] == 2
    assert len(parsed["skip_reasons"]) == 1
    assert parsed["truncated"] is True


def test_paste_source_preview_is_stateless_and_reports_diagnostics(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    initialize(seed_demo=False)
    with TestClient(app, headers=authenticated_headers()) as client:
        before_candidates = rows("SELECT id FROM candidates")
        resp = client.post(
            "/api/sources/paste/preview",
            json={
                "name": "Mixed List",
                "text": "James — Percival Everett\nunmatched line\nUrsula K. Le Guin: The Left Hand of Darkness\n",
            },
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["matched"] == 2
        assert data["total_lines"] == 3
        assert data["skipped"] == 1
        assert [(item["title"], item["author"]) for item in data["items"]] == [
            ("James", "Percival Everett"),
            ("The Left Hand of Darkness", "Ursula K. Le Guin"),
        ]
        assert data["skip_reasons"][0]["line"] == 2
        assert data["skip_reasons"][0]["text"] == "unmatched line"

        # Preview must not write any sources or candidates to the database.
        assert rows("SELECT id FROM sources WHERE kind='pasted'") == []
        assert rows("SELECT id FROM candidates") == before_candidates

        # Zero-match preview still returns 200 with diagnostics.
        zero_resp = client.post(
            "/api/sources/paste/preview",
            json={"text": "just some random text"},
        )
        assert zero_resp.status_code == 200
        zero_data = zero_resp.json()
        assert zero_data["matched"] == 0
        assert zero_data["skipped"] == 1
        assert len(zero_data["skip_reasons"]) == 1


def test_paste_source_endpoint_creates_pasted_source_and_candidates(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    initialize(seed_demo=False)
    with TestClient(app, headers=authenticated_headers()) as client:
        resp = client.post(
            "/api/sources/paste",
            json={
                "name": "NYT Notable Books 2026",
                "text": "1. James — Percival Everett\n2. Martyr! by Kaveh Akbar\n",
            },
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["imported"] == 2
        assert data["skipped"] == 0
        assert data["skip_reasons"] == []
        assert data["source"]["kind"] == "pasted"
        assert data["source"]["lifecycle"] == "one_time"
        assert data["source"]["name"] == "NYT Notable Books 2026"
        assert data["source"]["last_status"] == "ok:2"
        assert data["source"]["is_custom"] is False

        candidates = rows(
            "SELECT title, author FROM candidates WHERE source_id=? ORDER BY title",
            (data["id"],),
        )
        assert [(c["title"], c["author"]) for c in candidates] == [
            ("James", "Percival Everett"),
            ("Martyr!", "Kaveh Akbar"),
        ]

        mixed_resp = client.post(
            "/api/sources/paste",
            json={
                "name": "Mixed Paste",
                "text": "Piranesi (Susanna Clarke)\nnot a book line\n",
            },
        )
        assert mixed_resp.status_code == 200, mixed_resp.text
        mixed_data = mixed_resp.json()
        assert mixed_data["imported"] == 1
        assert mixed_data["skipped"] == 1
        assert mixed_data["skip_reasons"][0]["line"] == 2

        empty_resp = client.post(
            "/api/sources/paste",
            json={"name": "Empty", "text": "just some random words without a book"},
        )
        assert empty_resp.status_code == 400


def test_append_rename_and_filter_pasted_source(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    initialize(seed_demo=False)
    with TestClient(app, headers=authenticated_headers()) as client:
        create_resp = client.post(
            "/api/sources/paste",
            json={
                "name": "Spring Reading",
                "text": "James — Percival Everett\nMartyr! by Kaveh Akbar\n",
            },
        )
        assert create_resp.status_code == 200, create_resp.text
        created = create_resp.json()
        source_id = created["id"]
        original_url = created["source"]["url"]
        assert original_url.startswith("pasted://")

        # Clear initial score job to isolate subsequent job assertions.
        with transaction() as con:
            con.execute("DELETE FROM jobs")

        # Append: 2 new books, 1 duplicate already in list, 1 unmatched line.
        append_resp = client.post(
            f"/api/sources/{source_id}/append",
            json={
                "text": "\n".join(
                    [
                        "James — Percival Everett",
                        "Ursula K. Le Guin: The Left Hand of Darkness",
                        "Piranesi (Susanna Clarke)",
                        "bad line without author",
                    ]
                )
            },
        )
        assert append_resp.status_code == 200, append_resp.text
        appended = append_resp.json()
        assert appended["added"] == 2
        assert appended["duplicates"] == 1
        assert appended["total"] == 4
        assert appended["skipped"] == 1
        assert appended["skip_reasons"][0]["line"] == 4
        assert appended["job_id"] is not None
        assert appended["source"]["last_status"] == "ok:4"

        # All 4 books (original 2 + appended 2) must remain linked to this source.
        linked = rows(
            "SELECT c.title, c.author, c.source_url FROM candidates c "
            "JOIN candidate_sources cs ON cs.candidate_id=c.id "
            "WHERE cs.source_id=? ORDER BY c.title",
            (source_id,),
        )
        assert [(r["title"], r["author"]) for r in linked] == [
            ("James", "Percival Everett"),
            ("Martyr!", "Kaveh Akbar"),
            ("Piranesi", "Susanna Clarke"),
            ("The Left Hand of Darkness", "Ursula K. Le Guin"),
        ]
        # Appended candidates must not receive synthetic pasted:// URLs.
        appended_urls = {
            r["title"]: r["source_url"]
            for r in linked
            if r["title"] in {"Piranesi", "The Left Hand of Darkness"}
        }
        assert appended_urls == {"Piranesi": "", "The Left Hand of Darkness": ""}

        jobs = rows("SELECT kind FROM jobs")
        assert [j["kind"] for j in jobs] == ["candidate_quality"]

        # Rename pasted list without changing pasted:// URL.
        with transaction() as con:
            con.execute("DELETE FROM jobs")
        rename_resp = client.put(
            f"/api/sources/{source_id}",
            json={"name": "Spring & Summer Reading"},
        )
        assert rename_resp.status_code == 200, rename_resp.text
        renamed = rename_resp.json()
        assert renamed["name"] == "Spring & Summer Reading"
        assert renamed["url"] == original_url
        assert renamed["source"]["name"] == "Spring & Summer Reading"
        assert renamed["source"]["url"] == original_url
        assert renamed["job_id"] is None
        assert rows("SELECT kind FROM jobs") == []

        # Attempt to change pasted:// URL or lifecycle must be rejected.
        bad_url_resp = client.put(
            f"/api/sources/{source_id}",
            json={"url": "https://example.com/books"},
        )
        assert bad_url_resp.status_code == 400
        bad_lifecycle_resp = client.put(
            f"/api/sources/{source_id}",
            json={"lifecycle": "permanent"},
        )
        assert bad_lifecycle_resp.status_code == 400

        # Refresh endpoint must reject pasted sources.
        refresh_resp = client.post(f"/api/sources/{source_id}/refresh")
        assert refresh_resp.status_code == 400

        # Updating filters reconciles hidden candidates and enqueues score (never source:{id}).
        with transaction() as con:
            con.execute(
                "UPDATE candidates SET genres=? WHERE title='James'",
                ('["historical fiction"]',),
            )
            con.execute(
                "UPDATE candidates SET genres=? WHERE title='Piranesi'",
                ('["fantasy"]',),
            )
        filter_resp = client.put(
            f"/api/sources/{source_id}",
            json={"filters": {"include_genres": [], "exclude_genres": ["fantasy"]}},
        )
        assert filter_resp.status_code == 200, filter_resp.text
        filtered = filter_resp.json()
        assert filtered["filters"] == {"include_genres": [], "exclude_genres": ["fantasy"]}
        assert filtered["job_id"] is not None
        assert filtered["source"]["last_scanned_at"] is not None

        filter_jobs = [j["kind"] for j in rows("SELECT kind FROM jobs")]
        assert "score" in filter_jobs
        assert f"source:{source_id}" not in filter_jobs

        piranesi = row("SELECT status FROM candidates WHERE title='Piranesi'")
        assert piranesi is not None
        assert piranesi["status"] == "hidden"
