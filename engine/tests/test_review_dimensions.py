from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from auth_helpers import authenticated_headers

from afterword_engine import database as db_module
from afterword_engine import profiles
from afterword_engine.config import settings
from afterword_engine.database import (
    BOOK_QUOTES_RESURFACE_MIGRATION_VERSION,
    MIGRATIONS,
    REVIEW_DIMENSIONS_MIGRATION_VERSION,
    connect,
    initialize,
    transaction,
)
from afterword_engine.library_export import (
    build_library_export_payload,
    export_library_markdown_zip,
)
from afterword_engine.main import app
from afterword_engine.review_dimensions import (
    VALID_REVIEW_DIMENSIONS,
    merge_review_dimensions,
    normalize_review_dimensions,
    parse_stored_review_dimensions,
    serialize_review_dimensions_for_storage,
    validate_review_dimensions_input,
)


@pytest.fixture()
def database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "review-dimensions.db"))
    monkeypatch.setattr(settings, "backup_dir", str(tmp_path / "backups"))
    initialize(seed_demo=False)
    profiles.initialize_auth()
    return settings.db


def _insert_candidate(title: str, author: str) -> int:
    with transaction() as con:
        cur = con.execute(
            "INSERT INTO candidates (title, author, normalized_key, status) VALUES (?, ?, ?, 'recommended')",
            (title, author, f"{title.lower()}::{author.lower()}"),
        )
        return int(cur.lastrowid)


def _insert_read(
    title: str,
    author: str,
    *,
    rating: float | None = None,
    review: str = "",
    review_dimensions: str | None = None,
) -> int:
    with transaction() as con:
        cur = con.execute(
            "INSERT INTO reads (title, author, rating, source, review, review_dimensions) "
            "VALUES (?, ?, ?, 'manual', ?, ?)",
            (title, author, rating, review, review_dimensions),
        )
        return int(cur.lastrowid)


def test_review_dimensions_normalization_validation_and_merge() -> None:
    assert VALID_REVIEW_DIMENSIONS == ("plot", "characters", "writing", "atmosphere")

    # Lenient normalization
    assert normalize_review_dimensions(
        {"Atmosphere": 4.0, "plot": 4.5, "unknown": 5, "writing": 3.33, "characters": None}
    ) == {"plot": 4.5, "atmosphere": 4}
    assert normalize_review_dimensions(None) == {}
    assert normalize_review_dimensions(["plot"]) == {}

    # Storage helpers omit empty maps as NULL
    assert serialize_review_dimensions_for_storage({}) is None
    assert serialize_review_dimensions_for_storage(None) is None
    assert (
        serialize_review_dimensions_for_storage({"atmosphere": 5.0, "plot": 3.75})
        == '{"plot": 3.75, "atmosphere": 5}'
    )
    assert parse_stored_review_dimensions('{"writing": 4.25, "bad": 5}') == {
        "writing": 4.25
    }
    assert parse_stored_review_dimensions(None) == {}

    # Strict validation
    assert validate_review_dimensions_input(None) == {}
    assert validate_review_dimensions_input({}) == {}
    assert validate_review_dimensions_input({"plot": 4.0, "characters": None}) == {
        "plot": 4
    }
    assert validate_review_dimensions_input(
        {"Atmosphere": "4.25", "writing": 5, "plot": 0.25, "characters": 3.5}
    ) == {"plot": 0.25, "characters": 3.5, "writing": 5, "atmosphere": 4.25}

    for invalid in (
        ["plot"],
        "plot",
        123,
        {"pacing": 4},
        {"plot": 0},
        {"plot": -1},
        {"plot": 5.25},
        {"plot": 3.3},
        {"plot": True},
        {"plot": ""},
        {"plot": "abc"},
        {"plot": 4, "Plot": 3},
    ):
        with pytest.raises(ValueError):
            validate_review_dimensions_input(invalid)

    # Merge preserves primary scores and backfills missing dimensions
    assert merge_review_dimensions(
        {"plot": 4, "writing": 5},
        {"plot": 2, "characters": 4.5, "atmosphere": 3.75},
        {"characters": 1, "atmosphere": 5},
    ) == {
        "plot": 4,
        "characters": 4.5,
        "writing": 5,
        "atmosphere": 3.75,
    }


