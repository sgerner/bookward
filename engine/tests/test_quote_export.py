from __future__ import annotations

import csv
from datetime import UTC, datetime
import io
import json
from pathlib import Path
import re

from fastapi.testclient import TestClient
import pytest

from auth_helpers import authenticated_headers

from afterword_engine import profiles
from afterword_engine.book_quotes import MAX_BOOK_QUOTE_TAG_LENGTH, format_quotes_for_csv
from afterword_engine.config import settings
from afterword_engine.database import initialize, transaction
from afterword_engine.main import app
from afterword_engine.quote_export import (
    QUOTE_EXPORT_CSV_HEADERS,
    quote_export_filename,
    render_quotes_csv,
    render_quotes_markdown,
)


@pytest.fixture()
def database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "quote-export.db"))
    monkeypatch.setattr(settings, "backup_dir", str(tmp_path / "backups"))
    initialize(seed_demo=False)
    profiles.initialize_auth()
    return settings.db


def _insert_read(title: str, author: str, rating: float | None = 5.0) -> int:
    with transaction() as con:
        cur = con.execute(
            "INSERT INTO reads (title, author, rating, read_at, source, review) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (title, author, rating, "2025-04-01", "manual", "Existing review."),
        )
        return int(cur.lastrowid)


def _insert_quote(
    read_id: int,
    quote_text: str,
    *,
    location_type: str | None = None,
    location_value: str | None = None,
    note: str = "",
    tags: list[str] | None = None,
    review_state: str = "active",
    created_at: str = "2026-04-01 12:00:00",
) -> int:
    with transaction() as con:
        cur = con.execute(
            "INSERT INTO book_quotes "
            "(read_id, quote_text, location_type, location_value, note, tags, review_state, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                read_id,
                quote_text,
                location_type,
                location_value,
                note,
                json.dumps(tags or []),
                review_state,
                created_at,
                created_at,
            ),
        )
        return int(cur.lastrowid)


def test_quote_export_filename_sanitizes_unicode_and_control_characters() -> None:
    fixed = datetime(2026, 7, 15, 8, 30, 0, tzinfo=UTC)
    filename = quote_export_filename(
        "markdown",
        book_title='Café: "Étranger"\r\n/evil\\path',
        now=fixed,
    )
    assert filename == "bookward-quotes-cafe-etranger-evil-path-2026-07-15.md"
    assert re.fullmatch(r"[a-z0-9.-]+", filename)

    csv_name = quote_export_filename(
        "csv",
        tag="moral philosophy",
        now=fixed,
    )
    assert csv_name == "bookward-quotes-moral-philosophy-2026-07-15.csv"

    plain_name = quote_export_filename("csv", now=fixed)
    assert plain_name == "bookward-quotes-2026-07-15.csv"


def test_render_quotes_markdown_and_csv_formula_neutralization() -> None:
    sample_quotes = [
        {
            "book_title": "=Evil Title",
            "book_author": "+Author",
            "quote_text": "-First line\nSecond line",
            "note": "@reflect",
            "location_type": "page",
            "location_value": "42-45",
            "tags": ["stoicism", "craft"],
            "review_state": "active",
            "created_at": "2026-04-01 12:00:00",
        },
        {
            "book_title": "Piranesi",
            "book_author": "Susanna Clarke",
            "quote_text": "The Beauty of the House is immeasurable.",
            "note": "\tTabbed note",
            "location_type": "chapter",
            "location_value": "3",
            "tags": ["wonder"],
            "review_state": "mastered",
            "created_at": "2026-04-02 09:00:00",
        },
    ]

    md = render_quotes_markdown(sample_quotes, tag="stoicism", review_state="active")
    assert "# Bookward Quotes" in md
    assert "_Filtered by tag #stoicism · review state: active_" in md
    assert "## =Evil Title — +Author" in md
    assert "> -First line\n> Second line" in md
    assert "- **Location:** pp. 42-45" in md
    assert "- **Note:** @reflect" in md
    assert "- **Tags:** #stoicism #craft" in md
    assert "## Piranesi — Susanna Clarke" in md
    assert "- **Location:** Ch. 3" in md

    csv_text = render_quotes_csv(sample_quotes)
    rows = list(csv.reader(io.StringIO(csv_text)))
    assert tuple(rows[0]) == QUOTE_EXPORT_CSV_HEADERS
    assert len(rows) == 3
    assert rows[1] == [
        "'=Evil Title",
        "'+Author",
        "'-First line\nSecond line",
        "'@reflect",
        "pp. 42-45",
        "stoicism, craft",
        "active",
        "2026-04-01 12:00:00",
    ]
    assert rows[2][0] == "Piranesi"
    assert rows[2][3] == "Tabbed note"
    assert rows[2][4] == "Ch. 3"
    assert rows[2][5] == "wonder"
    assert rows[2][6] == "mastered"


