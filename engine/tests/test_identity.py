import asyncio
import hashlib
import json
import sqlite3

import pytest

from afterword_engine import database as db_module
from afterword_engine.config import settings
from afterword_engine.database import initialize, transaction
from afterword_engine.digest import _candidate_rows
from afterword_engine.identity import (
    ReadIdentityIndex,
    book_catalog_title_identity_key,
    book_identity,
    book_identity_match_index,
    book_identity_matches,
    book_openlibrary_work_id,
    book_row_identity_match_keys,
    normalize_key,
    read_metadata_identity_hash,
)
from afterword_engine.main import recommendation_list
from afterword_engine.scoring import score_all


@pytest.fixture()
def database(tmp_path):
    settings.db = str(tmp_path / "identity.db")
    initialize()
    return settings.db


def add_candidate(title, author, status="recommended", score=90):
    with transaction() as con:
        return con.execute(
            "INSERT INTO candidates(title,author,score,status,normalized_key,source_id) "
            "VALUES(?,?,?,?,?,(SELECT id FROM sources WHERE url='builtin://upcoming'))",
            (title, author, score, status, f"{title} {author} {status}"),
        ).lastrowid


def test_identity_is_conservative_and_handles_audio_metadata():
    assert book_identity("Yellowface", "R.F. Kuang") == book_identity("Yellowface", "R. F. Kuang")
    assert book_identity("Dune Book 2", "Author") != book_identity("Dune", "Author")
    assert book_identity("Tales (Series, #1-3)", "Author") != book_identity("Tales", "Author")
    assert book_identity("Tales (Notebook 1)", "Author") != book_identity("Tales", "Author")
    assert book_identity("The Fifth Season", "N. K. Jemisin") == book_identity("The Fifth Season", "N K Jemisin")
    assert book_identity("The Expanse: Books, Book 1 (Unabridged)", "James Corey") == book_identity("The Expanse", "James Corey")
    assert book_identity("Book 1", "Author") != book_identity("Book 2", "Author")
    assert book_identity("MaddAddam (MaddAddam, #1)", "Margaret Atwood") == book_identity("MaddAddam", "Margaret Atwood")
    assert book_identity("Collected Tales (Books 1-3)", "Author") != book_identity("Collected Tales", "Author")
    assert book_identity("Dune 2", "Author") != book_identity("Dune", "Author")
    assert book_identity("Same Title", "Author A") != book_identity("Same Title", "Author B")


def test_catalog_title_identity_only_removes_known_format_and_series_suffixes():
    assert book_catalog_title_identity_key("Dune (Unabridged)") == book_catalog_title_identity_key("Dune")
    assert book_catalog_title_identity_key("Ninth House (Alex Stern, Book 1)") == book_catalog_title_identity_key("Ninth House")
    assert book_catalog_title_identity_key("Dune: Messiah") != book_catalog_title_identity_key("Dune")


def test_identity_matching_handles_catalog_author_suffixes_and_subtitles():
    assert book_identity_matches(
        "Slaughterhouse-Five",
        "Kurt Vonnegut",
        "Slaughterhouse-Five",
        "Kurt Vonnegut Jr.",
    )
    assert book_identity_matches(
        "The Rise and Fall of the Third Reich",
        "William L. Shirer",
        "The Rise and Fall of the Third Reich: A History of Nazi Germany",
        "William L. Shirer",
    )
    assert book_identity_matches(
        "The Dispossessed",
        "Ursula K. Le Guin",
        "The Dispossessed: An Ambiguous Utopia",
        "Ursula K. Le Guin",
    )
    assert book_identity_matches(
        "Biological War",
        "Annie Jacobsen",
        "Biological War: A Scenario",
        "Annie Jacobsen",
    )
    assert not book_identity_matches("Dune", "Frank Herbert", "Dune: Messiah", "Frank Herbert")
    assert not book_identity_matches(
        "The Hunger Games",
        "Suzanne Collins",
        "The Hunger Games: Catching Fire",
        "Suzanne Collins",
    )
    assert not book_identity_matches(
        "The Lord of the Rings",
        "J. R. R. Tolkien",
        "The Lord of the Rings: The Two Towers",
        "J. R. R. Tolkien",
    )


def test_identity_index_matches_isbn_editions_and_provider_scoped_work_ids():
    reads = [
        {
            "title": "Unreasonable Hospitality",
            "author": "Will Guidara",
            "isbn": "0593418573",
        },
        {
            "title": "The Lost City",
            "author": "A. Reader",
            "work_id": "/works/OL123456W",
            "work_id_provider": "openlibrary",
        },
    ]
    read_keys = book_identity_match_index(reads)

    assert book_row_identity_match_keys(
        {
            "title": "Hospitality: A New Approach",
            "author": "Different Catalog Author",
            "isbn13": "9780593418574",
        }
    ) & read_keys
    assert book_row_identity_match_keys(
        {
            "title": "The Lost City: A Novel",
            "author": "Someone Else",
            "quality_work_id": "OL123456W",
            "quality_provider": "openlibrary",
        }
    ) & read_keys
    assert not book_row_identity_match_keys(
        {
            "title": "The Lost City: A Novel",
            "author": "Someone Else",
            "quality_work_id": "OL123456W",
            "quality_provider": "google_books",
        }
    ) & read_keys
    assert not book_row_identity_match_keys(
        {
            "title": "An unrelated candidate",
            "author": "Another Author",
            "isbn13": "9780593418573",
            "work_id": "OL123456W",
        }
    ) & read_keys

    apple_keys = book_identity_match_index(
        [
            {
                "title": "A Quiet Harbor",
                "author": "Nora Bell",
                "quality_work_id": "",
                "quality_provider": "apple_books",
                "quality_provider_id": "1729854123",
            }
        ]
    )
    assert book_row_identity_match_keys(
        {
            "title": "A Quiet Harbor: Collector's Edition",
            "author": "Nora Bell",
            "quality_work_id": "",
            "quality_provider": "apple_books",
            "quality_provider_id": "1729854123",
        }
    ) & apple_keys
    assert book_row_identity_match_keys(
        {
            "title": "A Quiet Harbor: Collector's Edition",
            "author": "Nora Bell",
            "quality_work_id": "1729854123",
            "quality_provider": "apple_books",
        }
    ) & apple_keys
    assert not book_row_identity_match_keys(
        {
            "title": "Different Book",
            "author": "Someone Else",
            "quality_work_id": "1729854123",
            "quality_provider": "google_books",
        }
    ) & apple_keys
    assert not book_row_identity_match_keys(
        {
            "title": "Different Book",
            "author": "Someone Else",
            "quality_work_id": "",
            "quality_provider": "google_books",
            "quality_provider_id": "1729854123",
        }
    ) & apple_keys
    assert not book_row_identity_match_keys(
        {
            "title": "Different Book",
            "author": "Someone Else",
            "provider": "apple_books",
            "provider_id": "1729854123",
        }
    ) & apple_keys
    assert not book_row_identity_match_keys(
        {
            "title": "Different Book",
            "author": "Someone Else",
            "provider_id": "1729854123",
        }
    ) & apple_keys
    assert (
        book_openlibrary_work_id(
            {
                "quality_work_id": "1729854123",
                "quality_provider": "apple_books",
                "quality_provider_id": "1729854123",
            }
        )
        == ""
    )


def test_recommendation_and_digest_hide_unrated_reads_but_keep_saved(database):
    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected'")
    add_candidate("Already Read", "Writer", score=100)
    add_candidate("Already Read", "Writer", status="saved", score=80)
    add_candidate("Already Read", "Writer", status="imported", score=70)
    add_candidate("Slaughterhouse-Five", "Kurt Vonnegut", score=95)
    add_candidate("The Rise and Fall of the Third Reich", "William L. Shirer", score=94)
    add_candidate("New Book", "Writer", score=90)
    # A read imported after scoring/candidate ingestion is hidden immediately.
    with transaction() as con:
        con.execute("INSERT INTO reads(title,author,rating,source) VALUES('Already Read','Writer',NULL,'test')")
        con.execute("INSERT INTO reads(title,author,rating,source) VALUES('Slaughterhouse-Five','Kurt Vonnegut Jr.',5,'test')")
        con.execute("INSERT INTO reads(title,author,rating,source) VALUES('The Rise and Fall of the Third Reich: A History of Nazi Germany','William L. Shirer',4,'test')")

    visible = recommendation_list(limit=1)
    assert [(item["title"], item["status"]) for item in visible] == [("New Book", "recommended")]
    visible_all = recommendation_list()
    assert {(item["title"], item["status"]) for item in visible_all if item["title"] == "Already Read"} == {
        ("Already Read", "saved")
    }
    digest = _candidate_rows({"minimum_score": 0, "maximum_books": 1, "only_new": False})
    assert "Already Read" not in {item["title"] for item in digest}
    assert "New Book" in {item["title"] for item in digest}


