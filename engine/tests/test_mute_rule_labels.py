import json

import pytest
from fastapi.testclient import TestClient

from afterword_engine import database, digest, main as main_module
from afterword_engine.database import (
    MAX_MUTE_RULE_LABEL_TEXT_LENGTH,
    MUTED_AUTHORS_SETTING_KEY,
    MUTED_GENRES_SETTING_KEY,
    MUTED_SERIES_SETTING_KEY,
    connect,
    follow_author,
    followed_authors_list,
    initialize,
    matched_personal_rule_labels,
    mute_author,
    mute_genre,
    mute_series,
    muted_author_keys,
    muted_authors_list,
    muted_genre_keys,
    muted_genres_list,
    muted_series_list,
    normalize_mute_rule_label_text,
    normalize_mute_rule_mode,
    parse_muted_authors,
    parse_muted_genres,
    parse_muted_series,
    private_setting,
)
from afterword_engine.identity import is_series_key_muted
from afterword_engine.main import (
    _eligible_recommendation_rows,
    _library_search_candidate_sets,
    _recommendation_rows,
    app,
    recommendation_list,
)
from auth_helpers import authenticated_headers


def _insert_candidate(
    con,
    *,
    title: str,
    author: str,
    genres: list[str] | None = None,
    status: str = "recommended",
    score: float = 85.0,
    source_id: int = 10,
    normalized_key: str | None = None,
    quality_status: str = "accepted",
) -> int:
    key = normalized_key or f"{title.lower()}::{author.lower()}::{status}"
    cur = con.execute(
        """
        INSERT INTO candidates (
            title, author, description, cover_url, source_url, source_id,
            genres, score, explanation, status, normalized_key
        ) VALUES (?, ?, ?, '', '', ?, ?, ?, '["Strong match"]', ?, ?)
        """,
        (
            title,
            author,
            f"Synopsis for {title}",
            source_id,
            json.dumps(genres if genres is not None else ["Science Fiction"]),
            score,
            status,
            key,
        ),
    )
    candidate_id = int(cur.lastrowid)
    con.execute(
        """
        INSERT OR REPLACE INTO candidate_quality (
            candidate_id, quality_status, metadata_confidence, flags_json
        ) VALUES (?, ?, 0.9, '[]')
        """,
        (candidate_id, quality_status),
    )
    con.execute(
        "INSERT OR IGNORE INTO candidate_sources (candidate_id, source_id) VALUES (?, ?)",
        (candidate_id, source_id),
    )
    return candidate_id


def _insert_read(con, *, title: str, author: str, rating: int = 4) -> int:
    cur = con.execute(
        """
        INSERT INTO reads (title, author, rating, read_at, source)
        VALUES (?, ?, ?, '2026-01-15', 'manual')
        """,
        (title, author, rating),
    )
    return int(cur.lastrowid)


@pytest.fixture()
def isolated_db(tmp_path, monkeypatch):
    db_path = tmp_path / "afterword.db"
    monkeypatch.setenv("AFTERWORD_DB", str(db_path))
    monkeypatch.setattr(database.settings, "db", str(db_path))
    initialize(seed_demo=False)
    with database.transaction() as con:
        con.execute(
            "INSERT OR REPLACE INTO sources (id, name, url, kind, enabled, is_default) "
            "VALUES (10, 'Test Source', 'https://example.com/books', 'web', 1, 0)"
        )
    return db_path


def test_legacy_payloads_default_to_hide_and_label_text_is_trimmed_and_capped():
    assert normalize_mute_rule_mode(None) == "hide"
    assert normalize_mute_rule_mode("unknown") == "hide"
    assert normalize_mute_rule_mode("LABEL") == "label"

    long_text = "  " + ("A" * 120) + "  "
    trimmed = normalize_mute_rule_label_text(long_text)
    assert len(trimmed) == MAX_MUTE_RULE_LABEL_TEXT_LENGTH
    assert trimmed == "A" * 80
    assert normalize_mute_rule_label_text("   \t\n  ") == ""

    # Legacy payloads without mode/label_text deserialize cleanly without extra keys
    assert parse_muted_authors(
        json.dumps([{"key": "tamsyn muir", "name": "Tamsyn Muir"}])
    ) == [{"key": "tamsyn muir", "name": "Tamsyn Muir"}]
    assert parse_muted_series(
        json.dumps([{"key": "red rising", "name": "Red Rising", "author_keys": ["pierce brown"]}])
    ) == [{"key": "red rising", "name": "Red Rising", "author_keys": ["pierce brown"]}]
    assert parse_muted_genres(
        json.dumps([{"key": "horror", "name": "Horror"}])
    ) == [{"key": "horror", "name": "Horror"}]

    # Label mode preserves mode and optional trimmed/capped label_text
    parsed_authors = parse_muted_authors(
        json.dumps(
            [
                {
                    "key": "tamsyn muir",
                    "name": "Tamsyn Muir",
                    "mode": "label",
                    "label_text": "  Wait for paperback  ",
                },
                {
                    "key": "nk jemisin",
                    "name": "N. K. Jemisin",
                    "mode": "label",
                    "label_text": "   ",
                },
            ]
        )
    )
    assert parsed_authors == [
        {
            "key": "tamsyn muir",
            "name": "Tamsyn Muir",
            "mode": "label",
            "label_text": "Wait for paperback",
        },
        {
            "key": "nk jemisin",
            "name": "N. K. Jemisin",
            "mode": "label",
        },
    ]


