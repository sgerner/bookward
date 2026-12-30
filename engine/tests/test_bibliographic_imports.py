"""Tests for stdlib BibTeX (.bib) and RIS (.ris) import parsing, preview, and commit."""

from __future__ import annotations

import json
from pathlib import Path

from auth_helpers import authenticated_headers
from fastapi.testclient import TestClient
import pytest

from afterword_engine import evaluation, learning
from afterword_engine.bibliographic_import import (
    BIBTEX_SOURCE,
    RIS_SOURCE,
    detect_bibliographic_format,
    parse_bibtex_rows,
    parse_ris_rows,
)
from afterword_engine.config import settings
from afterword_engine.database import initialize, row, rows
from afterword_engine.ingestion import (
    SUPPORTED_IMPORT_FORMATS_ERROR,
    import_csv,
    preview_csv,
)
from afterword_engine.main import app
from afterword_engine import profiles


@pytest.fixture()
def database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    db_path = tmp_path / "test_bibliographic_imports.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    monkeypatch.setattr(settings, "backup_dir", "")
    initialize(seed_demo=False)
    profiles.initialize_auth()
    return db_path


def test_bibtex_parser_handles_entry_types_braces_quotes_multiline_comments_and_authors():
    bib_payload = """
% Leading comment about this Zotero export
@comment{This block should be ignored completely}
@preamble{"Some preamble"}
@string{pub_bloom = "Bloomsbury Publishing"}

@book{clarke2020piranesi,
  author = {Clarke, Susanna},
  title = {{Piranesi}},
  year = 2020,
  publisher = pub_bloom,
  isbn = {978-1-63557-563-7},
  language = {en},
  keywords = {fantasy, labyrinth; speculative fiction},
  note = {Atmospheric house of statues
    spanning multiple lines.}
}

@incollection{pratchett1990good,
  author = "Pratchett, Terry and Gaiman, Neil and {Good Omens Collective, Inc.}",
  title = "The {Good} Omens of {London}",
  translator = {Wilson, Emily and Mandel, Emily St. John},
  date = {1990-05-01},
  publisher = "Workman Publishing",
  langid = "english",
  abstract = "A humorous apocalyptic tale."
}

@article{borges1941babel,
  author = {Borges, Jorge Luis},
  title = {The Library of {Babel}},
  year = {1941},
  language = {Spanish},
  note = {Short story},
  abstract = {An infinite hexagonal library.}
}

@inbook{le_guin1969left,
  author = {Le Guin, Ursula K.},
  title = {The Left Hand of Darkness},
  year = {1969},
  isbn = {9780441478125}
}

@misc{anon2024untitled,
  author = {Someone, A.},
  year = {2024}
}
""".encode("utf-8")

    preview = preview_csv(bib_payload, filename="zotero_export.bib")
    assert preview["source"] == BIBTEX_SOURCE
    assert preview["total_rows"] == 5
    assert preview["ready_to_import"] == 4
    assert preview["skipped"] == 1
    assert preview["skip_reasons"][0]["reason"] == "Missing title"
    assert preview["tagged_books"] == 1
    assert preview["unique_tags"] == 3

    items_by_title = {item["title"]: item for item in preview["items"]}
    piranesi = items_by_title["Piranesi"]
    assert piranesi["author"] == "Susanna Clarke"
    assert piranesi["isbn"] == "9781635575637"
    assert piranesi["publication_year"] == 2020
    assert piranesi["publisher"] == "Bloomsbury Publishing"
    assert piranesi["original_language"] == "English"
    assert piranesi["tags"] == ["fantasy", "labyrinth", "speculative fiction"]

    good_omens = items_by_title["The Good Omens of London"]
    assert good_omens["author"] == "Terry Pratchett"
    assert good_omens["translator"] == "Emily Wilson, Emily St. John Mandel"
    assert good_omens["publication_year"] == 1990
    assert good_omens["publisher"] == "Workman Publishing"
    assert good_omens["original_language"] == "English"

    babel = items_by_title["The Library of Babel"]
    assert babel["author"] == "Jorge Luis Borges"
    assert babel["original_language"] == "Spanish"
    assert babel["publication_year"] == 1941