def test_digest_excludes_shortlisted_work_and_duplicate_recommendations(database):
    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected'")
    add_candidate("Saved Work", "Writer", status="saved", score=60)
    shortlisted_alias = add_candidate("Saved Work (Unabridged)", "Writer", score=100)
    best_duplicate = add_candidate("New Work", "Writer", score=95)
    lower_duplicate = add_candidate("New Work (Unabridged)", "Writer", score=90)
    unique = add_candidate("Another Work", "Writer", score=85)

    selected = _candidate_rows({"minimum_score": 0, "maximum_books": 20, "only_new": False})
    selected_ids = [item["id"] for item in selected]

    assert shortlisted_alias not in selected_ids
    assert best_duplicate in selected_ids
    assert lower_duplicate not in selected_ids
    assert unique in selected_ids


def test_recommendation_filter_uses_only_current_provider_consistent_read_work_ids(database):
    work_ids = {
        "fresh": "/works/OL111W",
        "stale": "/works/OL222W",
        "provider_mismatch": "/works/OL333W",
    }
    read_ids = {}
    with transaction() as con:
        read_ids["fresh"] = con.execute(
            "INSERT INTO reads(title,author,rating,isbn,source) VALUES(?,?,NULL,?,'test')",
            ("Northern Lights", "Philip Pullman", "9781407130221"),
        ).lastrowid
        read_ids["stale"] = con.execute(
            "INSERT INTO reads(title,author,rating,isbn,source) VALUES(?,?,NULL,?,'test')",
            ("Stale Source Title", "S. Writer", "9780307474278"),
        ).lastrowid
        read_ids["provider_mismatch"] = con.execute(
            "INSERT INTO reads(title,author,rating,isbn,source) VALUES(?,?,NULL,?,'test')",
            ("Provider Source Title", "P. Writer", "9780439023528"),
        ).lastrowid
        for key, read_id in read_ids.items():
            read = dict(con.execute("SELECT * FROM reads WHERE id=?", (read_id,)).fetchone())
            provider = "google_books" if key == "provider_mismatch" else "openlibrary"
            provider_id = "volume:wrong-provider" if key == "provider_mismatch" else work_ids[key]
            identity_hash = (
                "stale-identity-hash"
                if key == "stale"
                else read_metadata_identity_hash(read)
            )
            con.execute(
                "INSERT INTO read_metadata(read_id,verified_work_id,identity_provider,"
                "identity_provider_id,identity_hash) VALUES(?,?,?,?,?)",
                (read_id, work_ids[key], provider, provider_id, identity_hash),
            )

    candidate_ids = {
        "fresh": add_candidate("The Golden Compass", "Philip Pullman"),
        "stale": add_candidate("Stale Catalog Alias", "S. Writer"),
        "provider_mismatch": add_candidate("Provider Catalog Alias", "P. Writer"),
    }
    with transaction() as con:
        for key, candidate_id in candidate_ids.items():
            con.execute(
                "UPDATE candidate_quality SET provider='openlibrary',work_id=? "
                "WHERE candidate_id=?",
                (work_ids[key], candidate_id),
            )

    visible_ids = {item["id"] for item in recommendation_list(limit=None)}
    assert candidate_ids["fresh"] not in visible_ids
    assert candidate_ids["stale"] in visible_ids
    assert candidate_ids["provider_mismatch"] in visible_ids


def test_read_metadata_alias_does_not_replace_a_conflicting_raw_work_id(database):
    raw_work_id = "/works/OL444W"
    metadata_work_id = "/works/OL445W"
    with transaction() as con:
        read_id = con.execute(
            "INSERT INTO reads(title,author,rating,isbn,source,openlibrary_work_id) "
            "VALUES('Known Work','K. Writer',NULL,'9780307474278','test',?)",
            (raw_work_id,),
        ).lastrowid
        read = dict(con.execute("SELECT * FROM reads WHERE id=?", (read_id,)).fetchone())
        con.execute(
            "INSERT INTO read_metadata(read_id,verified_work_id,identity_provider,"
            "identity_provider_id,identity_hash) VALUES(?,?,?,?,?)",
            (
                read_id,
                metadata_work_id,
                "openlibrary",
                metadata_work_id,
                read_metadata_identity_hash(read),
            ),
        )

    candidate_id = add_candidate("Conflicting Metadata Alias", "Different Author")
    with transaction() as con:
        con.execute(
            "UPDATE candidate_quality SET provider='openlibrary',work_id=? WHERE candidate_id=?",
            (metadata_work_id, candidate_id),
        )

    assert candidate_id in {item["id"] for item in recommendation_list(limit=None)}
    raw_candidate_id = add_candidate("Raw Work Alias", "Different Author")
    with transaction() as con:
        con.execute(
            "UPDATE candidate_quality SET provider='openlibrary',work_id=? WHERE candidate_id=?",
            (raw_work_id, raw_candidate_id),
        )
    assert raw_candidate_id not in {item["id"] for item in recommendation_list(limit=None)}


def test_recommendations_hide_recommended_duplicate_of_imported_work(database):
    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected'")
    recommended_id = add_candidate("Whistler", "Ann Patchett", score=90)
    imported_id = add_candidate("Whistler", "Ann Patchett", status="imported", score=80)

    visible = recommendation_list(limit=None)

    assert recommended_id not in {item["id"] for item in visible}
    assert imported_id not in {item["id"] for item in visible}


def test_recommendations_use_title_fallback_for_reads_without_an_author(database):
    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected'")
        con.execute(
            "INSERT INTO reads(title,author,source) VALUES(?,?,?)",
            ("The Unnamed Book", "Unknown author", "test"),
        )
    candidate_id = add_candidate("The Unnamed Book", "A Cataloged Writer")
    with transaction() as con:
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted' WHERE candidate_id=?",
            (candidate_id,),
        )

    visible_ids = {item["id"] for item in recommendation_list(status="recommended", limit=None)}

    assert candidate_id not in visible_ids


def test_recommendations_deduplicate_edition_title_variants(database):
    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected'")
    first_edition = add_candidate("The Lost City: A Novel", "A. Writer", score=100)
    duplicate_edition = add_candidate("The Lost City", "A. Writer", score=90)
    different_author = add_candidate("The Lost City", "Another Writer", score=80)
    with transaction() as con:
        con.executemany(
            "UPDATE candidate_quality SET quality_status='accepted' WHERE candidate_id=?",
            [(first_edition,), (duplicate_edition,), (different_author,)],
        )

    visible_ids = {item["id"] for item in recommendation_list(status="recommended", limit=None)}

    assert visible_ids == {first_edition, different_author}


def test_discovery_never_returns_the_three_read_book_identity_variants(database):
    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected'")

    unreasonable_id = add_candidate(
        "Unreasonable Hospitality: The Remarkable Power of Giving People More Than They Expect",
        "Unknown author",
        score=100,
    )
    dispossessed_id = add_candidate(
        "The Dispossessed",
        "Ursula K. Le Guin",
        score=99,
    )
    biological_war_id = add_candidate(
        "Biological War",
        "Annie Jacobsen",
        score=98,
    )
    fresh_id = add_candidate("A Different Book", "Another Writer", score=90)
    with transaction() as con:
        con.execute(
            "UPDATE candidates SET isbn13=? WHERE id=?",
            ("9780593418574", unreasonable_id),
        )
        con.execute(
            "INSERT INTO reads(title,author,isbn,source) VALUES(?,?,?,?)",
            (
                "Unreasonable Hospitality",
                "Will Guidara",
                "0593418573",
                "goodreads_csv",
            ),
        )
        con.execute(
            "INSERT INTO reads(title,author,source) VALUES(?,?,?)",
            (
                "The Dispossessed: An Ambiguous Utopia",
                "Ursula K. Le Guin",
                "goodreads_csv",
            ),
        )
        con.execute(
            "INSERT INTO reads(title,author,source) VALUES(?,?,?)",
            (
                "Biological War: A Scenario",
                "Annie Jacobsen",
                "goodreads_csv",
            ),
        )

    visible = recommendation_list(status="recommended", limit=None)
    visible_ids = {item["id"] for item in visible}

    assert unreasonable_id not in visible_ids
    assert dispossessed_id not in visible_ids
    assert biological_war_id not in visible_ids
    assert fresh_id in visible_ids


def test_scoring_excludes_unrated_reads(database):
    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected'")
        con.execute("INSERT INTO reads(title,author,rating,source) VALUES('Already Read','Writer',NULL,'test')")
    add_candidate("Already Read", "Writer")
    add_candidate("New Book", "Writer")

    class FakeEmbedder:
        name, model = "test", "identity"

        async def embed(self, texts):
            return [[1.0, 0.0] if "New Book" in text else [0.0, 1.0] for text in texts]

    assert asyncio.run(score_all(embedder=FakeEmbedder())) == 1
    with transaction() as con:
        statuses = dict(con.execute("SELECT title,status FROM candidates WHERE title IN ('Already Read','New Book')"))
    assert statuses["Already Read"] == "recommended"
    assert statuses["New Book"] == "recommended"


def test_scoring_refreshes_vectors_for_interacted_books(database):
    add_candidate("Previously Saved", "Writer", status="saved")
    with transaction() as con:
        con.execute(
            "INSERT INTO feedback(candidate_id,action) "
            "SELECT id,'save' FROM candidates WHERE title='Previously Saved'"
        )
    add_candidate("Fresh Recommendation", "Writer")

    class FakeEmbedder:
        name, model = "test", "interaction-refresh"

        def __init__(self):
            self.texts = []

        async def embed(self, texts):
            self.texts.extend(texts)
            return [[1.0, 0.0] for _ in texts]

    embedder = FakeEmbedder()

    assert asyncio.run(score_all(embedder=embedder)) > 0
    assert any("Previously Saved" in text for text in embedder.texts)

