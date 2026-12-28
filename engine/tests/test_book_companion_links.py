from __future__ import annotations

import io
import json
import zipfile

import pytest
from fastapi.testclient import TestClient

from auth_helpers import authenticated_headers

from afterword_engine.book_companion_links import (
    MAX_COMPANION_LINK_NOTE_LENGTH,
    MAX_COMPANION_LINK_TITLE_LENGTH,
    MAX_COMPANION_LINK_URL_LENGTH,
    companion_link_dedupe_key,
    create_book_companion_link,
    list_book_companion_links,
    normalize_companion_link_note,
    normalize_companion_link_title,
    normalize_companion_link_url,
)
from afterword_engine.book_link_transfers import transfer_book_links_in_connection
from afterword_engine.database import (
    BOOK_COMPANION_LINKS_MIGRATION_VERSION,
    CANDIDATE_USER_LINK_RETENTION_REFS,
    connect,
    initialize,
    transaction,
)
from afterword_engine.library_export import (
    build_library_export_payload,
    export_library_markdown_zip,
)
from afterword_engine.main import app
from afterword_engine.reading_history_duplicates import merge_reading_history_entries


@pytest.fixture
def database():
    initialize(seed_demo=False)


def _insert_candidate(
    *, title: str = "Piranesi", author: str = "Susanna Clarke", status: str = "saved"
) -> int:
    with transaction() as con:
        cur = con.execute(
            "INSERT INTO candidates (title, author, status, normalized_key) "
            "VALUES (?, ?, ?, ?)",
            (title, author, status, f"{title.lower()}::{author.lower()}"),
        )
        assert cur.lastrowid is not None
        return int(cur.lastrowid)


def _insert_read(
    *, title: str = "Piranesi", author: str = "Susanna Clarke", rating: float = 5.0
) -> int:
    with transaction() as con:
        cur = con.execute(
            "INSERT INTO reads (title, author, rating, source) VALUES (?, ?, ?, 'manual')",
            (title, author, rating),
        )
        assert cur.lastrowid is not None
        return int(cur.lastrowid)


def test_companion_links_schema_migration_and_orphan_trigger(database) -> None:
    assert BOOK_COMPANION_LINKS_MIGRATION_VERSION == 103
    assert ("book_companion_links", "candidate_id") in CANDIDATE_USER_LINK_RETENTION_REFS

    cand_id = _insert_candidate()
    with transaction() as con:
        created = create_book_companion_link(
            con,
            candidate_id=cand_id,
            title="Author Interview",
            url="https://example.com/piranesi-interview",
            note="Discusses the House imagery.",
        )
        assert created["candidate_id"] == cand_id
        assert created["read_id"] is None

    with transaction() as con:
        con.execute("DELETE FROM candidates WHERE id = ?", (cand_id,))

    with connect() as con:
        remaining = con.execute("SELECT COUNT(*) FROM book_companion_links").fetchone()
        assert remaining is not None
        assert int(remaining[0]) == 0


def test_companion_link_validation_and_dedupe_key() -> None:
    assert normalize_companion_link_title("  Reading   Guide  ") == "Reading Guide"
    assert (
        normalize_companion_link_url("  https://example.com/guide  ")
        == "https://example.com/guide"
    )
    assert normalize_companion_link_url("http://example.org:8080/a?b=1") == (
        "http://example.org:8080/a?b=1"
    )
    assert normalize_companion_link_note(None) == ""
    assert normalize_companion_link_note("  Great   notes  ") == "Great notes"

    assert companion_link_dedupe_key(
        "HTTPS://Example.COM:443/guide/"
    ) == companion_link_dedupe_key("https://example.com/guide")
    assert companion_link_dedupe_key(
        "http://example.com:80/"
    ) == companion_link_dedupe_key("http://example.com")

    for bad_url in (
        "",
        "   ",
        "javascript:alert(1)",
        "JAVASCRIPT:alert(1)",
        "data:text/html,<script>alert(1)</script>",
        "file:///etc/passwd",
        "ftp://example.com/book.pdf",
        "https://",
        "http:///no-host",
        "https://example.com/with space",
        "not-a-url",
    ):
        with pytest.raises(ValueError):
            normalize_companion_link_url(bad_url)

    with pytest.raises(ValueError):
        normalize_companion_link_title("")
    with pytest.raises(ValueError):
        normalize_companion_link_title("x" * (MAX_COMPANION_LINK_TITLE_LENGTH + 1))
    with pytest.raises(ValueError):
        normalize_companion_link_url(
            "https://example.com/" + ("a" * MAX_COMPANION_LINK_URL_LENGTH)
        )
    with pytest.raises(ValueError):
        normalize_companion_link_note("n" * (MAX_COMPANION_LINK_NOTE_LENGTH + 1))