def test_ris_parser_handles_repeated_tags_aliases_multiline_and_crlf():
    ris_payload = (
        "TY  - BOOK\r\n"
        "T1  - Invisible Cities\r\n"
        "A1  - Calvino, Italo\r\n"
        "AU  - Eco, Umberto\r\n"
        "A2  - Weaver, William\r\n"
        "PY  - 1972/11/01/\r\n"
        "PB  - Giulio Einaudi Editore\r\n"
        "LA  - it\r\n"
        "SN  - 978-0-15-645380-6\r\n"
        "KW  - surrealism\r\n"
        "KW  - urban fiction\r\n"
        "N1  - Poetic dialogue between\r\n"
        "  Marco Polo and Kublai Khan.\r\n"
        "AB  - Imaginary cities described in brief vignettes.\r\n"
        "ER  - \r\n"
        "\r\n"
        "TY  - BOOK\r\n"
        "TI  - The Dispossessed\r\n"
        "AU  - Le Guin, Ursula K.\r\n"
        "Y1  - 1974\r\n"
        "PB  - Harper & Row\r\n"
        "SN  - 9780061054884\r\n"
        "ER  -\r\n"
    ).encode("utf-8")

    preview = preview_csv(ris_payload, filename="zotero.ris")
    assert preview["source"] == RIS_SOURCE
    assert preview["total_rows"] == 2
    assert preview["ready_to_import"] == 2
    assert preview["skipped"] == 0
    assert preview["tagged_books"] == 1
    assert preview["unique_tags"] == 2

    items_by_title = {item["title"]: item for item in preview["items"]}
    cities = items_by_title["Invisible Cities"]
    assert cities["author"] == "Italo Calvino"
    assert cities["translator"] == "William Weaver"
    assert cities["isbn"] == "9780156453806"
    assert cities["publication_year"] == 1972
    assert cities["publisher"] == "Giulio Einaudi Editore"
    assert cities["original_language"] == "Italian"
    assert cities["tags"] == ["surrealism", "urban fiction"]

    dispossessed = items_by_title["The Dispossessed"]
    assert dispossessed["author"] == "Ursula K. Le Guin"
    assert dispossessed["publication_year"] == 1974
    assert dispossessed["publisher"] == "Harper & Row"
    assert dispossessed["isbn"] == "9780061054884"


def test_round_trip_bookward_bibtex_and_ris_exports(database: Path):
    # Exact format emitted by formatBibtexLibrary in src/lib/citations.ts
    bookward_bib = (
        "@book{clarke2020piranesi,\n"
        "  author = {Clarke, Susanna},\n"
        "  title = {{Piranesi \\& the 100\\% \\{House\\}}},\n"
        "  year = {2020},\n"
        "  isbn = {9781635575637},\n"
        "  translator = {Jane Doe},\n"
        "  note = {Favorite read \\textbackslash{} 2020 \\textasciitilde{}100\\_pct \\textasciicircum{}1}\n"
        "}\n\n"
        "@book{pratchett1990good,\n"
        "  author = {Pratchett, Terry and Gaiman, Neil},\n"
        "  title = {{Good Omens}},\n"
        "  year = {1990},\n"
        "  isbn = {9780060853983}\n"
        "}\n"
    ).encode("utf-8")

    # Exact format emitted by formatRisLibrary in src/lib/citations.ts
    bookward_ris = (
        "TY  - BOOK\r\n"
        "TI  - Invisible Cities\r\n"
        "AU  - Calvino, Italo\r\n"
        "A2  - Weaver, William\r\n"
        "PY  - 1972\r\n"
        "SN  - 9780156453806\r\n"
        "N1  - Remarkable prose.\r\n"
        "ER  - \r\n"
    ).encode("utf-8")

    bib_res = import_csv(bookward_bib, include_diagnostics=True, filename="reading-list.bib")
    assert bib_res["source"] == BIBTEX_SOURCE
    assert bib_res["imported"] == 2

    ris_res = import_csv(bookward_ris, include_diagnostics=True, filename="reading-list.ris")
    assert ris_res["source"] == RIS_SOURCE
    assert ris_res["imported"] == 1

    imported_rows = {
        r["title"]: r
        for r in rows(
            "SELECT title, author, additional_authors, isbn, translator, review, source FROM reads"
        )
    }
    piranesi = imported_rows["Piranesi & the 100% {House}"]
    assert piranesi["author"] == "Susanna Clarke"
    assert piranesi["isbn"] == "9781635575637"
    assert piranesi["translator"] == "Jane Doe"
    assert piranesi["review"] == "Favorite read \\ 2020 ~100_pct ^1"
    assert piranesi["source"] == BIBTEX_SOURCE

    good_omens = imported_rows["Good Omens"]
    assert good_omens["author"] == "Terry Pratchett"
    assert good_omens["additional_authors"] == "Neil Gaiman"
    assert good_omens["isbn"] == "9780060853983"

    cities = imported_rows["Invisible Cities"]
    assert cities["author"] == "Italo Calvino"
    assert cities["translator"] == "William Weaver"
    assert cities["isbn"] == "9780156453806"
    assert cities["review"] == "Remarkable prose."
    assert cities["source"] == RIS_SOURCE


