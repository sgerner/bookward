from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from auth_helpers import authenticated_headers

from afterword_engine import profiles
from afterword_engine.book_awards import create_book_award
from afterword_engine.book_companion_links import create_book_companion_link
from afterword_engine.book_loans import upsert_active_loan
from afterword_engine.book_relationships import create_book_relationship_in_connection
from afterword_engine.config import settings
from afterword_engine.custom_fields import (
    create_custom_field_definition,
    set_book_custom_field_values,
)
from afterword_engine.custom_lists import (
    add_custom_list_item_in_connection,
    create_custom_list_in_connection,
)
from afterword_engine.database import connect, initialize, transaction
from afterword_engine.identity import normalize_key
from afterword_engine.ingestion import (
    SUPPORTED_IMPORT_FORMATS_ERROR,
    import_csv,
    preview_csv,
)
from afterword_engine.library_export import (
    LIBRARY_EXPORT_SCHEMA_VERSION,
    build_library_export_payload,
)
from afterword_engine.main import app


@pytest.fixture()
def database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "bookward-json-import.db"))
    monkeypatch.setattr(settings, "backup_dir", str(tmp_path / "backups"))
    initialize(seed_demo=False)
    profiles.initialize_auth()
    return settings.db


def _seed_full_library() -> None:
    """Populate all 8 top-level export collections and nested per-book records."""
    with transaction() as con:
        cur = con.execute(
            "INSERT INTO reads "
            "(title, author, rating, read_at, isbn, review, review_dimensions, "
            "content_warnings, tags, page_count, audio_minutes, source, "
            "exclude_from_recommendations, owned, book_format, narrator, translator, "
            "original_language, country, moods, pace, shelf_location, "
            "acquisition_source, acquired_at, purchase_price, replacement_value, "
            "recommended_by, copy_condition, inventory_status, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "The Left Hand of Darkness",
                "Ursula K. Le Guin",
                5.0,
                "2025-01-15",
                "9780441478125",
                "Still unmatched.",
                json.dumps({"writing": 5.0, "atmosphere": 4.75}),
                "frostbite",
                json.dumps(["sci-fi-classics", "winter"]),
                304,
                540,
                "manual",
                1,
                1,
                "print",
                "George Guidall",
                None,
                "en",
                "US",
                json.dumps(["reflective", "atmospheric"]),
                "medium",
                "Living Room A2",
                "Local Indie",
                "2024-11-01",
                "16.99",
                "22.00",
                "Sam",
                "very_good",
                "on_shelf",
                "2025-01-15 10:00:00",
            ),
        )
        read_id_1 = int(cur.lastrowid or 0)

        cur2 = con.execute(
            "INSERT INTO reads "
            "(title, author, rating, read_at, isbn, review, tags, source, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "The Dispossessed",
                "Ursula K. Le Guin",
                4.75,
                "2025-02-10",
                "9780061054884",
                "Ambiguous utopia.",
                json.dumps(["sci-fi-classics"]),
                "manual",
                "2025-02-10 10:00:00",
            ),
        )
        read_id_2 = int(cur2.lastrowid or 0)

        # Completions on read 1
        con.execute(
            "INSERT INTO read_completions "
            "(read_id, read_at, rating, review, source, created_at, book_format, narrator, audio_minutes, review_dimensions) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                read_id_1,
                "2025-01-15",
                5.0,
                "Reread on audio.",
                "manual",
                "2025-01-15 10:05:00",
                "audiobook",
                "George Guidall",
                540,
                json.dumps({"writing": 5.0}),
            ),
        )

        # Quote on read 1
        con.execute(
            "INSERT INTO book_quotes "
            "(read_id, quote_text, location_type, location_value, note, review_state, review_interval_days, review_count) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                read_id_1,
                "Light is the left hand of darkness and darkness the right hand of light.",
                "page",
                "233",
                "Core thematic line",
                "active",
                7,
                2,
            ),
        )

        # Award, companion link, active loan, and component on read 1
        create_book_award(
            con,
            read_id=read_id_1,
            award_name="Hugo Award",
            award_year=1970,
            honor_level="winner",
            category="Best Novel",
        )
        create_book_companion_link(
            con,
            read_id=read_id_1,
            title="Le Guin Essay",
            url="https://example.org/leguin-essay",
            note="Great retrospective",
        )
        upsert_active_loan(
            con,
            read_id=read_id_1,
            direction="lent",
            counterparty="Alex",
            loaned_at="2025-03-01",
            due_at="2025-04-01",
            note="Hardcover copy",
        )
        con.execute(
            "INSERT INTO book_components "
            "(read_id, position, title, component_type, is_read, completed_at, rating, note) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                read_id_1,
                1,
                "Winter's King",
                "story",
                1,
                "2025-01-16",
                4.5,
                "Companion story",
            ),
        )

        # Shortlist item
        scur = con.execute(
            "INSERT INTO candidates "
            "(title, author, status, normalized_key, note, tags, page_count, "
            "shortlist_position, isbn13, owned, book_format) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "Piranesi",
                "Susanna Clarke",
                "saved",
                "piranesi|susanna clarke",
                "Recommended for winter reading",
                json.dumps(["labyrinth"]),
                272,
                1,
                "9781635575637",
                1,
                "print",
            ),
        )
        shortlist_id = int(scur.lastrowid or 0)

        # Decision item (DNF with feedback row)
        dcur = con.execute(
            "INSERT INTO candidates "
            "(title, author, status, normalized_key, note, isbn13, dnf_reason, affects_taste) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "Too Dense to Finish",
                "A. Author",
                "dnf",
                "too dense to finish|a author",
                "Stopped halfway",
                "9780140449136",
                "pacing",
                0,
            ),
        )
        decision_id = int(dcur.lastrowid or 0)
        con.execute(
            "INSERT INTO feedback (candidate_id, action, dnf_reason, affects_taste) "
            "VALUES (?, ?, ?, ?)",
            (decision_id, "dnf", "pacing", 0),
        )

        # Custom field definitions and values
        create_custom_field_definition(
            con,
            label="Signed Copy",
            field_type="boolean",
        )
        create_custom_field_definition(
            con,
            label="Edition Tier",
            field_type="select",
            options=["Standard", "Collector"],
        )
        set_book_custom_field_values(
            con,
            read_id=read_id_1,
            values={"signed_copy": True, "edition_tier": "Collector"},
        )
        set_book_custom_field_values(
            con,
            candidate_id=shortlist_id,
            values={"edition_tier": "Standard"},
        )

        # Manual list + Smart list
        manual_list = create_custom_list_in_connection(
            con,
            "Hainish Cycle",
            "Le Guin classics",
            list_kind="manual",
        )
        add_custom_list_item_in_connection(
            con,
            int(manual_list["id"]),
            read_id=read_id_1,
            note="Start here",
        )
        add_custom_list_item_in_connection(
            con,
            int(manual_list["id"]),
            candidate_id=shortlist_id,
            note="Adjacent vibe",
        )
        create_custom_list_in_connection(
            con,
            "Owned Print",
            "All owned print books",
            list_kind="smart",
            rules={"owned": True, "book_format": "print"},
        )

        # Book relationship
        create_book_relationship_in_connection(
            con,
            source_read_id=read_id_1,
            target_read_id=read_id_2,
            relationship_type="companion",
            note="Both in the Hainish Cycle",
        )

        # Reading challenge with prompts linked to planned & completed books
        ch_cur = con.execute(
            "INSERT INTO reading_challenges (title, year, description, layout_mode) "
            "VALUES (?, ?, ?, ?)",
            ("2025 Sci-Fi Challenge", "2025", "Classic SF reads", "list"),
        )
        challenge_id = int(ch_cur.lastrowid or 0)
        con.execute(
            "INSERT INTO reading_challenge_prompts "
            "(challenge_id, title, position, read_id) VALUES (?, ?, ?, ?)",
            (challenge_id, "Hugo Winner", 1, read_id_1),
        )
        con.execute(
            "INSERT INTO reading_challenge_prompts "
            "(challenge_id, title, position, candidate_id) VALUES (?, ?, ?, ?)",
            (challenge_id, "Strange Architecture", 2, shortlist_id),
        )