def test_label_mode_author_does_not_unfollow_and_supports_mode_updates(isolated_db):
    follow_author("Tamsyn Muir")
    assert [a["key"] for a in followed_authors_list()] == ["tamsyn muir"]

    # Adding in label mode keeps followed author intact and excludes from hide-only keys
    entry, updated, added = mute_author(
        "Tamsyn Muir", mode="label", label_text="  Library hold  "
    )
    assert added is True
    assert entry == {
        "key": "tamsyn muir",
        "name": "Tamsyn Muir",
        "mode": "label",
        "label_text": "Library hold",
    }
    assert muted_author_keys() == set()
    assert [a["key"] for a in followed_authors_list()] == ["tamsyn muir"]

    # Updating label_text in place preserves label mode
    entry2, updated2, changed2 = mute_author("Tamsyn Muir", label_text="Borrow from library")
    assert changed2 is True
    assert len(updated2) == 1
    assert entry2["mode"] == "label"
    assert entry2["label_text"] == "Borrow from library"

    # Identical update is a no-op
    _, _, changed_noop = mute_author("Tamsyn Muir", mode="label", label_text="Borrow from library")
    assert changed_noop is False

    # Switching to hide mode removes from followed authors, adds to hide-only keys,
    # and preserves label_text in case the reader toggles back to label mode.
    entry3, _, changed3 = mute_author("Tamsyn Muir", mode="hide")
    assert changed3 is True
    assert entry3 == {
        "key": "tamsyn muir",
        "name": "Tamsyn Muir",
        "label_text": "Borrow from library",
    }
    assert muted_author_keys() == {"tamsyn muir"}
    assert followed_authors_list() == []
    assert json.loads(private_setting(MUTED_AUTHORS_SETTING_KEY) or "[]") == [entry3]


