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
    parse_pasted_book_list_detailed,
)
from afterword_engine.main import _reconcile_post_audit_sources, app
from auth_helpers import authenticated_headers


def test_pasted_review_list_uses_headings_instead_of_cover_captions():
    sample = """
    Image
    The cover of “First Light,” by Ana Lane
    First Light
    by Ana Lane

    A novel about a family divided by the choices they made decades ago. The story follows three siblings as they return to the house where they grew up and discover what their parents left behind. Read our review.
    The book cover of “North: A Journey” by Sam Lake.
    North
    by Sam Lake
    The Cover of Darkness by Jo West
    """
    result = parse_pasted_book_list_detailed(sample)
    assert [(item["title"], item["author"]) for item in result["items"]] == [
        ("First Light", "Ana Lane"),
        ("North", "Sam Lake"),
        ("The Cover of Darkness", "Jo West"),
    ]
    assert result["skipped"] == 4


def test_pasted_list_skips_quoted_comparisons_without_losing_real_titles():
    sample = """
    First Light
    by Ana Lane
    For fans of “North,” by Sam Lake, and “South,” by Jo West
    FOR FANS OF "East", by Lee Hill
    For Fans of Fiction by Pat Page
    Nightfall: A Novel for Fans of Ozark by Chris Reed
    """
    result = parse_pasted_book_list_detailed(sample)
    assert [(item["title"], item["author"]) for item in result["items"]] == [
        ("First Light", "Ana Lane"),
        ("For Fans of Fiction", "Pat Page"),
        ("Nightfall: A Novel for Fans of Ozark", "Chris Reed"),
    ]
    assert result["skipped"] == 2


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


def test_parse_pasted_book_list_skips_role_word_by_clauses():
    sample = "\n".join(
        [
            "The Odyssey by Homer, translated by Emily Wilson",
            "Collected Stories by Jane Doe, edited by Bob Roe",
            "Stand By Me by Stephen King",
        ]
    )
    items = parse_pasted_book_list(sample, source_url="")
    assert [(i["title"], i["author"]) for i in items] == [
        ("The Odyssey", "Homer"),
        ("Collected Stories", "Jane Doe"),
        ("Stand By Me", "Stephen King"),
    ]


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


def test_parse_pasted_book_list_handles_titles_containing_by_and_blurbs():
    sample = "\n".join(
        [
            "Stand by Me by Stephen King",
            "Stand by Me, by Stephen King",
            "St. Lucy's Home for Girls Raised by Wolves by Karen Russell",
            "Stand by Me by Stephen King. A coming-of-age novella inspired by childhood.",
            "Stand by Me (1982) by Stephen King",
            "A Book by Someone (Published by Penguin)",
            "The Hobbit by J. R. R. Tolkien. Later adapted, by Peter Jackson, into films.",
        ]
    )
    items = parse_pasted_book_list(sample, source_url="")
    assert [(i["title"], i["author"]) for i in items] == [
        ("Stand by Me", "Stephen King"),
        ("St. Lucy's Home for Girls Raised by Wolves", "Karen Russell"),
        ("Stand by Me (1982)", "Stephen King"),
        ("A Book", "Someone"),
        ("The Hobbit", "J. R. R. Tolkien"),
    ]
    assert items[3]["description"] == "(Published by Penguin)"
    assert items[4]["description"] == "Later adapted, by Peter Jackson, into films."

    # Verify the blurb-bearing Stand by Me line preserves its blurb when not deduplicated.
    blurb_items = parse_pasted_book_list(
        "Stand by Me by Stephen King. A coming-of-age novella inspired by childhood.",
        source_url="",
    )
    assert [(i["title"], i["author"], i["description"]) for i in blurb_items] == [
        ("Stand by Me", "Stephen King", "A coming-of-age novella inspired by childhood.")
    ]


def test_parse_pasted_book_list_html_inline_tags_blocks_and_angle_brackets():
    html_sample = """
    <style>.book { color: navy; }</style>
    <script>console.log("Not a Book by Fake Author");</script>
    <ul>
      <li><a href="https://example.com/ministry">The Ministry of Time</a> by <em>Kaliane Bradley</em></li>
      <li><strong>James</strong> — <span class="author">Percival Everett</span></li>
    </ul>
    <p><a href="https://example.com/intermezzo">Intermezzo</a><br>By <em>Sally Rooney</em></p>
    <div><a href="https://example.com/piranesi">
      Piranesi
    </a> (Susanna Clarke)</div>
    """
    items = parse_pasted_book_list(html_sample, source_url="")
    assert [(i["title"], i["author"]) for i in items] == [
        ("The Ministry of Time", "Kaliane Bradley"),
        ("James", "Percival Everett"),
        ("Intermezzo", "Sally Rooney"),
        ("Piranesi", "Susanna Clarke"),
    ]

    plain_angles = "\n".join(
        [
            "A < B > C by Jane Doe",
            "1 < 2 and 3 > 2 — John Smith",
        ]
    )
    angle_items = parse_pasted_book_list(plain_angles, source_url="")
    assert [(i["title"], i["author"]) for i in angle_items] == [
        ("A < B > C", "Jane Doe"),
        ("1 < 2 and 3 > 2", "John Smith"),
    ]