def test_export_quotes_endpoint_filters_markdown_and_csv(database) -> None:
    headers = authenticated_headers()
    read_one = _insert_read("Piranesi", "Susanna Clarke")
    read_two = _insert_read("A Wizard of Earthsea", "Ursula K. Le Guin")

    _insert_quote(
        read_one,
        "The Beauty of the House is immeasurable; its Kindness infinite.",
        location_type="page",
        location_value="19",
        note="Opening theme",
        tags=["wonder", "architecture"],
        review_state="active",
        created_at="2026-04-02 10:00:00",
    )
    _insert_quote(
        read_one,
        "I am the beloved child of the House.",
        location_type="percent",
        location_value="88",
        note="Closing reflection",
        tags=["wonder"],
        review_state="mastered",
        created_at="2026-04-03 10:00:00",
    )
    _insert_quote(
        read_two,
        "Only in silence the word.",
        location_type="chapter",
        location_value="1",
        note="=SUM(1,2) opening",
        tags=["language", "wonder"],
        review_state="archived",
        created_at="2026-04-04 10:00:00",
    )

    with TestClient(app) as client:
        # Filter by tag=wonder & review_state=retired -> mastered + archived across both books
        md_resp = client.get(
            "/api/export/quotes?format=markdown&tag=wonder&review_state=retired",
            headers=headers,
        )
        assert md_resp.status_code == 200
        assert md_resp.headers["content-type"].startswith("text/markdown")
        assert md_resp.headers["cache-control"] == "private, no-store"
        assert 'attachment; filename="bookward-quotes-wonder-' in md_resp.headers["content-disposition"]
        assert md_resp.headers["content-disposition"].endswith('.md"')
        md_body = md_resp.text
        assert "## A Wizard of Earthsea — Ursula K. Le Guin" in md_body
        assert "> Only in silence the word." in md_body
        assert "## Piranesi — Susanna Clarke" in md_body
        assert "> I am the beloved child of the House." in md_body
        assert "The Beauty of the House" not in md_body

        # Single-book export by read_id
        book_resp = client.get(
            f"/api/export/quotes?format=markdown&read_id={read_one}",
            headers=headers,
        )
        assert book_resp.status_code == 200
        assert 'attachment; filename="bookward-quotes-piranesi-' in book_resp.headers["content-disposition"]
        assert "# Piranesi — Susanna Clarke" in book_resp.text
        assert "Only in silence" not in book_resp.text

        # CSV export filtered by search text q
        csv_resp = client.get(
            "/api/export/quotes?format=csv&q=silence",
            headers=headers,
        )
        assert csv_resp.status_code == 200
        assert csv_resp.headers["content-type"].startswith("text/csv")
        assert csv_resp.headers["cache-control"] == "private, no-store"
        assert csv_resp.headers["content-disposition"].endswith('.csv"')
        parsed_rows = list(csv.reader(io.StringIO(csv_resp.text)))
        assert tuple(parsed_rows[0]) == QUOTE_EXPORT_CSV_HEADERS
        assert len(parsed_rows) == 2
        assert parsed_rows[1][0] == "A Wizard of Earthsea"
        assert parsed_rows[1][2] == "Only in silence the word."
        assert parsed_rows[1][3] == "'=SUM(1,2) opening"
        assert parsed_rows[1][4] == "Ch. 1"
        assert parsed_rows[1][5] == "language, wonder"
        assert parsed_rows[1][6] == "archived"

        # Full-library CSV export remains backward-compatible with format_quotes_for_csv
        lib_resp = client.get("/api/export/library?format=csv", headers=headers)
        assert lib_resp.status_code == 200
        assert format_quotes_for_csv(
            [
                {
                    "quote_text": "Only in silence the word.",
                    "location_type": "chapter",
                    "location_value": "1",
                    "note": "Earthsea",
                }
            ]
        ) == "[Ch. 1] Only in silence the word. — Earthsea"


def test_export_quotes_returns_more_than_200_matching_quotes(database) -> None:
    headers = authenticated_headers()
    read_id = _insert_read("Collected Aphorisms", "Various")
    total_quotes = 215
    with transaction() as con:
        con.executemany(
            "INSERT INTO book_quotes "
            "(read_id, quote_text, note, tags, review_state, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    read_id,
                    f"Quote number {idx:03d} about resilience.",
                    "",
                    json.dumps(["resilience"]),
                    "active",
                    f"2026-04-01 00:{idx // 60:02d}:{idx % 60:02d}",
                    f"2026-04-01 00:{idx // 60:02d}:{idx % 60:02d}",
                )
                for idx in range(total_quotes)
            ],
        )

    with TestClient(app) as client:
        # Search endpoint caps at 200
        search_resp = client.get("/api/quotes?limit=200", headers=headers)
        assert search_resp.status_code == 200
        assert search_resp.json()["total"] == total_quotes
        assert len(search_resp.json()["quotes"]) == 200

        # Export endpoints return all 215 quotes
        csv_resp = client.get("/api/export/quotes?format=csv&tag=resilience", headers=headers)
        assert csv_resp.status_code == 200
        rows = list(csv.reader(io.StringIO(csv_resp.text)))
        assert len(rows) == total_quotes + 1

        md_resp = client.get("/api/export/quotes?format=markdown&tag=resilience", headers=headers)
        assert md_resp.status_code == 200
        assert md_resp.text.count("> Quote number ") == total_quotes


def test_export_quotes_validates_format_and_filter_parameters(database) -> None:
    headers = authenticated_headers()
    oversized_tag = "a" * (MAX_BOOK_QUOTE_TAG_LENGTH + 1)

    with TestClient(app) as client:
        for query in (
            "format=xml",
            "format=json",
            "format=md",
            "format=markdown&read_id=0",
            "format=markdown&read_id=-5",
            "format=markdown&read_id=abc",
            "format=csv&review_state=bogus",
            f"format=csv&tag={oversized_tag}",
        ):
            resp = client.get(f"/api/export/quotes?{query}", headers=headers)
            assert resp.status_code == 400, f"Expected 400 for {query}, got {resp.status_code}"
            assert resp.json().get("detail")

        # Shared validation also rejects oversized tag on GET /api/quotes
        search_resp = client.get(f"/api/quotes?tag={oversized_tag}", headers=headers)
        assert search_resp.status_code == 400