def test_discover_shortlist_and_combined_hide_plus_label_rules(isolated_db):
    # Author label rule with custom text
    mute_author("Tamsyn Muir", mode="label", label_text="Wait for paperback")
    # Series label rule with empty label_text -> falls back to series name
    mute_series("The Locked Tomb", author="Tamsyn Muir", mode="label")
    # Genre label rule with custom text
    mute_genre("Horror", mode="label", label_text="Daytime read only")
    # Genre hide rule
    mute_genre("True Crime", mode="hide")

    with database.transaction() as con:
        labeled_discover_id = _insert_candidate(
            con,
            title="Harrow the Ninth (The Locked Tomb, #2)",
            author="Tamsyn Muir",
            genres=["Horror", "Science Fiction"],
            status="recommended",
        )
        both_hide_and_label_discover_id = _insert_candidate(
            con,
            title="True Crime Necromancy",
            author="Tamsyn Muir",
            genres=["True Crime", "Horror"],
            status="recommended",
        )
        both_hide_and_label_shortlist_id = _insert_candidate(
            con,
            title="Nona the Ninth (The Locked Tomb, #3)",
            author="Tamsyn Muir",
            genres=["True Crime", "Horror"],
            status="saved",
        )
        plain_discover_id = _insert_candidate(
            con,
            title="The Left Hand of Darkness",
            author="Ursula K. Le Guin",
            genres=["Science Fiction"],
            status="recommended",
        )

    # Discover: labeled book is visible with all three personal labels;
    # book matching BOTH hide and label rules is hidden from Discover.
    with connect() as con:
        discover_rows = _recommendation_rows(con, statuses=("recommended", "new"), limit=None)
        shortlist_rows = _recommendation_rows(
            con, statuses=("saved", "imported"), include_imported=True, limit=None
        )

    discover_by_id = {row["id"]: row for row in discover_rows}
    assert labeled_discover_id in discover_by_id
    assert plain_discover_id in discover_by_id
    assert both_hide_and_label_discover_id not in discover_by_id

    assert discover_by_id[labeled_discover_id]["matched_personal_labels"] == [
        {
            "kind": "author",
            "key": "tamsyn muir",
            "name": "Tamsyn Muir",
            "label": "Wait for paperback",
        },
        {
            "kind": "series",
            "key": "the locked tomb",
            "name": "The Locked Tomb",
            "label": "The Locked Tomb",
        },
        {
            "kind": "genre",
            "key": "horror",
            "name": "Horror",
            "label": "Daytime read only",
        },
    ]
    assert discover_by_id[plain_discover_id]["matched_personal_labels"] == []

    # Shortlist: book matching BOTH hide and label rules remains visible with its label badges
    shortlist_by_id = {row["id"]: row for row in shortlist_rows}
    assert both_hide_and_label_shortlist_id in shortlist_by_id
    assert shortlist_by_id[both_hide_and_label_shortlist_id]["matched_personal_labels"] == [
        {
            "kind": "author",
            "key": "tamsyn muir",
            "name": "Tamsyn Muir",
            "label": "Wait for paperback",
        },
        {
            "kind": "series",
            "key": "the locked tomb",
            "name": "The Locked Tomb",
            "label": "The Locked Tomb",
        },
        {
            "kind": "genre",
            "key": "horror",
            "name": "Horror",
            "label": "Daytime read only",
        },
    ]


def test_weekly_digest_keeps_label_mode_books_with_labels_and_hides_hide_mode(isolated_db):
    mute_author("Tamsyn Muir", mode="label", label_text="Read in October")
    mute_genre("True Crime", mode="hide")

    with database.transaction() as con:
        labeled_id = _insert_candidate(
            con,
            title="Gideon the Ninth",
            author="Tamsyn Muir",
            genres=["Science Fiction"],
            score=96.0,
            status="recommended",
        )
        hidden_plus_labeled_id = _insert_candidate(
            con,
            title="Hidden Crime Tale",
            author="Tamsyn Muir",
            genres=["True Crime"],
            score=99.0,
            status="recommended",
        )

    preview = digest.digest_preview({"minimum_score": 50, "maximum_books": 10})
    items = preview["items"]
    pick_by_id = {item["id"]: item for item in items}
    assert labeled_id in pick_by_id
    assert hidden_plus_labeled_id not in pick_by_id
    assert pick_by_id[labeled_id]["matched_personal_labels"] == [
        {
            "kind": "author",
            "key": "tamsyn muir",
            "name": "Tamsyn Muir",
            "label": "Read in October",
        }
    ]


def test_started_series_route_keeps_label_mode_series_and_hides_hide_mode(isolated_db):
    rules = [
        {
            "key": "red rising",
            "name": "Red Rising",
            "author_keys": ["pierce brown"],
            "mode": "label",
            "label_text": "Audio only",
        },
        {
            "key": "wheel of time",
            "name": "Wheel of Time",
            "author_keys": ["robert jordan"],
            "mode": "hide",
        },
    ]
    assert is_series_key_muted("red rising", "Pierce Brown", rules) is False
    assert (
        is_series_key_muted("red rising", "Pierce Brown", rules, include_label_mode=True)
        is True
    )
    assert is_series_key_muted("wheel of time", "Robert Jordan", rules) is True

    with database.transaction() as con:
        _insert_read(con, title="Red Rising (Red Rising, #1)", author="Pierce Brown")
        _insert_read(con, title="The Eye of the World (Wheel of Time, #1)", author="Robert Jordan")

    mute_series("Red Rising", author="Pierce Brown", mode="label", label_text="Audio only")
    mute_series("Wheel of Time", author="Robert Jordan", mode="hide")

    with TestClient(app) as client:
        headers = authenticated_headers()
        res = client.get("/api/reading-history/started-series", headers=headers)
        assert res.status_code == 200
        keys = {item["series_key"] for item in res.json()}
        assert "red rising" in keys
        assert "wheel of time" not in keys