def test_parse_pasted_book_list_two_line_blurbs_roles_and_isbns():
    sample = "\n".join(
        [
            "Intermezzo",
            "By Sally Rooney. A poignant novel about two brothers.",
            "The Odyssey",
            "By Homer, translated by Emily Wilson. A brisk new translation.",
            "James (ISBN: 978-0-385-55036-9)",
            "By Percival Everett",
            "Martyr!",
            "By Kaveh Akbar — ISBN-13: 978-0-593-53761-9",
            "The Ministry of Time",
            "By Kaliane Bradley (Avid Reader Press)",
        ]
    )
    items = parse_pasted_book_list(sample, source_url="")
    assert [(i["title"], i["author"], i["description"], i.get("isbn", "")) for i in items] == [
        ("Intermezzo", "Sally Rooney", "A poignant novel about two brothers.", ""),
        ("The Odyssey", "Homer", "A brisk new translation.", ""),
        ("James", "Percival Everett", "", "978-0-385-55036-9"),
        ("Martyr!", "Kaveh Akbar", "", "978-0-593-53761-9"),
        ("The Ministry of Time", "Kaliane Bradley", "(Avid Reader Press)", ""),
    ]


def test_parse_pasted_book_list_sep_multi_dash_blurbs_and_roles():
    sample = "\n".join(
        [
            "Catch-22 - A Novel - Joseph Heller",
            "Sapiens - A Brief History of Humankind - Yuval Noah Harari",
            "The Hobbit - J. R. R. Tolkien (Houghton Mifflin - 1937)",
            "James - Percival Everett. A bold reimagining - witty and sharp.",
            "The Odyssey — Homer, translated by Emily Wilson",
            "Piranesi | Susanna Clarke. A labyrinthine fantasy.",
        ]
    )
    items = parse_pasted_book_list(sample, source_url="")
    assert [(i["title"], i["author"], i["description"]) for i in items] == [
        ("Catch-22 - A Novel", "Joseph Heller", ""),
        ("Sapiens - A Brief History of Humankind", "Yuval Noah Harari", ""),
        ("The Hobbit", "J. R. R. Tolkien", "(Houghton Mifflin - 1937)"),
        ("James", "Percival Everett", "A bold reimagining - witty and sharp."),
        ("The Odyssey", "Homer", ""),
        ("Piranesi", "Susanna Clarke", "A labyrinthine fantasy."),
    ]


def test_parse_pasted_book_list_strips_inline_isbns_and_preserves_years():
    sample = "\n".join(
        [
            "James — Percival Everett (ISBN: 978-0-385-55036-9)",
            "Kindred (Octavia E. Butler) — ISBN 978-0-8070-8369-7",
            "Dune by Frank Herbert [ISBN-10: 0-441-17271-7]",
            "Ursula K. Le Guin: The Left Hand of Darkness, ISBN 978-0-441-47812-5",
            "Stand by Me (1982) by Stephen King",
            "ISBN: 978-0-385-55036-9",
            "9780385550369",
            "Some Book (2024)",
        ]
    )
    parsed = parse_pasted_book_list_detailed(sample, source_url="")
    assert [(i["title"], i["author"], i.get("isbn", "")) for i in parsed["items"]] == [
        ("James", "Percival Everett", "978-0-385-55036-9"),
        ("Kindred", "Octavia E. Butler", "978-0-8070-8369-7"),
        ("Dune", "Frank Herbert", "0-441-17271-7"),
        ("The Left Hand of Darkness", "Ursula K. Le Guin", "978-0-441-47812-5"),
        ("Stand by Me (1982)", "Stephen King", ""),
    ]
    assert parsed["skipped"] == 3
    assert [r["line"] for r in parsed["skip_reasons"]] == [6, 7, 8]


def test_strip_pasted_isbn_linear_time_on_adversarial_inputs():
    from afterword_engine.ingestion import _strip_pasted_isbn

    # Adversarial inputs that previously caused quadratic regex backtracking.
    isbn_tabs = "ISBN" + "\t" * 5000 + "!"
    assert _strip_pasted_isbn(isbn_tabs) == (isbn_tabs, "")

    open_paren_tabs = "Book (" + "\t" * 5000 + "ISBN: 978-0-385-55036-9"
    cleaned_paren, isbn_paren = _strip_pasted_isbn(open_paren_tabs)
    assert isbn_paren == "978-0-385-55036-9"
    assert cleaned_paren == "Book ("

    open_bracket_tabs = "Book [" + "\t" * 5000 + "ISBN: 978-0-385-55036-9"
    cleaned_bracket, isbn_bracket = _strip_pasted_isbn(open_bracket_tabs)
    assert isbn_bracket == "978-0-385-55036-9"
    assert cleaned_bracket == "Book ["

    many_commas = "Book " + "," * 5000 + " ISBN: 978-0-385-55036-9"
    cleaned_commas, isbn_commas = _strip_pasted_isbn(many_commas)
    assert isbn_commas == "978-0-385-55036-9"
    assert cleaned_commas == "Book"

    # Also verify punctuation before closers is still stripped cleanly.
    cleaned_closer, isbn_closer = _strip_pasted_isbn(
        "Dune by Frank Herbert (Ace Books, ISBN-13: 978-0-441-17271-9)"
    )
    assert isbn_closer == "978-0-441-17271-9"
    assert cleaned_closer == "Dune by Frank Herbert (Ace Books)"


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
        assert data["skipped"] == 0
        assert data["skip_reasons"] == []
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

        long_unmatched = "Unmatched heading " + ("x" * 200)
        many_skips_text = "\n".join(
            ["Stand by Me by Stephen King"]
            + [f"{long_unmatched} {idx}" for idx in range(25)]
        )
        capped_resp = client.post(
            "/api/sources/paste",
            json={"name": "Many Skips", "text": many_skips_text},
        )
        assert capped_resp.status_code == 200, capped_resp.text
        capped_data = capped_resp.json()
        assert capped_data["imported"] == 1
        assert capped_data["skipped"] == 25
        assert len(capped_data["skip_reasons"]) == 20
        assert all(len(entry["text"]) <= 140 for entry in capped_data["skip_reasons"])
        assert capped_data["skip_reasons"][0]["line"] == 2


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