def test_bookward_json_full_roundtrip_and_idempotent_reimport(
    database: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed_full_library()

    with TestClient(app) as client:
        headers = authenticated_headers()
        export_res = client.get("/api/export/library?format=json", headers=headers)
        assert export_res.status_code == 200
        exported_bytes = export_res.content
        exported_json = json.loads(exported_bytes.decode("utf-8"))
        assert exported_json["schema_version"] == LIBRARY_EXPORT_SCHEMA_VERSION
        assert len(exported_json["reads"]) == 2
        assert len(exported_json["shortlist"]) == 1
        assert len(exported_json["decisions"]) == 1
        assert len(exported_json["challenges"]) == 1
        assert len(exported_json["lists"]) == 2
        assert len(exported_json["book_relationships"]) == 1
        assert len(exported_json["book_components"]) == 1
        assert len(exported_json["custom_field_definitions"]) == 2

    # Switch to a brand new empty profile database
    monkeypatch.setattr(settings, "db", str(tmp_path / "target-profile.db"))
    initialize(seed_demo=False)
    profiles.initialize_auth()

    with TestClient(app) as client:
        headers = authenticated_headers()
        with connect() as con:
            before_reads = con.execute("SELECT COUNT(*) FROM reads").fetchone()[0]
            before_cands = con.execute("SELECT COUNT(*) FROM candidates").fetchone()[0]

        # 1. Dry-run preview on empty profile
        preview_res = client.post(
            "/api/import/csv/preview",
            headers=headers,
            files={"file": ("bookward-export.json", exported_bytes, "application/json")},
        )
        assert preview_res.status_code == 200, preview_res.text
        preview = preview_res.json()
        assert preview["source"] == "bookward_json"
        assert preview["needs_column_mapping"] is False
        assert preview["ready_to_import"] == 2
        assert preview["matched_existing"] == 0
        assert preview["matched_by_id"] == 0
        assert preview["new_books"] == 2
        assert preview["collections"] == {
            "shortlist": 1,
            "decisions": 1,
            "challenges": 1,
            "lists": 2,
            "book_relationships": 1,
            "book_components": 1,
            "custom_field_definitions": 2,
            "quotes": 1,
            "completions": 1,
            "awards": 1,
            "companion_links": 1,
        }

        # Confirm preview wrote zero rows
        with connect() as con:
            assert con.execute("SELECT COUNT(*) FROM reads").fetchone()[0] == before_reads
            assert con.execute("SELECT COUNT(*) FROM candidates").fetchone()[0] == before_cands

        # 2. Import into empty profile
        import_res = client.post(
            "/api/import/csv",
            headers=headers,
            files={"file": ("bookward-export.json", exported_bytes, "application/json")},
            data={"conflict_mode": "merge"},
        )
        assert import_res.status_code == 200, import_res.text
        imported = import_res.json()
        assert imported["source"] == "bookward_json"
        assert imported["imported"] == 2
        assert imported["job_id"] is not None
        assert imported["collections"]["lists"] == 2
        assert imported["collections"]["challenges"] == 1
        assert imported["collections"]["quotes"] == 1

        # Verify follow-up jobs enqueued in the same transaction
        with connect() as con:
            job_kinds = {
                row["kind"]
                for row in con.execute("SELECT kind FROM jobs").fetchall()
            }
            assert "score" in job_kinds
            assert "read_work_identities" in job_kinds

        # Verify full round-trip payload matches all 8 collections and nested records
        restored = build_library_export_payload()
        assert len(restored["reads"]) == 2
        assert len(restored["shortlist"]) == 1
        assert len(restored["decisions"]) == 1
        assert len(restored["challenges"]) == 1
        assert len(restored["lists"]) == 2
        assert len(restored["book_relationships"]) == 1
        assert len(restored["book_components"]) == 1
        assert len(restored["custom_field_definitions"]) == 2

        lhod = next(
            r for r in restored["reads"] if r["title"] == "The Left Hand of Darkness"
        )
        assert lhod["review_dimensions"] == {"writing": 5.0, "atmosphere": 4.75}
        assert lhod["content_warnings"] == "frostbite"
        assert lhod["audio_minutes"] == 540
        assert lhod["exclude_from_recommendations"] is True
        assert lhod["replacement_value"] == "22.00"
        assert len(lhod["completions"]) == 1
        assert lhod["completions"][0]["narrator"] == "George Guidall"
        assert len(lhod["quotes"]) == 1
        assert "left hand of darkness" in lhod["quotes"][0]["quote_text"].lower()
        assert len(lhod["awards"]) == 1
        assert lhod["awards"][0]["award_name"] == "Hugo Award"
        assert len(lhod["companion_links"]) == 1
        assert lhod["companion_links"][0]["url"] == "https://example.org/leguin-essay"
        assert lhod["active_loan"] is not None
        assert lhod["active_loan"]["counterparty"] == "Alex"
        assert len(lhod["components"]) == 1
        assert lhod["components"][0]["title"] == "Winter's King"
        assert lhod["custom_fields"] == {
            "signed_copy": True,
            "edition_tier": "Collector",
        }

        decision = restored["decisions"][0]
        assert decision["title"] == "Too Dense to Finish"
        assert decision["status"] == "dnf"
        assert decision["dnf_reason"] == "pacing"
        assert decision["affects_taste"] is False

        challenge = restored["challenges"][0]
        assert challenge["title"] == "2025 Sci-Fi Challenge"
        assert len(challenge["prompts"]) == 2
        assert challenge["prompts"][0]["completed_book"]["title"] == "The Left Hand of Darkness"
        assert challenge["prompts"][1]["planned_book"]["title"] == "Piranesi"

        # Add an unrelated book to ensure additive import never deletes existing records
        with transaction() as con:
            con.execute(
                "INSERT INTO reads (title, author, rating, source) VALUES (?, ?, ?, ?)",
                ("Unrelated Existing Book", "Someone Else", 4.0, "manual"),
            )

        # 3a. Preview re-import of source-profile export -> matches existing books by ISBN/title+author
        preview_again = client.post(
            "/api/import/csv/preview",
            headers=headers,
            files={"file": ("bookward-export.json", exported_bytes, "application/json")},
        )
        assert preview_again.status_code == 200
        preview_again_data = preview_again.json()
        assert preview_again_data["matched_existing"] == 2
        assert preview_again_data["new_books"] == 0

        # 3b. Preview a same-profile export -> matches all existing books by bookward_id
        same_profile_export = client.get("/api/export/library?format=json", headers=headers)
        assert same_profile_export.status_code == 200
        preview_same = client.post(
            "/api/import/csv/preview",
            headers=headers,
            files={
                "file": (
                    "same-profile.json",
                    same_profile_export.content,
                    "application/json",
                )
            },
        )
        assert preview_same.status_code == 200
        preview_same_data = preview_same.json()
        assert preview_same_data["matched_existing"] == 3
        assert preview_same_data["matched_by_id"] == 3
        assert preview_same_data["new_books"] == 0

        # 4. Re-import with conflict_mode="merge" -> zero duplicates & unrelated book preserved
        reimport_res = client.post(
            "/api/import/csv",
            headers=headers,
            files={"file": ("bookward-export.json", exported_bytes, "application/json")},
            data={"conflict_mode": "merge"},
        )
        assert reimport_res.status_code == 200
        with connect() as con:
            assert con.execute("SELECT COUNT(*) FROM reads").fetchone()[0] == 3
            assert con.execute("SELECT COUNT(*) FROM candidates").fetchone()[0] == before_cands + 2
            assert con.execute("SELECT COUNT(*) FROM custom_lists").fetchone()[0] == 2
            assert con.execute("SELECT COUNT(*) FROM custom_list_items").fetchone()[0] == 2
            assert con.execute("SELECT COUNT(*) FROM reading_challenges").fetchone()[0] == 1
            assert con.execute("SELECT COUNT(*) FROM reading_challenge_prompts").fetchone()[0] == 2
            assert con.execute("SELECT COUNT(*) FROM book_relationships").fetchone()[0] == 1
            assert con.execute("SELECT COUNT(*) FROM book_components").fetchone()[0] == 1
            assert con.execute("SELECT COUNT(*) FROM book_quotes").fetchone()[0] == 1
            assert con.execute("SELECT COUNT(*) FROM read_completions").fetchone()[0] == 2
            assert con.execute("SELECT COUNT(*) FROM book_awards").fetchone()[0] == 1
            assert con.execute("SELECT COUNT(*) FROM book_companion_links").fetchone()[0] == 1
            assert con.execute("SELECT COUNT(*) FROM custom_field_definitions").fetchone()[0] == 2


def test_bookward_json_cross_profile_id_collision_and_conflict_modes(
    database: str,
) -> None:
    # Seed target profile with an unrelated book at id=1 and a matching book at id=2
    with transaction() as con:
        con.execute(
            "INSERT INTO reads (title, author, rating, review, source) VALUES (?, ?, ?, ?, ?)",
            ("1984", "George Orwell", 5.0, "Keep untouched", "manual"),
        )
        con.execute(
            "INSERT INTO reads (title, author, rating, review, source) VALUES (?, ?, ?, ?, ?)",
            ("Dune", "Frank Herbert", 4.0, "Existing review", "manual"),
        )

    # Export from another profile where read:1 is Dune (collides with target read:1 = 1984!)
    payload = {
        "schema_version": 1,
        "reads": [
            {
                "bookward_id": "read:1",
                "title": "Dune",
                "author": "Frank Herbert",
                "rating": 5.0,
                "review": "Updated review",
                "isbn": "9780441172719",
                "tags": ["desert"],
            },
            {
                "bookward_id": "read:999",
                "title": "Dune Messiah",
                "author": "Frank Herbert",
                "rating": 4.5,
                "isbn": "9780593098233",
            },
        ],
        "shortlist": [],
        "decisions": [],
        "challenges": [],
        "lists": [
            {
                "name": "Arrakis",
                "description": "Dune sequence",
                "list_kind": "manual",
                "items": [
                    {
                        "position": 1,
                        "book_type": "read",
                        "title": "Dune",
                        "author": "Frank Herbert",
                        "isbn": "9780441172719",
                    },
                    {
                        "position": 2,
                        "book_type": "read",
                        "title": "Dune Messiah",
                        "author": "Frank Herbert",
                        "isbn": "9780593098233",
                    },
                ],
            }
        ],
        "book_relationships": [
            {
                "source": {
                    "book_type": "read",
                    "title": "Dune",
                    "author": "Frank Herbert",
                    "isbn": "9780441172719",
                },
                "target": {
                    "book_type": "read",
                    "title": "Dune Messiah",
                    "author": "Frank Herbert",
                    "isbn": "9780593098233",
                },
                "relationship_type": "prequel",
                "note": "Direct prequel",
            }
        ],
        "book_components": [],
        "custom_field_definitions": [],
    }
    raw = json.dumps(payload).encode("utf-8")

    with TestClient(app) as client:
        headers = authenticated_headers()

        # fill_missing preserves existing rating and review on Dune, never overwrites 1984
        res = client.post(
            "/api/import/csv",
            headers=headers,
            files={"file": ("other-profile.json", raw, "application/json")},
            data={"conflict_mode": "fill_missing"},
        )
        assert res.status_code == 200, res.text
        with connect() as con:
            orwell = con.execute(
                "SELECT title, author, review FROM reads WHERE id=1"
            ).fetchone()
            assert orwell["title"] == "1984"
            assert orwell["review"] == "Keep untouched"

            dune = con.execute(
                "SELECT id, rating, review, isbn FROM reads WHERE title='Dune'"
            ).fetchone()
            assert dune["rating"] == 4.0
            assert dune["review"] == "Existing review"
            assert dune["isbn"] == "9780441172719"

            # Cross-collection references resolved to actual target IDs
            assert con.execute("SELECT COUNT(*) FROM custom_list_items").fetchone()[0] == 2
            assert con.execute("SELECT COUNT(*) FROM book_relationships").fetchone()[0] == 1

        # replace overwrites matched Dune rating and review
        res_replace = client.post(
            "/api/import/csv",
            headers=headers,
            files={"file": ("other-profile.json", raw, "application/json")},
            data={"conflict_mode": "replace"},
        )
        assert res_replace.status_code == 200
        with connect() as con:
            dune = con.execute(
                "SELECT rating, review FROM reads WHERE title='Dune'"
            ).fetchone()
            assert dune["rating"] == 5.0
            assert dune["review"] == "Updated review"


@pytest.mark.parametrize(
    ("raw_bytes", "expected_fragment"),
    [
        (b"{not valid json", "malformed"),
        (
            json.dumps({"schema_version": 2, "reads": []}).encode("utf-8"),
            "schema_version",
        ),
        (
            json.dumps({"schema_version": "1", "reads": []}).encode("utf-8"),
            "schema_version",
        ),
        (
            json.dumps({"schema_version": True, "reads": []}).encode("utf-8"),
            "schema_version",
        ),
        (
            json.dumps({"reads": []}).encode("utf-8"),
            "schema_version",
        ),
        (
            json.dumps({"schema_version": 1, "reads": "not-a-list"}).encode("utf-8"),
            "must be a list",
        ),
        (
            json.dumps({"unrelated": "payload"}).encode("utf-8"),
            "Bookward JSON",
        ),
    ],
)
def test_bookward_json_rejects_invalid_or_unsupported_payloads(
    database: str, raw_bytes: bytes, expected_fragment: str
) -> None:
    assert "Bookward JSON" in SUPPORTED_IMPORT_FORMATS_ERROR
    with TestClient(app) as client:
        headers = authenticated_headers()
        with connect() as con:
            before_reads = con.execute("SELECT COUNT(*) FROM reads").fetchone()[0]
            before_cands = con.execute("SELECT COUNT(*) FROM candidates").fetchone()[0]
        for endpoint in ("/api/import/csv/preview", "/api/import/csv"):
            res = client.post(
                endpoint,
                headers=headers,
                files={"file": ("bad-export.json", raw_bytes, "application/json")},
            )
            assert res.status_code == 400, f"{endpoint} returned {res.status_code}: {res.text}"
            assert expected_fragment.lower() in res.json()["detail"].lower()

        with connect() as con:
            assert con.execute("SELECT COUNT(*) FROM reads").fetchone()[0] == before_reads
            assert con.execute("SELECT COUNT(*) FROM candidates").fetchone()[0] == before_cands


def _export_bytes() -> bytes:
    return json.dumps(build_library_export_payload()).encode("utf-8")


def _switch_database(monkeypatch: pytest.MonkeyPatch, path: Path) -> None:
    monkeypatch.setattr(settings, "db", str(path))
    initialize(seed_demo=False)


def _rows(sql: str) -> list[tuple]:
    with connect() as con:
        return [tuple(row) for row in con.execute(sql).fetchall()]


def test_bookward_json_preserves_history_and_favorite(
    database: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with transaction() as con:
        con.execute(
            "INSERT INTO reads (title, author, rating, read_at, review, source, "
            "is_favorite, created_at) VALUES "
            "('Anathem', 'Neal Stephenson', 4.5, '2022-01-01', 'summary', 'manual', "
            "1, '2019-05-05 00:00:00')"
        )
        # Two same-day rows and one blank placeholder are all distinct history.
        con.executemany(
            "INSERT INTO read_completions (read_id, read_at, rating, review, source, "
            "created_at) VALUES (1, ?, ?, ?, 'manual', '2019-05-05 00:00:00')",
            [
                ("2022-01-01", 4.0, "second"),
                ("2022-01-01", 3.0, "first"),
                (None, None, ""),
            ],
        )
    exported = _export_bytes()
    assert json.loads(exported)["reads"][0]["is_favorite"] is True

    def snapshot() -> tuple:
        return (
            _rows("SELECT rating, read_at, review, is_favorite, created_at FROM reads"),
            sorted(
                _rows("SELECT read_at, rating, review, created_at FROM read_completions"),
                key=str,
            ),
        )

    expected = snapshot()
    _switch_database(monkeypatch, tmp_path / "target.db")
    for mode in ("merge", "merge", "fill_missing", "replace"):
        import_csv(exported, filename="x.json", conflict_mode=mode)
        assert snapshot() == expected, mode


def test_bookward_json_replace_keeps_fields_the_export_omits(database: str) -> None:
    with transaction() as con:
        con.execute(
            "INSERT INTO reads (title, author, rating, source, is_favorite, "
            "replacement_value) VALUES ('Dune', 'Frank Herbert', 4.0, 'manual', 1, '9.00')"
        )
        con.execute(
            "INSERT INTO candidates (title, author, status, normalized_key, "
            "source_url, shortlist_position) VALUES "
            "('Piranesi', 'Susanna Clarke', 'saved', ?, 'https://example.org/p', 3)",
            (normalize_key("Piranesi", "Susanna Clarke"),),
        )
    older_export = {
        "schema_version": 1,
        "reads": [{"title": "Dune", "author": "Frank Herbert", "rating": 5}],
        "shortlist": [{"title": "Piranesi", "author": "Susanna Clarke", "note": "n"}],
    }
    import_csv(
        json.dumps(older_export).encode(), filename="x.json", conflict_mode="replace"
    )
    assert _rows("SELECT rating, is_favorite, replacement_value FROM reads") == [
        (5.0, 1, "9.00")
    ]
    assert _rows("SELECT source_url, shortlist_position, note FROM candidates") == [
        ("https://example.org/p", 3, "n")
    ]


@pytest.mark.parametrize(
    ("mode", "status", "active_rejections", "description"),
    [
        ("merge", "rejected", 1, "new"),
        ("fill_missing", "rejected", 1, "old"),
        ("replace", "saved", 0, "new"),
    ],
)
def test_bookward_json_conflicts_with_local_decisions_and_lists(
    database: str, mode: str, status: str, active_rejections: int, description: str
) -> None:
    with transaction() as con:
        con.execute(
            "INSERT INTO candidates (title, author, status, normalized_key) "
            "VALUES ('Piranesi', 'Susanna Clarke', 'rejected', ?)",
            (normalize_key("Piranesi", "Susanna Clarke"),),
        )
        con.execute("INSERT INTO feedback (candidate_id, action) VALUES (1, 'reject')")
        create_custom_list_in_connection(con, "Later", "old")
    payload = {
        "schema_version": 1,
        "shortlist": [
            {"title": "Piranesi", "author": "Susanna Clarke", "status": "saved"}
        ],
        "lists": [{"name": "Later", "description": "new", "items": []}],
    }
    import_csv(json.dumps(payload).encode(), filename="x.json", conflict_mode=mode)
    assert _rows("SELECT status FROM candidates") == [(status,)]
    assert (
        len(_rows("SELECT 1 FROM feedback WHERE undone_at IS NULL")) == active_rejections
    )
    assert _rows("SELECT description FROM custom_lists") == [(description,)]


def test_bookward_json_custom_field_type_clash_keeps_value(database: str) -> None:
    with transaction() as con:
        create_custom_field_definition(con, label="Signed", field_type="text")
    payload = {
        "schema_version": 1,
        "custom_field_definitions": [
            {"slug": "signed", "label": "Signed", "field_type": "boolean"}
        ],
        "reads": [{"title": "Dune", "author": "F", "custom_fields": {"signed": True}}],
    }
    import_csv(json.dumps(payload).encode(), filename="x.json")
    assert len(_rows("SELECT 1 FROM custom_field_definitions")) == 2
    assert len(_rows("SELECT 1 FROM book_custom_field_values")) == 1


@pytest.mark.parametrize(
    "fields",
    [
        '"title": "\\ud800"',
        '"title": "T", "page_count": 1' + "0" * 30,
        '"title": "T", "review_dimensions": {"writing": 1e308}',
        '"title": "T", "components": [{"title": "c", "rating": 1e308}]',
    ],
)
def test_bookward_json_hostile_values_never_crash(database: str, fields: str) -> None:
    content = f'{{"schema_version": 1, "reads": [{{{fields}}}]}}'.encode()
    for run in (preview_csv, import_csv):
        try:
            run(content, filename="x.json")
        except ValueError:
            pass