def test_http_endpoints_create_and_update_label_mode_rules(isolated_db):
    with TestClient(app) as client:
        headers = authenticated_headers()

        # Create author label rule
        res = client.post(
            "/api/settings/muted-authors",
            json={"author": "Tamsyn Muir", "mode": "label", "label_text": "  Buddy read  "},
            headers=headers,
        )
        assert res.status_code == 200
        body = res.json()
        assert body["muted"] == {
            "key": "tamsyn muir",
            "name": "Tamsyn Muir",
            "mode": "label",
            "label_text": "Buddy read",
        }

        # Update author rule back to hide (preserves label_text for toggling back)
        res = client.post(
            "/api/settings/muted-authors",
            json={"author": "Tamsyn Muir", "mode": "hide"},
            headers=headers,
        )
        assert res.status_code == 200
        assert res.json()["muted"] == {
            "key": "tamsyn muir",
            "name": "Tamsyn Muir",
            "label_text": "Buddy read",
        }

        # Create series label rule with >80 char label_text
        long_badge = "X" * 100
        res = client.post(
            "/api/settings/muted-series",
            json={
                "series": "The Expanse",
                "author": "James S. A. Corey",
                "mode": "label",
                "label_text": long_badge,
            },
            headers=headers,
        )
        assert res.status_code == 200
        series_entry = res.json()["muted"]
        assert series_entry["mode"] == "label"
        assert series_entry["label_text"] == "X" * 80

        # Create genre label rule
        res = client.post(
            "/api/settings/muted-genres",
            json={"genre": "Horror", "mode": "label", "label_text": "Daytime only"},
            headers=headers,
        )
        assert res.status_code == 200
        assert res.json()["muted"] == {
            "key": "horror",
            "name": "Horror",
            "mode": "label",
            "label_text": "Daytime only",
        }
        assert muted_genre_keys() == set()
        assert muted_genres_list() == [
            {
                "key": "horror",
                "name": "Horror",
                "mode": "label",
                "label_text": "Daytime only",
            }
        ]
        assert muted_series_list()[0]["mode"] == "label"
        assert muted_authors_list() == [
            {"key": "tamsyn muir", "name": "Tamsyn Muir", "label_text": "Buddy read"}
        ]
        assert json.loads(private_setting(MUTED_GENRES_SETTING_KEY) or "[]")[0]["mode"] == "label"
        assert json.loads(private_setting(MUTED_SERIES_SETTING_KEY) or "[]")[0]["mode"] == "label"

        # Direct helper check
        labels = matched_personal_rule_labels(
            {"author": "Unknown", "series_name": "The Expanse", "genres": ["Horror"]},
            muted_authors=muted_authors_list(),
            muted_series=muted_series_list(),
            muted_genres=muted_genres_list(),
        )
        assert [entry["kind"] for entry in labels] == ["series", "genre"]
        assert labels[1]["label"] == "Daytime only"


def test_digest_formatters_include_matched_personal_labels():
    config = {"app_url": "https://bookward.example", "webhook_format": "json"}
    structured_labels = [
        {
            "kind": "author",
            "key": "tamsyn muir",
            "name": "Tamsyn Muir",
            "label": "Wait for paperback",
        },
        {
            "kind": "series",
            "key": "the locked tomb",
            "name": "The Locked Tomb",
            "label": "Audio only",
        },
        {
            "kind": "genre",
            "key": "horror",
            "name": "Horror",
            "label": "wait for paperback",
        },
    ]
    items = [
        {
            "id": 201,
            "title": "Gideon the Ninth",
            "author": "Tamsyn Muir",
            "score": 96.4,
            "explanation": ["Matches your taste"],
            "source_name": "Test Source",
            "release_date": "2026-06-01",
            "genres": ["Horror"],
            "matched_content_warnings": ["Grief"],
            "matched_personal_labels": structured_labels,
        },
        {
            "id": 202,
            "title": "Quiet Harbor",
            "author": "Author B",
            "score": 88.0,
            "explanation": ["Matches your taste"],
            "source_name": "Test Source",
            "release_date": "2026-06-15",
            "genres": ["Fiction"],
            "matched_content_warnings": [],
            "matched_personal_labels": [],
        },
    ]

    text = digest._lines(items, config, "2026-W24")
    book_lines = [line for line in text.splitlines() if line.startswith("• ")]
    assert len(book_lines) == 2
    assert "[Labels: Wait for paperback, Audio only]" in book_lines[0]
    assert "[Content warnings: Grief]" in book_lines[0]
    assert "[Labels:" not in book_lines[1]

    html = digest._email_html(items, config, "2026-W24")
    assert "Labels: Wait for paperback, Audio only" in html
    assert html.count("Labels: ") == 1

    discord_payload = digest._discord_payload(items, config, "2026-W24")
    assert discord_payload["allowed_mentions"] == {"parse": []}
    assert "[Labels: Wait for paperback, Audio only]" in discord_payload["content"]
    assert len(discord_payload["content"]) <= 1990

    # Long personal label lists stay bounded by the 1,990-character Discord guard.
    long_items = [
        {
            **items[0],
            "matched_personal_labels": [
                {
                    "kind": "genre",
                    "key": f"genre-{idx:03d}",
                    "name": f"Genre {idx:03d}",
                    "label": f"personal-label-{idx:03d}",
                }
                for idx in range(200)
            ],
        }
    ]
    long_discord = digest._discord_payload(long_items, config, "2026-W24")
    assert len(long_discord["content"]) == 1990
    assert long_discord["allowed_mentions"] == {"parse": []}

    json_webhook = digest._webhook_payload(items, config, "2026-W24")
    assert json_webhook["format"] == "json"
    webhook_books = json_webhook["body"]["books"]
    assert webhook_books[0]["matched_personal_labels"] == structured_labels
    assert webhook_books[1]["matched_personal_labels"] == []

    text_webhook = digest._webhook_payload(
        items,
        {**config, "webhook_format": "text"},
        "2026-W24",
    )
    assert text_webhook["format"] == "text"
    text_webhook_lines = [
        line for line in text_webhook["body"].splitlines() if line.startswith("• ")
    ]
    assert "[Labels: Wait for paperback, Audio only]" in text_webhook_lines[0]
    assert "[Labels:" not in text_webhook_lines[1]