def test_candidate_and_read_companion_links_rest_crud(database) -> None:
    cand_id = _insert_candidate(title="The Left Hand of Darkness", author="Ursula K. Le Guin")
    read_id = _insert_read(title="The Dispossessed", author="Ursula K. Le Guin")

    client = TestClient(app)
    headers = authenticated_headers()

    for base_url, expected_owner_key in (
        (f"/api/recommendations/{cand_id}/companion-links", "candidate_id"),
        (f"/api/reading-history/{read_id}/companion-links", "read_id"),
    ):
        empty = client.get(base_url, headers=headers)
        assert empty.status_code == 200
        assert empty.json()["companion_links"] == []

        # Reject dangerous schemes and invalid payloads
        for bad_payload in (
            {"title": "XSS", "url": "javascript:alert(1)"},
            {"title": "Data URI", "url": "data:text/html,hello"},
            {"title": "", "url": "https://example.com/valid"},
            {"title": "No host", "url": "https://"},
        ):
            bad_res = client.post(base_url, json=bad_payload, headers=headers)
            assert bad_res.status_code == 400, bad_payload

        # Create
        created_res = client.post(
            base_url,
            json={
                "title": "Study Guide",
                "url": "https://example.com/study-guide/",
                "note": "Chapter discussion prompts.",
            },
            headers=headers,
        )
        assert created_res.status_code == 200
        created_body = created_res.json()
        link = created_body["companion_link"]
        assert link["title"] == "Study Guide"
        assert link["url"] == "https://example.com/study-guide/"
        assert link["note"] == "Chapter discussion prompts."
        assert link[expected_owner_key] is not None
        assert len(created_body["companion_links"]) == 1

        # Deduplicate normalized URL on create
        dup_res = client.post(
            base_url,
            json={
                "title": "Duplicate Study Guide",
                "url": "HTTPS://EXAMPLE.COM:443/study-guide",
                "note": "Should return existing row.",
            },
            headers=headers,
        )
        assert dup_res.status_code == 200
        assert dup_res.json()["companion_link"]["id"] == link["id"]
        assert len(dup_res.json()["companion_links"]) == 1

        # Add a second link
        second_res = client.post(
            base_url,
            json={
                "title": "Podcast Episode",
                "url": "https://example.org/podcast",
            },
            headers=headers,
        )
        assert second_res.status_code == 200
        second_link = second_res.json()["companion_link"]
        assert len(second_res.json()["companion_links"]) == 2

        # PATCH validation: reject non-http scheme and duplicate URL collision
        bad_patch = client.patch(
            f"{base_url}/{link['id']}",
            json={"url": "javascript:void(0)"},
            headers=headers,
        )
        assert bad_patch.status_code == 400

        collision_patch = client.patch(
            f"{base_url}/{second_link['id']}",
            json={"url": "https://example.com/study-guide"},
            headers=headers,
        )
        assert collision_patch.status_code == 400

        # PATCH update title and note
        patched_res = client.patch(
            f"{base_url}/{link['id']}",
            json={
                "title": "Updated Study Guide",
                "note": "Updated chapter notes.",
            },
            headers=headers,
        )
        assert patched_res.status_code == 200
        patched = patched_res.json()["companion_link"]
        assert patched["title"] == "Updated Study Guide"
        assert patched["note"] == "Updated chapter notes."
        assert patched["url"] == "https://example.com/study-guide/"

        # Verify list endpoints hydrate companion_links directly on items
        if expected_owner_key == "read_id":
            list_res = client.get("/api/reading-history", headers=headers)
            assert list_res.status_code == 200
            matched = [item for item in list_res.json() if item["id"] == read_id]
            assert len(matched) == 1
            assert [item["id"] for item in matched[0]["companion_links"]] == [
                link["id"],
                second_link["id"],
            ]
        else:
            list_res = client.get("/api/recommendations", headers=headers)
            assert list_res.status_code == 200
            matched = [item for item in list_res.json() if item["id"] == cand_id]
            assert len(matched) == 1
            assert [item["id"] for item in matched[0]["companion_links"]] == [
                link["id"],
                second_link["id"],
            ]

        # DELETE
        del_res = client.delete(f"{base_url}/{link['id']}", headers=headers)
        assert del_res.status_code == 200
        assert del_res.json()["deleted_id"] == link["id"]
        assert [item["id"] for item in del_res.json()["companion_links"]] == [
            second_link["id"]
        ]

        # Deleting missing link returns 404
        missing_del = client.delete(f"{base_url}/{link['id']}", headers=headers)
        assert missing_del.status_code == 404