def test_read_identity_index_uses_provider_ids_isbns_and_conservative_title_fallback():
    indexed = ReadIdentityIndex.from_reads([
        {
            "title": "Read Work",
            "author": "Read Author",
            "openlibrary_work_id": "/works/OL123W",
        },
        {
            "title": "A Separate Edition",
            "author": "Another Author",
            "isbn": "9780140328721",
        },
        {
            "title": "Opaque Source Title",
            "author": "Opaque Source Author",
            "work_id": "volume-123",
            "work_id_provider": "openlibrary",
        },
        {"title": "Title Collision", "author": "Known Read Author"},
    ])

    assert indexed.matches({
        "title": "Different Catalog Title",
        "author": "Different Catalog Author",
        "quality_work_id": "/works/OL123W",
        "quality_provider": "openlibrary",
    })
    assert indexed.matches({
        "title": "Other Open Library Title",
        "author": "Other Open Library Author",
        "work_id": "volume-123",
        "work_id_provider": "openlibrary",
    })
    assert not indexed.matches({
        "title": "Different Google Books Title",
        "author": "Different Google Books Author",
        "work_id": "volume-123",
        "work_id_provider": "google_books",
    })
    assert indexed.matches({
        "title": "Different Edition Title",
        "author": "Different Edition Author",
        "isbn": "9780140328721",
    })
    assert indexed.matches({"title": "Title Collision", "author": "Unknown author"})
    assert not indexed.matches({"title": "Title Collision", "author": "Different Known Author"})


@pytest.mark.parametrize("read_author", ["", "Unknown author"])
def test_read_identity_index_keeps_unknown_history_author_title_fallback(read_author):
    indexed = ReadIdentityIndex.from_reads([
        {"title": "Title Collision", "author": read_author},
    ])
    assert indexed.matches({"title": "Title Collision", "author": "Known Author"})
    assert not indexed.matches({"title": "A Different Title", "author": "Known Author"})


def test_scoring_filters_known_read_with_missing_author_before_embedding(database):
    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected'")
        con.execute(
            "INSERT INTO reads(title,author,rating,source) VALUES(?,?,4,'test')",
            ("Known Work Without Read Author", "Unknown author"),
        )
    candidate_id = add_candidate(
        "Known Work Without Read Author",
        "Catalog Author",
        status="new",
    )
    with transaction() as con:
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted' WHERE candidate_id=?",
            (candidate_id,),
        )

    class FakeEmbedder:
        name, model = "test", "missing-author-filter"

        def __init__(self):
            self.texts = []

        async def embed(self, texts):
            self.texts.extend(texts)
            return [[1.0, 0.0] for _ in texts]

    embedder = FakeEmbedder()

    assert asyncio.run(score_all(embedder=embedder)) == 0
    assert not any("Known Work Without Read Author" in text for text in embedder.texts)


def test_read_identity_matches_canonical_number_title_aliases(database):
    indexed = ReadIdentityIndex.from_reads([
        {"title": "Nineteen Eighty-Four", "author": "George Orwell"},
    ])
    assert indexed.matches({"title": "1984", "author": "George Orwell"})
    assert not indexed.matches({"title": "1984", "author": "Different Author"})

    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected'")
        con.execute(
            "INSERT INTO reads(title,author,rating,source) VALUES('Nineteen Eighty-Four','George Orwell',4,'test')"
        )
    alias_cid = add_candidate("1984", "George Orwell", score=95)
    with transaction() as con:
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted' WHERE candidate_id=?",
            (alias_cid,),
        )
    assert alias_cid not in {item["id"] for item in recommendation_list(status="recommended", limit=None)}

    from afterword_engine.quality import _dedupe_and_hide
    with transaction() as con:
        deduped = _dedupe_and_hide(con)
        status = con.execute("SELECT status FROM candidates WHERE id=?", (alias_cid,)).fetchone()["status"]
    assert deduped >= 1
    assert status == "rejected"


def test_work_match_keys_collect_across_fields_and_reject_openlibrary_editions():
    candidate = {
        "title": "Different Title",
        "author": "Different Author",
        "openlibrary_work_id": "OL101W",
        "quality_openlibrary_work_id": "/works/OL202W",
        "quality_work_id": "gb-volume-999",
        "quality_provider": "google_books",
        "work_id": "/works/OL303W",
        "source_url": "https://openlibrary.org/works/OL404W/Some_Book?edition=key%3A/books/OL999M",
    }
    keys = book_row_identity_match_keys(candidate)
    assert ("work", "openlibrary", "OL101W") in keys
    assert ("work", "openlibrary", "OL202W") in keys
    assert ("work", "openlibrary", "OL303W") in keys
    assert ("work", "openlibrary", "OL404W") in keys

    edition_row = {
        "title": "Edition Only",
        "author": "Some Author",
        "openlibrary_work_id": "/books/OL7353617M",
        "quality_openlibrary_work_id": "OL7353617M",
        "quality_work_id": "/books/OL7353617M",
        "quality_provider": "openlibrary",
        "work_id": "https://openlibrary.org/books/OL7353617M/Title",
        "source_url": "https://openlibrary.org/books/OL7353617M/Title",
    }
    edition_work_keys = {
        key for key in book_row_identity_match_keys(edition_row) if key[0] == "work"
    }
    assert edition_work_keys == set()


def test_isbn_match_keys_gate_v6_unverified_quality_isbns_and_keep_pre_v6_legacy_dedupe(database):
    read_keys = book_identity_match_index(
        [{"title": "Read Book", "author": "Read Author", "isbn": "9780345538376"}]
    )

    v6_unverified = {
        "title": "Unread Sequel",
        "author": "Read Author",
        "quality_status": "accepted",
        "quality_audit_version": "candidate-quality-v6",
        "quality_isbn13": "9780345538376",
        "quality_isbn10": "0345538374",
        "quality_isbn_verified": 0,
    }
    assert not (book_row_identity_match_keys(v6_unverified) & read_keys)

    pending_requeued = {
        **v6_unverified,
        "quality_status": "pending",
        "quality_audit_version": "candidate-quality-v4",
    }
    assert not (book_row_identity_match_keys(pending_requeued) & read_keys)

    pre_v6_legacy = {
        **v6_unverified,
        "quality_status": "accepted",
        "quality_audit_version": "candidate-quality-v4",
    }
    assert book_row_identity_match_keys(pre_v6_legacy) & read_keys

    v6_verified = {
        **v6_unverified,
        "quality_isbn_verified": 1,
    }
    assert book_row_identity_match_keys(v6_verified) & read_keys

    # 978 cross-format, 979 direct vs non-equivalent ISBN-10, and lowercase-x ISBN-10
    isbn_979_keys = book_identity_match_index(
        [{"title": "French Edition", "author": "Author", "isbn": "9791032305690"}]
    )
    assert book_row_identity_match_keys(
        {"title": "Alt Title", "author": "Alt Author", "isbn13": "9791032305690"}
    ) & isbn_979_keys
    # 979 ISBN-13 sharing digits 4..12 with a 978/ISBN-10 stem must never collide
    isbn_10_keys = book_identity_match_index(
        [{"title": "978 Book", "author": "Author", "isbn": "0307474275"}]
    )
    assert not (
        book_row_identity_match_keys(
            {"title": "979 Book", "author": "Other", "isbn13": "9790307474277"}
        )
        & isbn_10_keys
    )
    # Lowercase-x ISBN-10 matches uppercase-X ISBN-10 and equivalent 978 ISBN-13
    lowercase_x_keys = book_identity_match_index(
        [{"title": "X Checksum Book", "author": "Author", "isbn": "043942089x"}]
    )
    assert book_row_identity_match_keys(
        {"title": "Upper X", "author": "Other", "isbn10": "043942089X"}
    ) & lowercase_x_keys
    assert book_row_identity_match_keys(
        {"title": "978 Equivalent", "author": "Other", "isbn13": "9780439420891"}
    ) & lowercase_x_keys

    # End-to-end DB check: pre-v6 accepted row with catalog-only ISBN stays hidden until v6 re-audit
    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected'")
        con.execute(
            "INSERT INTO reads(title,author,rating,isbn,source) VALUES(?,?,5,?,'goodreads_csv')",
            ("Translated Read Title", "Translated Author", "9780307474278"),
        )
    legacy_cid = add_candidate("Original Edition Title", "Original Author", score=95)
    v6_unverified_cid = add_candidate("Unread Companion Volume", "Original Author", score=94)
    with transaction() as con:
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',audit_version='candidate-quality-v4',"
            "isbn13='9780307474278',isbn_verified=0 WHERE candidate_id=?",
            (legacy_cid,),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',audit_version='candidate-quality-v6',"
            "isbn13='9780307474278',isbn_verified=0 WHERE candidate_id=?",
            (v6_unverified_cid,),
        )
    visible_ids = {item["id"] for item in recommendation_list(status="recommended", limit=None)}
    assert legacy_cid not in visible_ids
    assert v6_unverified_cid in visible_ids