def test_weekly_digest_preview_and_formatters_emit_personal_labels_end_to_end(isolated_db):
    mute_author("Tamsyn Muir", mode="label", label_text="Wait for paperback")
    mute_genre("Horror", mode="label", label_text="Daytime read only")

    with database.transaction() as con:
        labeled_id = _insert_candidate(
            con,
            title="Gideon the Ninth",
            author="Tamsyn Muir",
            genres=["Horror"],
            score=96.0,
            status="recommended",
        )
        plain_id = _insert_candidate(
            con,
            title="Quiet Harbor",
            author="Jane Plain",
            genres=["Fiction"],
            score=89.0,
            status="recommended",
        )

    preview = digest.digest_preview({"minimum_score": 50, "maximum_books": 10})
    items = preview["items"]
    by_id = {item["id"]: item for item in items}
    assert labeled_id in by_id
    assert plain_id in by_id

    config = {"app_url": "https://bookward.example", "webhook_format": "json"}
    expected_labels = by_id[labeled_id]["matched_personal_labels"]
    assert expected_labels == [
        {
            "kind": "author",
            "key": "tamsyn muir",
            "name": "Tamsyn Muir",
            "label": "Wait for paperback",
        },
        {
            "kind": "genre",
            "key": "horror",
            "name": "Horror",
            "label": "Daytime read only",
        },
    ]

    plain_text = digest._lines(items, config, "2026-W24")
    assert "[Labels: Wait for paperback, Daytime read only]" in plain_text

    html = digest._email_html(items, config, "2026-W24")
    assert "Labels: Wait for paperback, Daytime read only" in html
    assert html.count("Labels: ") == 1

    discord_payload = digest._discord_payload(items, config, "2026-W24")
    assert "[Labels: Wait for paperback, Daytime read only]" in discord_payload["content"]

    text_webhook = digest._webhook_payload(
        items,
        {**config, "webhook_format": "text"},
        "2026-W24",
    )
    assert "[Labels: Wait for paperback, Daytime read only]" in text_webhook["body"]

    json_webhook = digest._webhook_payload(items, config, "2026-W24")
    webhook_by_id = {book["id"]: book for book in json_webhook["body"]["books"]}
    assert webhook_by_id[labeled_id]["matched_personal_labels"] == expected_labels
    assert webhook_by_id[plain_id]["matched_personal_labels"] == []