def test_companion_links_transfer_between_candidate_and_read_deduplicates(
    database,
) -> None:
    cand_id = _insert_candidate(title="Dune", author="Frank Herbert", status="saved")
    read_id = _insert_read(title="Dune", author="Frank Herbert", rating=5.0)

    with transaction() as con:
        create_book_companion_link(
            con,
            candidate_id=cand_id,
            title="Glossary (Candidate)",
            url="HTTPS://Example.COM/dune-glossary/",
            note="Candidate copy",
        )
        create_book_companion_link(
            con,
            candidate_id=cand_id,
            title="Map of Arrakis",
            url="https://example.com/arrakis-map",
            note="Geography reference",
        )
        create_book_companion_link(
            con,
            read_id=read_id,
            title="Glossary (Read)",
            url="https://example.com/dune-glossary",
            note="Existing read copy",
        )

    with transaction() as con:
        summary = transfer_book_links_in_connection(
            con,
            source_kind="candidate",
            source_id=cand_id,
            target_kind="read",
            target_id=read_id,
        )
        assert summary["book_companion_links"] == 1
        read_links = list_book_companion_links(con, read_id=read_id)
        cand_links = list_book_companion_links(con, candidate_id=cand_id)

    assert cand_links == []
    assert [link["title"] for link in read_links] == [
        "Map of Arrakis",
        "Glossary (Read)",
    ]

    # Transfer back from read to candidate
    with transaction() as con:
        back_summary = transfer_book_links_in_connection(
            con,
            source_kind="read",
            source_id=read_id,
            target_kind="candidate",
            target_id=cand_id,
        )
        assert back_summary["book_companion_links"] == 2
        assert list_book_companion_links(con, read_id=read_id) == []
        restored_links = list_book_companion_links(con, candidate_id=cand_id)
        assert len(restored_links) == 2


def test_duplicate_read_merge_reparents_and_deduplicates_companion_links(
    database,
) -> None:
    keeper_id = _insert_read(title="Hyperion", author="Dan Simmons", rating=5.0)
    absorbed_id = _insert_read(title="Hyperion (Edition 2)", author="Dan Simmons", rating=4.5)

    with transaction() as con:
        create_book_companion_link(
            con,
            read_id=keeper_id,
            title="Keats Poems",
            url="https://example.com/keats",
            note="Reference poems",
        )
        create_book_companion_link(
            con,
            read_id=absorbed_id,
            title="Keats Poems Dup",
            url="HTTPS://example.com:443/keats/",
            note="Duplicate URL",
        )
        create_book_companion_link(
            con,
            read_id=absorbed_id,
            title="Pilgrim Timeline",
            url="https://example.com/hyperion-timeline",
            note="Chronology",
        )

    with transaction() as con:
        merge_reading_history_entries(
            con, keeper_id=keeper_id, absorbed_ids=[absorbed_id]
        )

    with connect() as con:
        merged_links = list_book_companion_links(con, read_id=keeper_id)
    assert [link["url"] for link in merged_links] == [
        "https://example.com/keats",
        "https://example.com/hyperion-timeline",
    ]


def test_library_export_json_and_markdown_include_companion_links(database) -> None:
    cand_id = _insert_candidate(title="Babel", author="R. F. Kuang", status="saved")
    read_id = _insert_read(title="Jonathan Strange & Mr Norrell", author="Susanna Clarke")

    with transaction() as con:
        create_book_companion_link(
            con,
            candidate_id=cand_id,
            title="Etymology Notes",
            url="https://example.com/babel-etymology",
            note="Silver-working translation guide.",
        )
        create_book_companion_link(
            con,
            read_id=read_id,
            title="Footnotes Index",
            url="https://example.com/strange-norrell-footnotes",
            note="Annotated index of fictional citations.",
        )

    payload = build_library_export_payload()
    assert len(payload["reads"]) == 1
    assert payload["reads"][0]["companion_links"] == [
        {
            "title": "Footnotes Index",
            "url": "https://example.com/strange-norrell-footnotes",
            "note": "Annotated index of fictional citations.",
        }
    ]
    assert len(payload["shortlist"]) == 1
    assert payload["shortlist"][0]["companion_links"] == [
        {
            "title": "Etymology Notes",
            "url": "https://example.com/babel-etymology",
            "note": "Silver-working translation guide.",
        }
    ]

    zip_bytes = export_library_markdown_zip(payload)
    with zipfile.ZipFile(io.BytesIO(zip_bytes), mode="r") as zf:
        names = zf.namelist()
        read_md_name = next(n for n in names if n.startswith("reads/"))
        shortlist_md_name = next(n for n in names if n.startswith("shortlist/"))
        read_md = zf.read(read_md_name).decode("utf-8")
        shortlist_md = zf.read(shortlist_md_name).decode("utf-8")

    assert "## Companion Links" in read_md
    assert (
        "- [Footnotes Index](https://example.com/strange-norrell-footnotes)"
        " — Annotated index of fictional citations."
    ) in read_md
    assert "## Companion Links" in shortlist_md
    assert (
        "- [Etymology Notes](https://example.com/babel-etymology)"
        " — Silver-working translation guide."
    ) in shortlist_md
    # Ensure payload is JSON-serializable without error
    assert json.loads(json.dumps(payload))["reads"][0]["companion_links"][0]["title"] == (
        "Footnotes Index"
    )