def test_serving_and_dedupe_match_apple_books_provider_id_when_work_id_empty(database):
    from afterword_engine.quality import _dedupe_and_hide

    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected'")

    saved_id = add_candidate("Harbor Lights", "Nora Bell", status="saved", score=80)
    shortlisted_dup_id = add_candidate(
        "Harbor Lights: Special Audio Edition",
        "Nora Bell",
        status="recommended",
        score=98,
    )
    high_id = add_candidate("Winter Orchard", "Maren Solis", status="recommended", score=95)
    low_id = add_candidate(
        "Winter Orchard: Book Club Edition",
        "Maren Solis",
        status="recommended",
        score=88,
    )

    with transaction() as con:
        for cid, pid in (
            (saved_id, "777000111"),
            (shortlisted_dup_id, "777000111"),
            (high_id, "888000222"),
            (low_id, "888000222"),
        ):
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.9,"
                "provider='apple_books',provider_id=?,work_id='' WHERE candidate_id=?",
                (pid, cid),
            )

    visible_ids = [item["id"] for item in recommendation_list(status="recommended", limit=None)]
    assert visible_ids == [high_id]

    digest_ids = [
        item["id"]
        for item in _candidate_rows({"minimum_score": 0, "maximum_books": 20, "only_new": False})
    ]
    assert digest_ids == [high_id]

    with transaction() as con:
        deduped = _dedupe_and_hide(con)
        statuses = {
            cid: con.execute("SELECT status FROM candidates WHERE id=?", (cid,)).fetchone()["status"]
            for cid in (saved_id, shortlisted_dup_id, high_id, low_id)
        }
        quality_rows = {
            cid: dict(
                con.execute(
                    "SELECT quality_status, flags_json FROM candidate_quality WHERE candidate_id=?",
                    (cid,),
                ).fetchone()
            )
            for cid in (saved_id, shortlisted_dup_id, high_id, low_id)
        }
    assert deduped == 2
    assert statuses[saved_id] == "saved"
    assert statuses[shortlisted_dup_id] == "rejected"
    assert statuses[high_id] == "recommended"
    assert statuses[low_id] == "rejected"
    assert quality_rows[shortlisted_dup_id]["quality_status"] == "rejected"
    assert json.loads(quality_rows[shortlisted_dup_id]["flags_json"]) == ["shortlisted_overlap"]
    assert quality_rows[low_id]["quality_status"] == "rejected"
    assert json.loads(quality_rows[low_id]["flags_json"]) == ["duplicate_identity"]
    assert quality_rows[high_id]["quality_status"] == "accepted"
    # Soft-rejected catalog duplicates must not appear in user Decision Archive.
    assert recommendation_list(status="decisions", limit=None) == []


def test_read_row_with_provider_id_and_different_provider_does_not_match():
    indexed = ReadIdentityIndex.from_reads(
        [
            {
                "title": "Read Shelf Book",
                "author": "Read Shelf Author",
                "provider": "goodreads",
                "provider_id": "1729854123",
            },
            {
                "title": "Another Read Book",
                "author": "Another Read Author",
                "provider": "google_books",
                "provider_id": "vol-999",
            },
            {
                "title": "Mixed Prefix Read",
                "author": "Mixed Prefix Author",
                "work_id_provider": "apple_books",
                "provider": "goodreads",
                "provider_id": "888777666",
            },
        ]
    )

    assert not indexed.matches(
        {
            "title": "Unrelated Apple Candidate",
            "author": "Different Author",
            "quality_work_id": "",
            "quality_provider": "apple_books",
            "quality_provider_id": "1729854123",
        }
    )
    assert not indexed.matches(
        {
            "title": "Unrelated Apple Work Candidate",
            "author": "Different Author",
            "quality_work_id": "888777666",
            "quality_provider": "apple_books",
            "quality_provider_id": "888777666",
        }
    )
    assert not indexed.matches(
        {
            "title": "Unrelated Google Candidate",
            "author": "Different Author",
            "quality_work_id": "vol-999",
            "quality_provider": "google_books",
            "quality_provider_id": "vol-999",
        }
    )
    assert not indexed.matches(
        {
            "title": "Unrelated Goodreads Candidate",
            "author": "Different Author",
            "quality_work_id": "1729854123",
            "quality_provider": "goodreads",
        }
    )