def test_migration_70_adds_review_dimensions_column_from_v69(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert BOOK_QUOTES_RESURFACE_MIGRATION_VERSION == 69
    assert REVIEW_DIMENSIONS_MIGRATION_VERSION == 72
    assert REVIEW_DIMENSIONS_MIGRATION_VERSION <= MIGRATIONS[-1][0]

    monkeypatch.setattr(settings, "db", str(tmp_path / "upgrade69_to_70.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    full_migrations = list(MIGRATIONS)
    monkeypatch.setattr(
        db_module,
        "MIGRATIONS",
        [
            entry
            for entry in full_migrations
            if entry[0] <= BOOK_QUOTES_RESURFACE_MIGRATION_VERSION
        ],
    )
    initialize(seed_demo=False)
    with transaction() as con:
        con.execute(
            "INSERT INTO reads (title, author, rating, source) VALUES (?, ?, ?, 'manual')",
            ("Piranesi", "Susanna Clarke", 5),
        )
    with connect() as con:
        cols_before = {
            r["name"] for r in con.execute("PRAGMA table_info(reads)").fetchall()
        }
        assert "review_dimensions" not in cols_before

    monkeypatch.setattr(db_module, "MIGRATIONS", full_migrations)
    initialize(seed_demo=False)
    initialize(seed_demo=False)

    with connect() as con:
        cols_after = {
            r["name"] for r in con.execute("PRAGMA table_info(reads)").fetchall()
        }
        assert "review_dimensions" in cols_after
        row = con.execute(
            "SELECT title, rating, review_dimensions FROM reads WHERE title='Piranesi'"
        ).fetchone()
        assert row is not None
        assert row["rating"] == 5
        assert row["review_dimensions"] is None


def test_mark_read_and_reading_history_review_dimensions_api(database: str) -> None:
    headers = authenticated_headers()
    cand_id = _insert_candidate("The Left Hand of Darkness", "Ursula K. Le Guin")

    with TestClient(app) as client:
        # Reject unknown keys and out-of-range values on mark-read
        bad_key = client.post(
            f"/api/recommendations/{cand_id}/read",
            headers=headers,
            json={"review_dimensions": {"pacing": 4}},
        )
        assert bad_key.status_code in (400, 422)

        bad_score = client.post(
            f"/api/recommendations/{cand_id}/read",
            headers=headers,
            json={"review_dimensions": {"plot": 5.5}},
        )
        assert bad_score.status_code in (400, 422)

        # Score dimensions independently without setting overall rating
        resp = client.post(
            f"/api/recommendations/{cand_id}/read",
            headers=headers,
            json={
                "review": "Unforgettable worldbuilding.",
                "review_dimensions": {
                    "atmosphere": 5.0,
                    "writing": 4.75,
                    "characters": 4.5,
                },
            },
        )
        assert resp.status_code == 200, resp.text
        created = resp.json()
        assert created["rating"] is None
        assert created["review_dimensions"] == {
            "characters": 4.5,
            "writing": 4.75,
            "atmosphere": 5,
        }
        read_id = created["read_id"]

        # GET /api/reading-history returns normalized review_dimensions map on read and completion
        history_resp = client.get("/api/reading-history", headers=headers)
        assert history_resp.status_code == 200
        history_items = history_resp.json()
        entry = next(item for item in history_items if item["id"] == read_id)
        assert entry["rating"] is None
        assert entry["review_dimensions"] == {
            "characters": 4.5,
            "writing": 4.75,
            "atmosphere": 5,
        }
        assert len(entry["completions"]) == 1
        assert entry["completions"][0]["review_dimensions"] == {
            "characters": 4.5,
            "writing": 4.75,
            "atmosphere": 5,
        }

        # PUT /api/reading-history/{read_id} edits dimensions without altering rating or queueing score job
        put_resp = client.put(
            f"/api/reading-history/{read_id}",
            headers=headers,
            json={"review_dimensions": {"plot": 4.25, "writing": 5}},
        )
        assert put_resp.status_code == 200, put_resp.text
        updated = put_resp.json()
        assert updated["rating"] is None
        assert updated["job_id"] is None
        assert updated["review_dimensions"] == {"plot": 4.25, "writing": 5}

        # Reject invalid payloads on PUT
        assert (
            client.put(
                f"/api/reading-history/{read_id}",
                headers=headers,
                json={"review_dimensions": {"unknown": 3}},
            ).status_code
            in (400, 422)
        )
        assert (
            client.put(
                f"/api/reading-history/{read_id}",
                headers=headers,
                json={"review_dimensions": {"plot": 3.33}},
            ).status_code
            in (400, 422)
        )

        # Clear with empty object -> stored as SQL NULL and returned as {}
        clear_empty = client.put(
            f"/api/reading-history/{read_id}",
            headers=headers,
            json={"review_dimensions": {}},
        )
        assert clear_empty.status_code == 200
        assert clear_empty.json()["review_dimensions"] == {}
        with connect() as con:
            assert (
                con.execute(
                    "SELECT review_dimensions FROM reads WHERE id=?", (read_id,)
                ).fetchone()["review_dimensions"]
                is None
            )

        # Set again, then clear with null
        client.put(
            f"/api/reading-history/{read_id}",
            headers=headers,
            json={"review_dimensions": {"atmosphere": 4.5}},
        )
        clear_null = client.put(
            f"/api/reading-history/{read_id}",
            headers=headers,
            json={"review_dimensions": None},
        )
        assert clear_null.status_code == 200
        assert clear_null.json()["review_dimensions"] == {}
        with connect() as con:
            assert (
                con.execute(
                    "SELECT review_dimensions FROM reads WHERE id=?", (read_id,)
                ).fetchone()["review_dimensions"]
                is None
            )


def test_duplicate_merge_preserves_backfills_and_overrides_review_dimensions(
    database: str,
) -> None:
    headers = authenticated_headers()
    keeper_id = _insert_read(
        "Dune",
        "Frank Herbert",
        rating=5,
        review_dimensions='{"plot": 4.5, "atmosphere": 5}',
    )
    absorbed_id = _insert_read(
        "Dune (Deluxe)",
        "Frank Herbert",
        rating=4,
        review_dimensions='{"plot": 3, "characters": 4.25, "writing": 4}',
    )

    with TestClient(app) as client:
        merge_resp = client.post(
            "/api/reading-history/merge",
            headers=headers,
            json={"keeper_id": keeper_id, "absorbed_ids": [absorbed_id]},
        )
        assert merge_resp.status_code == 200, merge_resp.text
        merged = merge_resp.json()["merged"]
        assert merged["review_dimensions"] == {
            "plot": 4.5,
            "characters": 4.25,
            "writing": 4,
            "atmosphere": 5,
        }

        # Explicit override on another merge
        second_dup = _insert_read(
            "Dune: Special Edition",
            "Frank Herbert",
            review_dimensions='{"plot": 2}',
        )
        override_resp = client.post(
            "/api/reading-history/merge",
            headers=headers,
            json={
                "keeper_id": keeper_id,
                "absorbed_ids": [second_dup],
                "review_dimensions": {"plot": 5, "writing": 4.5},
            },
        )
        assert override_resp.status_code == 200, override_resp.text
        assert override_resp.json()["merged"]["review_dimensions"] == {
            "plot": 5,
            "writing": 4.5,
        }


def test_library_export_json_and_markdown_include_review_dimensions(
    database: str,
) -> None:
    _insert_read(
        "Piranesi",
        "Susanna Clarke",
        rating=4.75,
        review="Haunting and luminous.",
        review_dimensions='{"plot": 4.5, "writing": 5, "atmosphere": 5}',
    )
    _insert_read(
        "Quick Read",
        "Jane Doe",
        rating=4,
    )

    payload = build_library_export_payload()
    by_title = {item["title"]: item for item in payload["reads"]}
    assert by_title["Piranesi"]["review_dimensions"] == {
        "plot": 4.5,
        "writing": 5,
        "atmosphere": 5,
    }
    assert by_title["Quick Read"]["review_dimensions"] == {}

    zip_bytes = export_library_markdown_zip(payload)
    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        md_files = {
            name: zf.read(name).decode("utf-8")
            for name in zf.namelist()
            if name.startswith("reads/") and name.endswith(".md")
        }

    piranesi_md = next(content for content in md_files.values() if "Piranesi" in content)
    assert "review_dimensions:\n  plot: 4.5\n  writing: 5\n  atmosphere: 5\n" in piranesi_md
    assert "## Review Breakdown" in piranesi_md
    assert "- **Plot**: 4.5/5" in piranesi_md
    assert "- **Writing**: 5/5" in piranesi_md
    assert "- **Atmosphere**: 5/5" in piranesi_md
    assert "Characters" not in piranesi_md

    quick_md = next(content for content in md_files.values() if "Quick Read" in content)
    assert "review_dimensions:" not in quick_md
    assert "## Review Breakdown" not in quick_md


def test_mark_read_persists_completion_review_dimensions_on_first_read_and_rereads(
    database: str,
) -> None:
    headers = authenticated_headers()
    cand_id = _insert_candidate("A Wizard of Earthsea", "Ursula K. Le Guin")
    plain_cand_id = _insert_candidate("The Tombs of Atuan", "Ursula K. Le Guin")

    with TestClient(app) as client:
        # 1. First read with review_dimensions persists scores on read_completions
        first_resp = client.post(
            f"/api/recommendations/{cand_id}/read",
            headers=headers,
            json={
                "read_at": "2025-01-10",
                "review": "First readthrough.",
                "review_dimensions": {
                    "plot": 4.5,
                    "writing": 5,
                    "atmosphere": 4.25,
                },
            },
        )
        assert first_resp.status_code == 200, first_resp.text
        read_id = first_resp.json()["read_id"]

        history_resp = client.get("/api/reading-history", headers=headers)
        assert history_resp.status_code == 200
        entry = next(item for item in history_resp.json() if item["id"] == read_id)
        assert len(entry["completions"]) == 1
        first_completion = entry["completions"][0]
        assert first_completion["review_dimensions"] == {
            "plot": 4.5,
            "writing": 5,
            "atmosphere": 4.25,
        }

        export_payload = build_library_export_payload()
        exported_entry = next(
            item for item in export_payload["reads"] if item["title"] == "A Wizard of Earthsea"
        )
        assert exported_entry["completions"][0]["review_dimensions"] == {
            "plot": 4.5,
            "writing": 5,
            "atmosphere": 4.25,
        }

        # 2. Single-dimension completion edit preserves existing scores instead of wiping them
        updated_dims = {**first_completion["review_dimensions"], "plot": 4.75}
        edit_resp = client.put(
            f"/api/reading-history/{read_id}/completions/{first_completion['id']}",
            headers=headers,
            json={"review_dimensions": updated_dims},
        )
        assert edit_resp.status_code == 200, edit_resp.text
        edited_item = edit_resp.json()["item"]
        assert edited_item["review_dimensions"] == {
            "plot": 4.75,
            "writing": 5,
            "atmosphere": 4.25,
        }
        assert edited_item["completions"][0]["review_dimensions"] == {
            "plot": 4.75,
            "writing": 5,
            "atmosphere": 4.25,
        }

        # 3. Reread without sending review_dimensions carries parent scores onto the new completion
        reread_same_resp = client.post(
            f"/api/recommendations/{cand_id}/read",
            headers=headers,
            json={
                "read_at": "2025-06-15",
                "review": "Second readthrough.",
            },
        )
        assert reread_same_resp.status_code == 200, reread_same_resp.text
        assert reread_same_resp.json()["read_id"] == read_id

        history_after_reread_same = client.get("/api/reading-history", headers=headers)
        assert history_after_reread_same.status_code == 200
        entry_after_same = next(
            item for item in history_after_reread_same.json() if item["id"] == read_id
        )
        assert len(entry_after_same["completions"]) == 2
        by_date_same = {
            comp["read_at"][:10]: comp for comp in entry_after_same["completions"]
        }
        assert by_date_same["2025-01-10"]["review_dimensions"] == {
            "plot": 4.75,
            "writing": 5,
            "atmosphere": 4.25,
        }
        assert by_date_same["2025-06-15"]["review_dimensions"] == {
            "plot": 4.75,
            "writing": 5,
            "atmosphere": 4.25,
        }

        # 4. Reread with new review_dimensions stores new scores on new completion and keeps prior ones
        reread_new_resp = client.post(
            f"/api/recommendations/{cand_id}/read",
            headers=headers,
            json={
                "read_at": "2026-01-20",
                "review": "Third readthrough.",
                "review_dimensions": {
                    "plot": 5,
                    "characters": 4.5,
                },
            },
        )
        assert reread_new_resp.status_code == 200, reread_new_resp.text
        assert reread_new_resp.json()["read_id"] == read_id

        history_after_reread_new = client.get("/api/reading-history", headers=headers)
        assert history_after_reread_new.status_code == 200
        entry_after_new = next(
            item for item in history_after_reread_new.json() if item["id"] == read_id
        )
        assert entry_after_new["review_dimensions"] == {
            "plot": 5,
            "characters": 4.5,
        }
        assert len(entry_after_new["completions"]) == 3
        by_date_new = {
            comp["read_at"][:10]: comp for comp in entry_after_new["completions"]
        }
        assert by_date_new["2026-01-20"]["review_dimensions"] == {
            "plot": 5,
            "characters": 4.5,
        }
        assert by_date_new["2025-06-15"]["review_dimensions"] == {
            "plot": 4.75,
            "writing": 5,
            "atmosphere": 4.25,
        }
        assert by_date_new["2025-01-10"]["review_dimensions"] == {
            "plot": 4.75,
            "writing": 5,
            "atmosphere": 4.25,
        }

        # 5. First read without review_dimensions stores NULL on read_completions
        plain_resp = client.post(
            f"/api/recommendations/{plain_cand_id}/read",
            headers=headers,
            json={"read_at": "2025-02-01", "rating": 4},
        )
        assert plain_resp.status_code == 200, plain_resp.text
        plain_read_id = plain_resp.json()["read_id"]
        with connect() as con:
            comp_row = con.execute(
                "SELECT review_dimensions FROM read_completions WHERE read_id=?",
                (plain_read_id,),
            ).fetchone()
            assert comp_row is not None
            assert comp_row["review_dimensions"] is None