def test_shortlist_slice_recommendation_list_and_overview_return_personal_labels_for_hidden_metadata(
    isolated_db,
):
    mute_author("Max Gladstone", mode="label", label_text="Co-author pick")
    mute_series("The Locked Tomb", author="Amal El-Mohtar", mode="label", label_text="Series badge")
    mute_genre("Epistolary", mode="label", label_text="Beyond 8th genre")

    nine_genres = [
        "Science Fiction",
        "Fantasy",
        "Romance",
        "Adventure",
        "Mystery",
        "Thriller",
        "Drama",
        "Historical Fiction",
        "Epistolary",
    ]
    with database.transaction() as con:
        saved_id = _insert_candidate(
            con,
            title="This Is How You Lose the Time War (The Locked Tomb, #4)",
            author="Amal El-Mohtar, Max Gladstone",
            genres=nine_genres,
            status="saved",
        )

    expected_labels = [
        {
            "kind": "author",
            "key": "max gladstone",
            "name": "Max Gladstone",
            "label": "Co-author pick",
        },
        {
            "kind": "series",
            "key": "the locked tomb",
            "name": "The Locked Tomb",
            "label": "Series badge",
        },
        {
            "kind": "genre",
            "key": "epistolary",
            "name": "Epistolary",
            "label": "Beyond 8th genre",
        },
    ]

    assert (
        matched_personal_rule_labels(
            {
                "title": "This Is How You Lose the Time War (The Locked Tomb, #4)",
                "author": "Amal El-Mohtar",
                "additional_authors": "Max Gladstone",
                "genres": nine_genres,
            },
            muted_authors=muted_authors_list(),
            muted_series=muted_series_list(),
            muted_genres=muted_genres_list(),
        )
        == expected_labels
    )

    with connect() as con:
        items = recommendation_list(
            con,
            status="saved",
            include_imported=True,
            include_content_warnings=False,
        )
    by_id = {item["id"]: item for item in items}
    assert saved_id in by_id
    assert len(by_id[saved_id]["genres"]) == 8
    assert "Epistolary" not in by_id[saved_id]["genres"]
    assert by_id[saved_id]["matched_personal_labels"] == expected_labels

    with TestClient(app) as client:
        headers = authenticated_headers()
        res = client.get("/api/overview?view=saved&slice_only=true", headers=headers)
        assert res.status_code == 200
        overview_items = {item["id"]: item for item in res.json()["recommendations"]}
        assert saved_id in overview_items
        assert len(overview_items[saved_id]["genres"]) == 8
        assert overview_items[saved_id]["matched_personal_labels"] == expected_labels


def test_visibility_id_queries_skip_mute_rules_when_personal_labels_disabled(
    isolated_db, monkeypatch
):
    mute_author("Tamsyn Muir", mode="label", label_text="Wait for paperback")
    mute_series("The Locked Tomb", author="Tamsyn Muir", mode="label", label_text="Series badge")
    mute_genre("Horror", mode="label", label_text="Daytime only")

    with database.transaction() as con:
        saved_id = _insert_candidate(
            con,
            title="Nona the Ninth (The Locked Tomb, #3)",
            author="Tamsyn Muir",
            genres=["Horror"],
            status="saved",
        )

    calls = {"authors": 0, "series": 0, "genres": 0}
    orig_authors = main_module.muted_authors_list
    orig_series = main_module.muted_series_list
    orig_genres = main_module.muted_genres_list

    def tracked_authors(*args, **kwargs):
        calls["authors"] += 1
        return orig_authors(*args, **kwargs)

    def tracked_series(*args, **kwargs):
        calls["series"] += 1
        return orig_series(*args, **kwargs)

    def tracked_genres(*args, **kwargs):
        calls["genres"] += 1
        return orig_genres(*args, **kwargs)

    monkeypatch.setattr(main_module, "muted_authors_list", tracked_authors)
    monkeypatch.setattr(main_module, "muted_series_list", tracked_series)
    monkeypatch.setattr(main_module, "muted_genres_list", tracked_genres)

    with connect() as con:
        shortlist_rows = _eligible_recommendation_rows(
            connection=con,
            statuses=("saved", "imported"),
            include_imported=True,
            include_content_warnings=False,
            include_personal_labels=False,
            include_enrichments=False,
        )
        assert [row["id"] for row in shortlist_rows] == [saved_id]
        assert shortlist_rows[0]["matched_personal_labels"] == []
        assert calls == {"authors": 0, "series": 0, "genres": 0}

        allowed_ids, waiting_ids = _library_search_candidate_sets(con, "Nona")
        assert saved_id in allowed_ids
        assert waiting_ids == frozenset()
        # Only the discover pass (for hide-mode filtering) should load mute rules;
        # shortlist, waiting, and decision passes skip mute-rule loading entirely.
        assert calls == {"authors": 1, "series": 1, "genres": 1}