def test_read_metadata_identity_hash_handles_none_dict_and_sqlite_row_inputs():
    assert db_module.normalize_key is normalize_key

    empty_payload = {
        "title": "",
        "author": "",
        "source_isbn": "",
        "isbn13": "",
        "isbn10": "",
        "openlibrary_work_id": "",
    }
    expected_empty_digest = hashlib.sha256(
        json.dumps(empty_payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()

    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    try:
        null_row = con.execute(
            "SELECT NULL AS title, NULL AS author, NULL AS isbn, NULL AS openlibrary_work_id"
        ).fetchone()
        populated_row = con.execute(
            "SELECT ? AS title, ? AS author, ? AS isbn, ? AS openlibrary_work_id",
            (
                "Unreasonable Hospitality",
                "Will Guidara",
                "0-593-41857-3",
                "https://openlibrary.org/works/OL123456W",
            ),
        ).fetchone()

        assert read_metadata_identity_hash(None) == expected_empty_digest
        assert read_metadata_identity_hash({}) == expected_empty_digest
        assert (
            read_metadata_identity_hash(
                {
                    "title": None,
                    "author": None,
                    "isbn": None,
                    "openlibrary_work_id": None,
                }
            )
            == expected_empty_digest
        )
        assert read_metadata_identity_hash(null_row) == expected_empty_digest
        assert read_metadata_identity_hash({"title": "none", "author": ""}) != expected_empty_digest
        assert read_metadata_identity_hash({"title": "", "author": "none"}) != expected_empty_digest

        expected_populated_payload = {
            "title": "unreasonable hospitality",
            "author": "will guidara",
            "source_isbn": "0593418573",
            "isbn13": "9780593418574",
            "isbn10": "0593418573",
            "openlibrary_work_id": "/works/OL123456W",
        }
        expected_populated_digest = hashlib.sha256(
            json.dumps(expected_populated_payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        assert read_metadata_identity_hash(populated_row) == expected_populated_digest
        assert read_metadata_identity_hash(dict(populated_row)) == expected_populated_digest
    finally:
        con.close()


def test_read_identity_index_matches_coauthors_subtitles_and_series_variants():
    cases = [
        (
            {"title": "Good Omens", "author": "Neil Gaiman", "additional_authors": "Terry Pratchett"},
            {"title": "Good Omens", "author": "Terry Pratchett & Neil Gaiman"},
        ),
        (
            {"title": "Good Omens", "author": "Neil Gaiman", "additional_authors": "Terry Pratchett"},
            {"title": "Good Omens", "author": "Terry Pratchett"},
        ),
        (
            {"title": "This Is How You Lose the Time War", "author": "Amal El-Mohtar"},
            {"title": "This Is How You Lose the Time War", "author": "Amal El-Mohtar and Max Gladstone"},
        ),
        (
            {"title": "The Talisman", "author": "Stephen King, Peter Straub"},
            {"title": "The Talisman", "author": "Peter Straub"},
        ),
        (
            {"title": "Piranesi", "author": "Susanna Clarke"},
            {"title": "Piranesi: A Novel", "author": "Susanna Clarke"},
        ),
        (
            {"title": "Station Eleven: A Novel", "author": "Emily St. John Mandel"},
            {"title": "Station Eleven", "author": "Emily St. John Mandel"},
        ),
        (
            {"title": "Educated", "author": "Tara Westover"},
            {"title": "Educated: A Memoir", "author": "Tara Westover"},
        ),
        (
            {"title": "Dune", "author": "Frank Herbert"},
            {"title": "Dune: Deluxe Edition", "author": "Frank Herbert"},
        ),
        (
            {"title": "Red Rising", "author": "Pierce Brown"},
            {"title": "Red Rising (Red Rising)", "author": "Pierce Brown"},
        ),
        (
            {"title": "Leviathan Wakes", "author": "James S. A. Corey"},
            {"title": "Leviathan Wakes (The Expanse, Book One)", "author": "James S. A. Corey"},
        ),
        (
            {"title": "Leviathan Wakes", "author": "James S. A. Corey"},
            {"title": "Leviathan Wakes: The Expanse, Book One", "author": "James S. A. Corey"},
        ),
    ]
    for read_row, candidate_row in cases:
        indexed = ReadIdentityIndex.from_reads([read_row])
        assert indexed.matches(candidate_row), f"Expected match for {read_row} vs {candidate_row}"

    # Guardrails: sequels, omnibuses, generational suffixes, and inverted names remain distinct.
    dune_index = ReadIdentityIndex.from_reads([{"title": "Dune", "author": "Frank Herbert"}])
    assert not dune_index.matches({"title": "Dune: Messiah", "author": "Frank Herbert"})
    assert not dune_index.matches({"title": "Dune: Messiah: Deluxe Edition", "author": "Frank Herbert"})
    messiah_index = ReadIdentityIndex.from_reads([{"title": "Dune: Messiah", "author": "Frank Herbert"}])
    assert messiah_index.matches({"title": "Dune: Messiah: Deluxe Edition", "author": "Frank Herbert"})

    omnibus_index = ReadIdentityIndex.from_reads([{"title": "Tales", "author": "Author"}])
    assert not omnibus_index.matches({"title": "Tales (Tales, #1-3)", "author": "Author"})
    assert not omnibus_index.matches({"title": "Tales (Books One-Three)", "author": "Author"})
    assert not omnibus_index.matches({"title": "Tales: Three Stories", "author": "Author"})

    suffix_index = ReadIdentityIndex.from_reads([
        {"title": "Shared Title", "author": "Kurt Vonnegut, Jr."},
        {"title": "Suffix Only", "author": "III"},
    ])
    assert not suffix_index.matches({"title": "Shared Title", "author": "Walter M. Miller, Jr."})
    assert not suffix_index.matches({"title": "Suffix Only", "author": "Real Author, III"})
    assert not suffix_index.matches({"title": "Suffix Only", "author": "III"})

    inverted_index = ReadIdentityIndex.from_reads([
        {"title": "Homecoming", "author": "Atkinson, Kate"},
    ])
    assert not inverted_index.matches({"title": "Homecoming", "author": "Morton, Kate"})


def test_serving_scoring_quality_and_digest_exclude_coauthor_subtitle_and_series_reads(database):
    from afterword_engine.quality import _dedupe_and_hide

    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected'")
        con.execute(
            "INSERT INTO reads(title,author,additional_authors,rating,source) VALUES(?,?,?,5,'goodreads_csv')",
            ("Good Omens", "Neil Gaiman", "Terry Pratchett"),
        )
        con.execute(
            "INSERT INTO reads(title,author,rating,source) VALUES(?,?,5,'goodreads_csv')",
            ("Red Rising", "Pierce Brown"),
        )
        con.execute(
            "INSERT INTO reads(title,author,rating,source) VALUES(?,?,5,'goodreads_csv')",
            ("Dune", "Frank Herbert"),
        )

    coauthor_cid = add_candidate("Good Omens", "Terry Pratchett & Neil Gaiman", score=98)
    subtitle_cid = add_candidate("Piranesi: A Novel", "Susanna Clarke", score=97)
    repeated_series_cid = add_candidate("Red Rising (Red Rising)", "Pierce Brown", score=96)
    word_series_cid = add_candidate("Dune (Dune Chronicles, Book One)", "Frank Herbert", score=95)
    sequel_cid = add_candidate("Dune: Messiah", "Frank Herbert", score=94)

    with transaction() as con:
        con.executemany(
            "UPDATE candidate_quality SET quality_status='accepted' WHERE candidate_id=?",
            [
                (coauthor_cid,),
                (subtitle_cid,),
                (repeated_series_cid,),
                (word_series_cid,),
                (sequel_cid,),
            ],
        )

    visible_ids = {item["id"] for item in recommendation_list(status="recommended", limit=None)}
    assert visible_ids == {sequel_cid}

    digest_ids = {
        item["id"]
        for item in _candidate_rows({"minimum_score": 0, "maximum_books": 20, "only_new": False})
    }
    assert digest_ids == {sequel_cid}

    class FakeEmbedder:
        name, model = "test", "multi-key-exclusion"

        def __init__(self):
            self.texts = []

        async def embed(self, texts):
            self.texts.extend(texts)
            return [[1.0, 0.0] for _ in texts]

    embedder = FakeEmbedder()
    assert asyncio.run(score_all(embedder=embedder)) == 1
    assert any("Dune: Messiah" in text for text in embedder.texts)
    assert not any("Terry Pratchett & Neil Gaiman" in text for text in embedder.texts)
    assert not any("Piranesi: A Novel" in text for text in embedder.texts)
    assert not any("Red Rising (Red Rising)" in text for text in embedder.texts)

    with transaction() as con:
        _dedupe_and_hide(con)
        statuses = dict(
            con.execute(
                "SELECT id,status FROM candidates WHERE id IN (?,?,?,?,?)",
                (coauthor_cid, subtitle_cid, repeated_series_cid, word_series_cid, sequel_cid),
            ).fetchall()
        )
    assert statuses == {
        coauthor_cid: "rejected",
        subtitle_cid: "rejected",
        repeated_series_cid: "rejected",
        word_series_cid: "rejected",
        sequel_cid: "recommended",
    }


def test_coauthor_matching_is_asymmetric_without_candidate_additional_authors():
    # Read has structured additional_authors -> matches secondary-author candidate.
    read_with_coauthor = ReadIdentityIndex.from_reads([
        {
            "title": "Dune",
            "author": "Frank Herbert",
            "additional_authors": "Brian Herbert",
        }
    ])
    assert read_with_coauthor.matches({"title": "Dune", "author": "Brian Herbert"})

    # Candidates have no additional_authors column: a single-author read by the
    # secondary contributor does NOT match a primary-only candidate unless both
    # contributors appear in candidates.author or they share an ISBN/work ID.
    reverse_read = ReadIdentityIndex.from_reads([
        {"title": "Dune", "author": "Brian Herbert", "additional_authors": ""}
    ])
    assert not reverse_read.matches({"title": "Dune", "author": "Frank Herbert"})
    assert reverse_read.matches({"title": "Dune", "author": "Frank Herbert & Brian Herbert"})

    # The 4-argument book_identity_matches fallback compares primary author strings only.
    assert book_identity_matches("Dune", "Frank Herbert & Brian Herbert", "Dune", "Brian Herbert")
    assert not book_identity_matches("Dune", "Frank Herbert", "Dune", "Brian Herbert")

    # Partial co-author overlap requires exact/genre-edition title keys in both
    # directions so subtitled co-authored adaptations do not match solo-author
    # classics, while identical contributor sets continue to match omitted subtitles.
    austen_index = ReadIdentityIndex.from_reads([
        {"title": "Pride and Prejudice", "author": "Jane Austen"}
    ])
    assert not austen_index.matches(
        {
            "title": "Pride and Prejudice: The Complete Novel, with Zombies",
            "author": "Jane Austen & Seth Grahame-Smith",
        }
    )
    assert not austen_index.matches(
        {
            "title": "Pride and Prejudice: Dawn of the Dreadfuls",
            "author": "Jane Austen & Seth Grahame-Smith",
        }
    )
    assert not austen_index.matches(
        {
            "title": "Pride and Prejudice and Zombies",
            "author": "Jane Austen & Seth Grahame-Smith",
        }
    )
    mashup_read_index = ReadIdentityIndex.from_reads([
        {
            "title": "Pride and Prejudice: The Complete Novel, with Zombies",
            "author": "Jane Austen",
            "additional_authors": "Seth Grahame-Smith",
        }
    ])
    assert not mashup_read_index.matches({"title": "Pride and Prejudice", "author": "Jane Austen"})
    solo_mashup_read_index = ReadIdentityIndex.from_reads([
        {
            "title": "Pride and Prejudice: The Complete Novel, with Zombies",
            "author": "Seth Grahame-Smith",
        }
    ])
    assert not solo_mashup_read_index.matches(
        {"title": "Pride and Prejudice", "author": "Jane Austen & Seth Grahame-Smith"}
    )
    assert not book_identity_matches(
        "Pride and Prejudice",
        "Jane Austen",
        "Pride and Prejudice: The Complete Novel, with Zombies",
        "Jane Austen & Seth Grahame-Smith",
    )
    time_war_team = ReadIdentityIndex.from_reads([
        {
            "title": "This Is How You Lose the Time War",
            "author": "Amal El-Mohtar",
            "additional_authors": "Max Gladstone",
        }
    ])
    assert time_war_team.matches(
        {
            "title": "This Is How You Lose the Time War: The Letters of Red and Blue",
            "author": "Max Gladstone & Amal El-Mohtar",
        }
    )
    assert book_identity_matches(
        "This Is How You Lose the Time War",
        "Amal El-Mohtar & Max Gladstone",
        "This Is How You Lose the Time War: The Letters of Red and Blue",
        "Max Gladstone & Amal El-Mohtar",
    )
    # Exact-title shared-contributor rows intentionally match.
    dune_solo = ReadIdentityIndex.from_reads([
        {"title": "Dune", "author": "Frank Herbert"}
    ])
    assert dune_solo.matches({"title": "Dune", "author": "Frank Herbert & Brian Herbert"})


def test_article_led_subtitle_sequels_do_not_match_each_other(database):
    from afterword_engine.quality import _dedupe_and_hide

    gunslinger_read = {"title": "The Dark Tower: The Gunslinger", "author": "Stephen King"}
    dark_tower_index = ReadIdentityIndex.from_reads([gunslinger_read])
    assert not dark_tower_index.matches(
        {"title": "The Dark Tower: The Drawing of the Three", "author": "Stephen King"}
    )
    assert not dark_tower_index.matches(
        {"title": "The Dark Tower: The Waste Lands", "author": "Stephen King"}
    )
    assert not book_identity_matches(
        "The Dark Tower: The Gunslinger",
        "Stephen King",
        "The Dark Tower: The Drawing of the Three",
        "Stephen King",
    )
    assert not book_identity_matches(
        "The Lord of the Rings: The Fellowship of the Ring",
        "J. R. R. Tolkien",
        "The Lord of the Rings: The Return of the King",
        "J. R. R. Tolkien",
    )
    # Same book with format/edition suffixes and bare omitted-subtitle pairs still match.
    assert dark_tower_index.matches(
        {"title": "The Dark Tower: The Gunslinger (Unabridged)", "author": "Stephen King"}
    )
    assert dark_tower_index.matches(
        {"title": "The Dark Tower: The Gunslinger: Deluxe Edition", "author": "Stephen King"}
    )
    assert dark_tower_index.matches({"title": "The Dark Tower", "author": "Stephen King"})
    bare_index = ReadIdentityIndex.from_reads([
        {"title": "The Dark Tower", "author": "Stephen King"}
    ])
    assert bare_index.matches(gunslinger_read)

    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected'")
        con.execute("DELETE FROM reads")
        con.execute(
            "INSERT INTO reads(title,author,rating,source) VALUES(?,?,5,'goodreads_csv')",
            ("The Dark Tower: The Gunslinger", "Stephen King"),
        )

    gunslinger_cid = add_candidate("The Dark Tower: The Gunslinger (Unabridged)", "Stephen King", score=96)
    drawing_cid = add_candidate("The Dark Tower: The Drawing of the Three", "Stephen King", score=95)
    with transaction() as con:
        con.executemany(
            "UPDATE candidate_quality SET quality_status='accepted' WHERE candidate_id=?",
            [(gunslinger_cid,), (drawing_cid,)],
        )

    assert {item["id"] for item in recommendation_list(status="recommended", limit=None)} == {drawing_cid}
    assert {
        item["id"]
        for item in _candidate_rows({"minimum_score": 0, "maximum_books": 20, "only_new": False})
    } == {drawing_cid}

    class FakeEmbedder:
        name, model = "test", "article-subtitle-sequels"

        def __init__(self):
            self.texts = []

        async def embed(self, texts):
            self.texts.extend(texts)
            return [[1.0, 0.0] for _ in texts]

    embedder = FakeEmbedder()
    assert asyncio.run(score_all(embedder=embedder)) == 1
    assert any("The Drawing of the Three" in text for text in embedder.texts)
    assert not any("The Gunslinger (Unabridged)" in text for text in embedder.texts)

    with transaction() as con:
        _dedupe_and_hide(con)
        statuses = dict(
            con.execute(
                "SELECT id,status FROM candidates WHERE id IN (?,?)",
                (gunslinger_cid, drawing_cid),
            ).fetchall()
        )
    assert statuses == {
        gunslinger_cid: "rejected",
        drawing_cid: "recommended",
    }


def test_series_volume_two_plus_guards_preserve_sequels_across_identity_and_serving(database):
    from afterword_engine.identity import derive_series_label

    # Series-named Volume 2+ titles remain distinct from Volume 1 / bare series title
    # across parenthetical, audio, colon-book-of, and bare volume notations.
    assert book_identity("Foundation (Foundation, #1)", "Isaac Asimov") == book_identity(
        "Foundation", "Isaac Asimov"
    )
    assert book_identity("Foundation (Foundation, #2)", "Isaac Asimov") != book_identity(
        "Foundation", "Isaac Asimov"
    )
    assert book_identity("Heartstopper (Heartstopper, Book Two)", "Alice Oseman") != book_identity(
        "Heartstopper", "Alice Oseman"
    )
    assert book_identity("Heartstopper (Vol. 2)", "Alice Oseman") == book_identity(
        "Heartstopper (Heartstopper, #2)", "Alice Oseman"
    )
    assert book_identity(
        "The Expanse: The Expanse, Book 2 (Unabridged)", "James S. A. Corey"
    ) != book_identity("The Expanse", "James S. A. Corey")
    assert book_identity(
        "The Expanse: Books, Book 2 (Unabridged)", "James S. A. Corey"
    ) != book_identity("The Expanse: Books, Book 1 (Unabridged)", "James S. A. Corey")
    assert book_identity("Dune: Book II of the Dune Series", "Frank Herbert") != book_identity(
        "Dune", "Frank Herbert"
    )

    # Distinct standalone sequel titles still match their bare title.
    assert book_identity("Caliban's War (The Expanse, #2)", "James S. A. Corey") == book_identity(
        "Caliban's War", "James S. A. Corey"
    )

    # ReadIdentityIndex returns False for unread Volume 2+ when only Volume 1 is read.
    vol1_reads = ReadIdentityIndex.from_reads(
        [
            {"title": "Foundation (Foundation, #1)", "author": "Isaac Asimov"},
            {"title": "Heartstopper, Volume 1", "author": "Alice Oseman"},
            {"title": "The Expanse: Books, Book 1", "author": "James S. A. Corey"},
        ]
    )
    assert vol1_reads.matches({"title": "Foundation", "author": "Isaac Asimov"})
    assert not vol1_reads.matches({"title": "Foundation (Foundation, #2)", "author": "Isaac Asimov"})
    assert not vol1_reads.matches(
        {"title": "Heartstopper (Heartstopper, #2)", "author": "Alice Oseman"}
    )
    assert not vol1_reads.matches({"title": "Heartstopper (Vol. 2)", "author": "Alice Oseman"})
    assert not vol1_reads.matches(
        {"title": "The Expanse: Books, Book 2 (Unabridged)", "author": "James S. A. Corey"}
    )

    # Stateless series_label extraction formats series & volume without guessing unnumbered order.
    assert derive_series_label("Caliban's War (The Expanse, #2)") == "The Expanse #2"
    assert derive_series_label("Heartstopper (Vol. 2)") == "Vol. 2"
    assert derive_series_label("Heartstopper (Vol. 2)", ["series:heartstopper"]) == "Heartstopper #2"
    assert derive_series_label("Hell Bent", ["Fantasy", "series:alex_stern"]) == "Alex Stern"
    assert derive_series_label("Standalone Book", ["Literary Fiction"]) is None

    # Serving layer keeps unread Volume 2+ visible in Discover while hiding read Volume 1.
    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected'")
        con.execute("DELETE FROM reads")
        con.execute(
            "INSERT INTO reads(title,author,rating,source) VALUES(?,?,5,'goodreads_csv')",
            ("Heartstopper, Volume 1", "Alice Oseman"),
        )

    vol1_cid = add_candidate("Heartstopper (Heartstopper, #1)", "Alice Oseman", score=97)
    vol2_cid = add_candidate("Heartstopper (Heartstopper, #2)", "Alice Oseman", score=95)
    vol3_cid = add_candidate("Heartstopper: Heartstopper, Book 3 (Unabridged)", "Alice Oseman", score=93)
    with transaction() as con:
        con.executemany(
            "UPDATE candidate_quality SET quality_status='accepted' WHERE candidate_id=?",
            [(vol1_cid,), (vol2_cid,), (vol3_cid,)],
        )

    served = recommendation_list(status="recommended", limit=None)
    assert [item["id"] for item in served] == [vol2_cid, vol3_cid]
    assert [item["series_label"] for item in served] == ["Heartstopper #2", "Heartstopper #3"]


def test_asymmetric_identity_lookup_rejects_sequel_prefix_collisions_and_keeps_bare_matches():
    from afterword_engine.identity import (
        AsymmetricIdentityLookup,
        BookIdentityProfile,
        book_rows_match_asymmetrically,
    )

    gunslinger = {
        "id": 1,
        "title": "The Dark Tower: The Gunslinger",
        "author": "Stephen King",
    }
    drawing = {
        "id": 2,
        "title": "The Dark Tower: The Drawing of the Three",
        "author": "Stephen King",
    }
    bare = {
        "id": 3,
        "title": "The Dark Tower",
        "author": "Stephen King",
    }
    coauthored = {
        "id": 4,
        "title": "This Is How You Lose the Time War",
        "author": "Amal El-Mohtar",
        "additional_authors": "Max Gladstone",
    }
    apple_cand = {
        "id": 5,
        "title": "Localized Apple Title",
        "author": "Catalog Byline",
        "quality_provider": "apple_books",
        "quality_work_id": "",
        "quality_provider_id": "1440858654",
    }

    assert not book_rows_match_asymmetrically(gunslinger, drawing)
    assert not book_rows_match_asymmetrically(drawing, gunslinger)
    assert book_rows_match_asymmetrically(bare, gunslinger)
    assert book_rows_match_asymmetrically(gunslinger, bare)

    lookup = AsymmetricIdentityLookup.from_rows([gunslinger, coauthored, apple_cand])
    assert lookup.matches(bare)
    assert lookup.matches_profile(BookIdentityProfile.from_row(bare))
    assert not lookup.matches(drawing)
    assert not lookup.matches_profile(BookIdentityProfile.from_row(drawing))
    assert [row["id"] for row in lookup.matching_rows(bare)] == [1]
    assert lookup.matching_rows(drawing) == []
    assert [
        row["id"]
        for row in lookup.matching_rows(
            {"title": "This Is How You Lose the Time War", "author": "Max Gladstone"}
        )
    ] == [4]
    assert [
        row["id"]
        for row in lookup.matching_rows(
            {
                "title": "Different Read Title",
                "author": "Different Read Author",
                "quality_provider": "apple_books",
                "quality_work_id": "",
                "quality_provider_id": "1440858654",
            }
        )
    ] == [5]


def test_score_all_shelf_boost_and_currently_reading_do_not_collide_across_series_sequels(
    database,
):
    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected'")
        con.execute("DELETE FROM reads")
        con.execute("DELETE FROM goodreads_shelf_items")
        con.execute(
            "INSERT INTO reads(title,author,rating,source) VALUES(?,?,5,'goodreads_csv')",
            ("Anchor Novel", "Anchor Author"),
        )
        con.executemany(
            "INSERT INTO goodreads_shelf_items(shelf,source,title,author) VALUES(?,?,?,?)",
            [
                ("to-read", "goodreads_rss", "The Dark Tower: The Gunslinger", "Stephen King"),
                (
                    "currently-reading",
                    "goodreads_rss",
                    "The Broken Earth: The Stone Sky",
                    "N. K. Jemisin",
                ),
            ],
        )

    drawing_cid = add_candidate(
        "The Dark Tower: The Drawing of the Three",
        "Stephen King",
        status="new",
    )
    obelisk_cid = add_candidate(
        "The Broken Earth: The Obelisk Gate",
        "N. K. Jemisin",
        status="new",
    )
    with transaction() as con:
        con.executemany(
            "UPDATE candidate_quality SET quality_status='accepted' WHERE candidate_id=?",
            [(drawing_cid,), (obelisk_cid,)],
        )

    class FakeEmbedder:
        name, model = "test", "shelf-sequel-isolation"

        async def embed(self, texts):
            return [[1.0, 0.0] for _ in texts]

    assert asyncio.run(score_all(embedder=FakeEmbedder())) == 2
    with transaction() as con:
        rows_by_id = {
            row["id"]: dict(row)
            for row in con.execute(
                "SELECT id, status, explanation FROM candidates WHERE id IN (?,?)",
                (drawing_cid, obelisk_cid),
            ).fetchall()
        }
    assert rows_by_id[drawing_cid]["status"] == "recommended"
    assert "On your Goodreads to-read shelf" not in rows_by_id[drawing_cid]["explanation"]
    assert rows_by_id[obelisk_cid]["status"] == "recommended"


def test_book_identity_profile_parses_once_and_matches_legacy_helpers(monkeypatch):
    from afterword_engine import identity as identity_module
    from afterword_engine.identity import (
        BookIdentityProfile,
        _is_unknown_author_row,
        _split_title_match_keys,
        book_row_author_identity_keys,
        book_row_exact_and_prefix_match_keys,
    )

    sample_rows = [
        {
            "title": "Good Omens: A Novel (Unabridged)",
            "author": "Neil Gaiman",
            "additional_authors": "Terry Pratchett",
            "isbn": "0060853980",
            "openlibrary_work_id": "/works/OL45804W",
        },
        {
            "title": "The Dark Tower: The Gunslinger",
            "author": "Stephen King, Jr.",
            "quality_work_id": "1729854123",
            "quality_provider": "apple_books",
        },
        {
            "title": "Unreasonable Hospitality: The Remarkable Power of Giving",
            "author": "Unknown author",
            "isbn13": "9780593418574",
        },
        {
            "title": "Mystery Anthology",
            "author": "Various",
        },
        {
            "title": "Suffix Only",
            "author": "III",
        },
    ]

    for row in sample_rows:
        expected_exact, expected_prefix = book_row_exact_and_prefix_match_keys(row)
        expected_all = book_row_identity_match_keys(row)
        expected_exact_titles, expected_prefix_titles = _split_title_match_keys(
            row.get("title")
        )
        expected_authors = book_row_author_identity_keys(row)
        expected_unknown = _is_unknown_author_row(row)

        counts = {"title": 0, "author": 0, "isbn": 0, "work": 0}
        orig_split = identity_module._split_title_match_keys
        orig_author = identity_module.book_author_identity_keys
        orig_isbn = identity_module._isbn_match_keys
        orig_work = identity_module._work_match_keys

        def count_split(value):
            counts["title"] += 1
            return orig_split(value)

        def count_author(*values):
            counts["author"] += 1
            return orig_author(*values)

        def count_isbn(item):
            counts["isbn"] += 1
            return orig_isbn(item)

        def count_work(item):
            counts["work"] += 1
            return orig_work(item)

        monkeypatch.setattr(identity_module, "_split_title_match_keys", count_split)
        monkeypatch.setattr(identity_module, "book_author_identity_keys", count_author)
        monkeypatch.setattr(identity_module, "_isbn_match_keys", count_isbn)
        monkeypatch.setattr(identity_module, "_work_match_keys", count_work)

        profile = BookIdentityProfile.from_row(row)
        assert counts == {"title": 1, "author": 1, "isbn": 1, "work": 1}
        assert BookIdentityProfile.from_row(profile) is profile
        assert counts == {"title": 1, "author": 1, "isbn": 1, "work": 1}

        monkeypatch.setattr(identity_module, "_split_title_match_keys", orig_split)
        monkeypatch.setattr(identity_module, "book_author_identity_keys", orig_author)
        monkeypatch.setattr(identity_module, "_isbn_match_keys", orig_isbn)
        monkeypatch.setattr(identity_module, "_work_match_keys", orig_work)

        assert profile.exact_keys == expected_exact
        assert profile.prefix_keys == expected_prefix
        assert profile.match_keys == expected_all
        assert profile.exact_title_keys == expected_exact_titles
        assert profile.prefix_title_keys == expected_prefix_titles
        assert profile.title_keys == (expected_exact_titles | expected_prefix_titles)
        assert profile.author_keys == expected_authors
        assert profile.is_unknown_author is expected_unknown


def test_matches_profile_runs_zero_fallback_checks_when_unknown_author_titles_empty():
    from afterword_engine.identity import BookIdentityProfile

    fallback_checks = 0

    class CountingFrozenset(frozenset):
        def __and__(self, other):
            nonlocal fallback_checks
            fallback_checks += 1
            return super().__and__(other)

        def __rand__(self, other):
            nonlocal fallback_checks
            fallback_checks += 1
            return super().__rand__(other)

        def __iter__(self):
            nonlocal fallback_checks
            fallback_checks += 1
            return super().__iter__()

        def __contains__(self, item):
            nonlocal fallback_checks
            fallback_checks += 1
            return super().__contains__(item)

    base_index = ReadIdentityIndex.from_reads(
        [
            {"title": "Title Collision", "author": "Known Read Author"},
            {
                "title": "The Long Saga: The First Volume",
                "author": "Known Read Author",
            },
        ]
    )
    assert not base_index.unknown_author_title_keys
    assert not base_index.unknown_author_exact_title_keys

    instrumented_index = ReadIdentityIndex(
        match_keys=base_index.match_keys,
        title_keys=CountingFrozenset(base_index.title_keys),
        unknown_author_title_keys=base_index.unknown_author_title_keys,
        exact_match_keys=base_index.exact_match_keys,
        exact_title_keys=CountingFrozenset(base_index.exact_title_keys),
        unknown_author_exact_title_keys=base_index.unknown_author_exact_title_keys,
    )

    known_candidate_raw = BookIdentityProfile.from_row(
        {
            "title": "The Long Saga: The Second Volume",
            "author": "Different Known Author",
        }
    )
    known_candidate = BookIdentityProfile(
        exact_keys=known_candidate_raw.exact_keys,
        prefix_keys=known_candidate_raw.prefix_keys,
        match_keys=known_candidate_raw.match_keys,
        exact_title_keys=CountingFrozenset(known_candidate_raw.exact_title_keys),
        prefix_title_keys=CountingFrozenset(known_candidate_raw.prefix_title_keys),
        title_keys=CountingFrozenset(known_candidate_raw.title_keys),
        author_keys=known_candidate_raw.author_keys,
        is_unknown_author=known_candidate_raw.is_unknown_author,
    )
    fallback_checks = 0
    assert not instrumented_index.matches_profile(known_candidate)
    assert fallback_checks == 0

    # Unknown-author candidate still uses the title fallback against known reads.
    unknown_candidate = BookIdentityProfile.from_row(
        {"title": "Title Collision", "author": "Unknown author"}
    )
    assert instrumented_index.matches_profile(unknown_candidate)
    assert fallback_checks > 0

    # Known-author candidate uses fallback when unknown_author_title_keys is populated,
    # while non-author placeholders ("Various", "III") still return False.
    unknown_read_index = ReadIdentityIndex.from_reads(
        [{"title": "Title Collision", "author": "Unknown author"}]
    )
    assert unknown_read_index.matches_profile(
        BookIdentityProfile.from_row(
            {"title": "Title Collision", "author": "Catalog Writer"}
        )
    )
    assert not unknown_read_index.matches_profile(
        BookIdentityProfile.from_row(
            {"title": "Title Collision", "author": "Various"}
        )
    )
    assert not unknown_read_index.matches_profile(
        BookIdentityProfile.from_row({"title": "Title Collision", "author": "III"})
    )


def test_overview_recommendations_digest_scoring_and_dedupe_parse_each_row_once(
    tmp_path, monkeypatch
):
    from fastapi.testclient import TestClient

    from afterword_engine import identity as identity_module
    from afterword_engine.identity import BookIdentityProfile
    from afterword_engine.main import app
    from afterword_engine.quality import _dedupe_and_hide
    from auth_helpers import authenticated_headers

    monkeypatch.setattr(settings, "db", str(tmp_path / "single_pass.db"))
    monkeypatch.setattr(settings, "backup_dir", str(tmp_path / "backups"))
    initialize(seed_demo=False)
    headers = authenticated_headers()

    with transaction() as con:
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM reads")
        source_id = con.execute(
            "INSERT INTO sources(name,url,kind,enabled,is_default,weight) "
            "VALUES('Test Feed','https://example.com/feed','rss',1,0,1.0)"
        ).lastrowid

        # 3 read rows (including co-author and subtitle cases)
        con.executemany(
            "INSERT INTO reads(title,author,additional_authors,rating,isbn,source) "
            "VALUES(?,?,?,?,?,?)",
            [
                ("Good Omens", "Neil Gaiman", "Terry Pratchett", 5, "", "goodreads_csv"),
                ("The Dark Tower: The Gunslinger", "Stephen King", "", 4, "", "goodreads_csv"),
                ("Unrated Read", "Solo Author", "", None, "9780140328721", "goodreads_csv"),
            ],
        )

        # 2 shelf rows (1 to-read, 1 currently-reading)
        con.executemany(
            "INSERT INTO goodreads_shelf_items(shelf,title,author,additional_authors,isbn,openlibrary_work_id) "
            "VALUES(?,?,?,?,?,?)",
            [
                ("to-read", "Shelf Boost Book", "Boost Author", "", "", ""),
                ("currently-reading", "Currently Reading Book", "Active Reader", "", "", ""),
            ],
        )

        # Candidates across statuses:
        # 2 shortlist (saved, imported), 5 recommended (1 read overlap, 1 shortlist overlap,
        # 2 duplicate editions, 1 unique), 1 new, 2 decisions (rejected, maybe_later)
        def insert_candidate(title, author, status, score):
            cid = con.execute(
                "INSERT INTO candidates(title,author,score,status,normalized_key,source_id) "
                "VALUES(?,?,?,?,?,?)",
                (title, author, score, status, f"{title}|{author}|{status}|{score}", source_id),
            ).lastrowid
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.9 "
                "WHERE candidate_id=?",
                (cid,),
            )
            return cid

        saved_id = insert_candidate("Shortlisted Work", "Saved Writer", "saved", 85)
        imported_id = insert_candidate("Imported Work", "Librarr Writer", "imported", 82)
        read_dup_id = insert_candidate(
            "Good Omens", "Terry Pratchett & Neil Gaiman", "recommended", 99
        )
        shortlist_dup_id = insert_candidate(
            "Shortlisted Work: A Novel", "Saved Writer", "recommended", 97
        )
        dup_high_id = insert_candidate("Fresh Discovery", "Boost Author", "recommended", 95)
        dup_low_id = insert_candidate(
            "Fresh Discovery (Unabridged)", "Boost Author", "recommended", 91
        )
        unique_rec_id = insert_candidate(
            "Shelf Boost Book", "Boost Author", "recommended", 89
        )
        currently_reading_cid = insert_candidate(
            "Currently Reading Book", "Active Reader", "new", 50
        )
        rejected_id = insert_candidate("Passed Book", "Other Writer", "rejected", 60)
        maybe_id = insert_candidate("Deferred Book", "Later Writer", "maybe_later", 75)
        con.execute(
            "INSERT INTO feedback(candidate_id,action) VALUES(?,?)",
            (rejected_id, "reject"),
        )
        con.execute(
            "INSERT INTO feedback(candidate_id,action) VALUES(?,?)",
            (maybe_id, "maybe_later"),
        )
        con.execute(
            "INSERT INTO notification_deliveries(id,period_key,channel,status,recipient,candidate_ids) "
            "VALUES('deliv-1','2026-W48','discord','sent','webhook',?)",
            (json.dumps([read_dup_id, shortlist_dup_id, dup_high_id, dup_low_id, unique_rec_id]),),
        )

    orig_from_row = BookIdentityProfile.from_row
    orig_split = identity_module._split_title_match_keys
    orig_author = identity_module.book_author_identity_keys

    def measure_parses(fn):
        counts = {"from_row": 0, "split_title": 0, "author_keys": 0}
        per_title_author: dict[tuple[str, str, str], int] = {}

        def wrapped_from_row(item):
            counts["from_row"] += 1
            if not isinstance(item, BookIdentityProfile):
                sig = (
                    str(identity_module._row_value(item, "id") or ""),
                    str(identity_module._row_value(item, "title") or ""),
                    str(identity_module._row_value(item, "author") or ""),
                )
                per_title_author[sig] = per_title_author.get(sig, 0) + 1
            return orig_from_row(item)

        def wrapped_split(value):
            counts["split_title"] += 1
            return orig_split(value)

        def wrapped_author(*values):
            counts["author_keys"] += 1
            return orig_author(*values)

        monkeypatch.setattr(BookIdentityProfile, "from_row", wrapped_from_row)
        monkeypatch.setattr(identity_module, "_split_title_match_keys", wrapped_split)
        monkeypatch.setattr(identity_module, "book_author_identity_keys", wrapped_author)
        try:
            result = fn()
        finally:
            monkeypatch.setattr(BookIdentityProfile, "from_row", orig_from_row)
            monkeypatch.setattr(identity_module, "_split_title_match_keys", orig_split)
            monkeypatch.setattr(identity_module, "book_author_identity_keys", orig_author)
        return result, counts, per_title_author

    client = TestClient(app, headers=headers)

    # 1. GET /api/overview: 3 reads + 2 shortlist + 6 active non-shortlist + 2 decisions = 13 rows
    overview_resp, overview_counts, overview_rows = measure_parses(
        lambda: client.get("/api/overview?recommendation_limit=24&decision_limit=24")
    )
    assert overview_resp.status_code == 200
    overview_json = overview_resp.json()
    served_rec_ids = [
        item["id"]
        for item in overview_json["recommendations"]
        if item["status"] == "recommended"
    ]
    assert served_rec_ids == [dup_high_id, unique_rec_id]
    assert overview_counts == {"from_row": 13, "split_title": 13, "author_keys": 13}
    assert max(overview_rows.values()) == 1

    # 2. GET /api/recommendations (Discover scroll page):
    # 3 reads + 2 shortlist + 5 recommended = 10 rows
    rec_resp, rec_counts, rec_rows = measure_parses(
        lambda: client.get("/api/recommendations?status=recommended&limit=8&offset=0")
    )
    assert rec_resp.status_code == 200
    assert [item["id"] for item in rec_resp.json()] == [dup_high_id, unique_rec_id]
    assert rec_counts == {"from_row": 10, "split_title": 10, "author_keys": 10}
    assert max(rec_rows.values()) == 1

    # 3. GET /api/digest/review:
    # 3 reads + 2 shortlist + 5 digest candidates = 10 rows
    review_resp, review_counts, review_rows = measure_parses(
        lambda: client.get("/api/digest/review?period=2026-W48")
    )
    assert review_resp.status_code == 200
    assert [item["id"] for item in review_resp.json()["items"]] == [
        dup_high_id,
        unique_rec_id,
    ]
    assert review_counts == {"from_row": 10, "split_title": 10, "author_keys": 10}
    assert max(review_rows.values()) == 1

    # 4. digest._candidate_rows:
    # 3 reads + 2 shortlist + 5 recommended candidates = 10 rows
    digest_items, digest_counts, digest_rows = measure_parses(
        lambda: _candidate_rows(
            {"minimum_score": 0, "maximum_books": 20, "only_new": False}
        )
    )
    assert [item["id"] for item in digest_items] == [dup_high_id, unique_rec_id]
    assert digest_counts == {"from_row": 10, "split_title": 10, "author_keys": 10}
    assert max(digest_rows.values()) == 1

    # 5. score_all:
    # 3 reads + 7 active ('new','recommended','maybe_later') + 2 shelf rows = 12 rows
    class FakeEmbedder:
        name, model = "test", "single-pass-score"

        async def embed(self, texts):
            return [[1.0, 0.0] for _ in texts]

    scored_count, score_counts, score_rows = measure_parses(
        lambda: asyncio.run(score_all(embedder=FakeEmbedder()))
    )
    assert scored_count == 6
    assert score_counts == {"from_row": 12, "split_title": 12, "author_keys": 12}
    assert max(score_rows.values()) == 1

    # Restore currently_reading_cid to 'new' so _dedupe_and_hide exercises all active rows.
    with transaction() as con:
        con.execute(
            "UPDATE candidates SET status='new' WHERE id=?",
            (currently_reading_cid,),
        )

    # 6. _dedupe_and_hide:
    # 6 active ('new','recommended') + 3 reads + 2 shortlist = 11 rows (accepted reuses active_profiles)
    def run_dedupe():
        with transaction() as con:
            return _dedupe_and_hide(con)

    deduped_count, dedupe_counts, dedupe_rows = measure_parses(run_dedupe)
    assert deduped_count == 3  # read_dup_id, shortlist_dup_id, dup_low_id
    assert deduped_count > 0
    assert dedupe_counts == {"from_row": 11, "split_title": 11, "author_keys": 11}
    assert max(dedupe_rows.values()) == 1
    assert saved_id != imported_id