def test_api_preview_and_commit_bibtex_and_ris_with_duplicates_and_skips(database: Path):
    bib_payload = (
        "% Zotero export with a duplicate and an untitled entry\n"
        "@book{herbert1965dune,\n"
        "  author = {Herbert, Frank},\n"
        "  title = {{Dune}},\n"
        "  year = {1965},\n"
        "  publisher = {Chilton Books},\n"
        "  language = {English},\n"
        "  keywords = {sci-fi, desert},\n"
        "  note = {Classic science fiction.}\n"
        "}\n\n"
        "@book{herbert1965dune_dup,\n"
        "  author = {Frank Herbert},\n"
        "  title = {Dune},\n"
        "  isbn = {9780441172719},\n"
        "  keywords = {classic}\n"
        "}\n\n"
        "@book{missing_title_entry,\n"
        "  author = {Author, Missing Title}\n"
        "}\n"
    ).encode("utf-8")

    with TestClient(app, headers=authenticated_headers()) as client:
        before = row("SELECT COUNT(*) count FROM reads")["count"]
        preview_res = client.post(
            "/api/import/csv/preview",
            files={"file": ("references.bib", bib_payload, "application/x-bibtex")},
        )
        assert preview_res.status_code == 200, preview_res.text
        preview_body = preview_res.json()
        assert preview_body["source"] == BIBTEX_SOURCE
        assert preview_body["total_rows"] == 3
        assert preview_body["ready_to_import"] == 1
        assert preview_body["duplicates_merged"] == 1
        assert preview_body["skipped"] == 1
        assert preview_body["skip_reasons"][0]["reason"] == "Missing title"
        assert preview_body["duplicate_rows"][0]["title"] == "Dune"
        assert preview_body["unique_tags"] == 3
        assert preview_body["tagged_books"] == 1
        assert preview_body["items"][0]["isbn"] == "9780441172719"
        assert preview_body["items"][0]["publication_year"] == 1965
        assert preview_body["items"][0]["publisher"] == "Chilton Books"
        # Preview must be stateless
        assert row("SELECT COUNT(*) count FROM reads")["count"] == before

        commit_res = client.post(
            "/api/import/csv",
            files={"file": ("references.bib", bib_payload, "application/x-bibtex")},
        )
        assert commit_res.status_code == 200, commit_res.text
        commit_body = commit_res.json()
        assert commit_body["source"] == BIBTEX_SOURCE
        assert commit_body["imported"] == 1
        assert commit_body["duplicates_merged"] == 1
        assert commit_body["skipped"] == 1

    saved = row(
        "SELECT title, author, isbn, original_language, tags, review, source FROM reads WHERE title = 'Dune'"
    )
    assert saved is not None
    assert saved["author"] == "Frank Herbert"
    assert saved["isbn"] == "9780441172719"
    assert saved["original_language"] == "English"
    assert set(json.loads(saved["tags"])) == {"sci-fi", "desert", "classic"}
    assert saved["review"] == "Classic science fiction."
    assert saved["source"] == BIBTEX_SOURCE


def test_content_detection_without_extension_and_csv_regression_safety():
    # Plain .txt filename containing RIS is auto-detected by content structure
    ris_bytes = b"TY  - BOOK\nTI  - Piranesi\nAU  - Clarke, Susanna\nER  - \n"
    ris_preview = preview_csv(ris_bytes, filename="export.txt")
    assert ris_preview["source"] == RIS_SOURCE
    assert ris_preview["ready_to_import"] == 1

    # CSV containing '@' email addresses is NOT misclassified as BibTeX
    csv_with_at = (
        "Title,Author,Notes\n"
        "Dune,Frank Herbert,Recommended by reader@example.com\n"
    ).encode("utf-8")
    csv_preview = preview_csv(csv_with_at, filename="books.csv")
    assert csv_preview["source"] == "custom_csv"
    assert csv_preview["ready_to_import"] == 1

    # Invalid file raises SUPPORTED_IMPORT_FORMATS_ERROR mentioning BibTeX and RIS
    assert "BibTeX" in SUPPORTED_IMPORT_FORMATS_ERROR
    assert "RIS" in SUPPORTED_IMPORT_FORMATS_ERROR
    with pytest.raises(ValueError, match="BibTeX"):
        preview_csv(b"not a valid bibliography or csv at all\n", filename="broken.bib")
    assert detect_bibliographic_format("just plain text without entries", filename="broken.ris") is None


def test_bibliographic_limits_and_historical_source_registration():
    # 10 MB payload limit still enforced
    oversized = b"@book{k, title={A}, author={B}}\n" * 400_000
    assert len(oversized) > 10_000_000
    with pytest.raises(ValueError, match="10 MB"):
        preview_csv(oversized, filename="huge.bib")

    # 20,000-book limit enforced for both BibTeX and RIS
    with pytest.raises(ValueError, match="20,000-book limit"):
        parse_bibtex_rows("@book{k, title={A}, author={B}}\n" * 5, max_entries=3)
    with pytest.raises(ValueError, match="20,000-book limit"):
        parse_ris_rows("TY  - BOOK\nTI  - A\nAU  - B\nER  - \n" * 5, max_entries=3)

    # Historical read sources include bibtex and ris
    assert BIBTEX_SOURCE in evaluation.HISTORICAL_READ_SOURCES
    assert RIS_SOURCE in evaluation.HISTORICAL_READ_SOURCES
    assert BIBTEX_SOURCE in learning.HISTORICAL_READ_SOURCES
    assert RIS_SOURCE in learning.HISTORICAL_READ_SOURCES
